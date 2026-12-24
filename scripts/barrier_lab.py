#!/usr/bin/env python3
"""写屏障内核实验：导出题目和答案，录制或复核评分证据。"""
import argparse
import gzip
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from crashlab import kernlab  # noqa: E402

LESSON = ROOT / 'labs/barrier'
MODULES = ('__init__', 'blklog', 'explore', 'fsmodel', 'kernlab', 'trace')
FLUSH = 'virtio_disk_flush();'
# Each variant removes flushes from the answer, by the comment that follows them.
VARIANTS = {'without-B1': ['    virtio_disk_flush(); // B1\n'],
            'without-B2': ['    virtio_disk_flush(); // B2\n'],
            'without-B3': ['    virtio_disk_flush(); // B3\n'],
            'without-B4': ['    virtio_disk_flush(); // B4\n'],
            'recovery-without-B3': ['  virtio_disk_flush(); // B3: recovery may itself be interrupted\n'],
            'recovery-without-B4': ['  virtio_disk_flush(); // B4\n']}
SCORES = {'upstream': 0, 'starter': 0, 'answer': 100, 'no-barriers': 0, 'flush-every-write': 0,
          'without-B1': 40, 'without-B2': 40, 'without-B3': 40, 'without-B4': 40,
          'recovery-without-B3': 80, 'recovery-without-B4': 80}


def patch(tree, path):
    """Apply a unified diff exactly: every context line must match in place."""
    parts = re.split(r'^--- a/(.+)\n\+\+\+ b/.+\n', path.read_text(encoding='utf-8'), flags=re.M)
    for name, body in zip(parts[1::2], parts[2::2], strict=True):
        target = tree / name
        old, new, at = target.read_text(encoding='utf-8').splitlines(True), [], 0
        hunks = re.split(r'^@@ -(\d+),?\d* \+\d+,?\d* @@.*\n', body, flags=re.M)
        for start, lines in zip(hunks[1::2], hunks[2::2], strict=True):
            new += old[at:int(start) - 1]
            at = int(start) - 1
            for line in lines.splitlines(True):
                if line[0] in ' -':
                    if old[at] != line[1:]:
                        raise ValueError(f'{path.name} 与 {name} 第 {at + 1} 行不一致')
                    at += 1
                if line[0] in ' +':
                    new.append(line[1:])
        target.write_text(''.join(new + old[at:]), encoding='utf-8', newline='\n')


def replace(path, before, after):
    text = path.read_text(encoding='utf-8')
    if text.count(before) != 1:
        raise ValueError(f'{path} 中应恰好出现一次 {before!r}')
    path.write_text(text.replace(before, after), encoding='utf-8', newline='\n')


def xv6(tree, edition=None):
    """A clean copy of upstream xv6 with the grading workload, optionally patched."""
    kernlab.clean_tree(ROOT / 'xv6', tree)
    shutil.copyfile(LESSON / 'wlrun.c', tree / 'user/wlrun.c')
    replace(tree / 'Makefile', '\t$U/_sync\\\n', '\t$U/_sync\\\n\t$U/_wlrun\\\n')
    if edition:
        patch(tree, LESSON / f'{edition}.patch')
    return tree


def export(path):
    if path.exists() or path.is_symlink():
        raise ValueError('请指定尚不存在的新目录')
    for edition in ('student', 'answer'):
        dest = path / edition
        (dest / 'crashlab').mkdir(parents=True)
        for name in MODULES:
            shutil.copyfile(ROOT / f'crashlab/{name}.py', dest / f'crashlab/{name}.py')
        for name in ('README.md', 'grade.py', 'expected.json') + (('TEACHER.md',) if edition == 'answer' else ()):
            shutil.copyfile(LESSON / name, dest / name)
        for name in ('LICENSE', 'UPSTREAM_COMMIT'):
            shutil.copyfile(ROOT / name, dest / name)
        xv6(dest / 'xv6', 'starter' if edition == 'student' else 'answer')


def check(path):
    """Grade both fresh exports from outside the project."""
    with TemporaryDirectory() as cwd:
        for edition, want in (('student', 0), ('answer', 100)):
            run = subprocess.run([sys.executable, '-X', 'utf8', str((path / edition / 'grade.py').resolve())],
                                 cwd=cwd, capture_output=True, encoding='utf-8')
            print(f'{edition}\n{run.stdout}')
            if f'合计　{want} / 100' not in run.stdout:
                raise ValueError(f'{edition} 应得 {want} 分\n{run.stderr}')


def variants(folder):
    """Source trees with known defects.  Yields (name, xv6 tree)."""
    yield 'upstream', xv6(folder / 'upstream')
    yield 'starter', xv6(folder / 'starter', 'starter')
    yield 'answer', xv6(folder / 'answer', 'answer')
    for name, lines in VARIANTS.items():
        tree = xv6(folder / name, 'answer')
        for line in lines:
            text = (tree / 'kernel/log.c').read_text(encoding='utf-8')
            at = [m.start() for m in re.finditer('^' + re.escape(line), text, flags=re.M)]
            if len(at) != 1:
                raise ValueError(f'{name} 应恰好匹配一行')
            (tree / 'kernel/log.c').write_text(text[:at[0]] + text[at[0] + len(line):], encoding='utf-8')
        yield name, tree
    for name in ('no-barriers', 'flush-every-write'):
        tree = xv6(folder / name, 'answer')
        log = tree / 'kernel/log.c'
        kept = [line for line in log.read_text(encoding='utf-8').splitlines(True) if FLUSH not in line]
        log.write_text(''.join(kept), encoding='utf-8')
        if name == 'flush-every-write':
            replace(tree / 'kernel/bio.c', '  virtio_disk_rw(b, 1);\n', f'  virtio_disk_rw(b, 1);\n  {FLUSH}\n')
        yield name, tree


def summary(result):
    keys = ('score', 'points', 'rows', 'total', 'states', 'counterexample', 'relapse')
    return json.loads(json.dumps({key: result[key] for key in keys}))


def record(path):
    """Boot every variant, archive what its disk saw, and score it."""
    path.mkdir(parents=True, exist_ok=False)
    results, disk, expected = {}, None, None
    with TemporaryDirectory(prefix='barrier-lab-') as tmp:
        for name, tree in variants(Path(tmp) / 'src'):
            with TemporaryDirectory(dir=tmp) as work:
                base, traces = kernlab.capture(tree / 'kernel', tree, work)
            if disk is None:
                disk = base
                expected = {t.script: kernlab.namespace(base, t) for t in traces['run']}
                (path / 'base.img.gz').write_bytes(gzip.compress(base, mtime=0))
            if base != disk:
                raise ValueError(f'{name} 的初始镜像不同')
            kernlab.save(path / name, traces)
            results[name] = summary(kernlab.judge(base, traces, expected))
            print(f'{name}　{results[name]["score"]} / 100', flush=True)
    versions = {tool: subprocess.run([tool, '--version'], capture_output=True, text=True).stdout.splitlines()[0]
                for tool in ('qemu-system-riscv64', 'riscv64-linux-gnu-gcc') if shutil.which(tool)}
    document = dict(format='crashlab.barrier-lab.v1', versions=versions, expected=expected, results=results)
    (path / 'report.json').write_text(json.dumps(document, ensure_ascii=False, indent=1) + '\n',
                                      encoding='utf-8', newline='\n')
    return document


def replay(path, names=None):
    """Recompute every score from the archived traces.  Needs no QEMU."""
    document = json.loads((path / 'report.json').read_text(encoding='utf-8'))
    base = gzip.decompress((path / 'base.img.gz').read_bytes())
    for name in names or document['results']:
        again = summary(kernlab.judge(base, kernlab.load(path / name), document['expected']))
        if again != document['results'][name]:
            raise ValueError(f'{name} 与归档不一致')
        yield name, again


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='command', required=True)
    p = sub.add_parser('export', help='导出 student/ 与 answer/')
    p.add_argument('output', type=Path)
    p.add_argument('--check', action='store_true', help='启动 QEMU，给两份导出工程评分')
    p = sub.add_parser('record', help='启动 QEMU，录制参考答案和各种错误版本')
    p.add_argument('output', type=Path)
    p = sub.add_parser('replay', help='由归档轨迹重算评分，不需要 QEMU')
    p.add_argument('archive', type=Path)
    args = ap.parse_args()
    try:
        if args.command == 'export':
            export(args.output)
            if args.check:
                check(args.output)
            print('已导出 student/ 与 answer/　', args.output)
        elif args.command == 'record':
            record(args.output)
        else:
            for name, result in replay(args.archive):
                print(f'{name}　{result["score"]} / 100　与归档一致')
    except (OSError, ValueError, kernlab.GuestError, subprocess.SubprocessError) as error:
        ap.exit(1, f'{error}\n')


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    main()
