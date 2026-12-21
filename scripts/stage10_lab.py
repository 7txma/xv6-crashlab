#!/usr/bin/env python3
"""将第十阶段练习和答案分别导出到全新的目录。"""
import argparse
from pathlib import Path
import re
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from crashlab.reuse.archive import replay  # noqa: E402
from crashlab.reuse.checks import SEED_DIR, digest, json_text, require, write  # noqa: E402
from crashlab.reuse.serial import CAPTURE, encode  # noqa: E402

LESSON = ROOT / 'labs/stage10'
COMMON = ('LICENSE', 'xv6/LICENSE', 'UPSTREAM_COMMIT', 'workloads/clrun.c',
          'crashlab/__init__.py', 'crashlab/fsmodel.py', 'crashlab/trace.py',
          'crashlab/reuse/__init__.py', 'crashlab/reuse/protocol.py', 'crashlab/reuse/exhaust.py')
GAPS = ('test_01_disk', 'test_02_bytes', 'test_03_probes', 'test_04_allocate',
        'test_05_admit', 'test_06_retire')


def materials(answer):
    files = {name: ROOT / name for name in COMMON}
    for name in ('lab.py', 'README.md', 'WORKSHEET.md', 'sheet.html'):
        files[name] = LESSON / 'handout' / name
    files['tests/test_lab.py'] = LESSON / 'handout/test_lab.py'
    for name in ('base.img.gz', 'b0-r2-12.json.gz'):
        files['data/' + name] = SEED_DIR / 'traces' / name
    policy = 'crashlab/reuse/policy.py'
    if answer:
        files[policy] = ROOT / policy
        files['exercises.py'] = LESSON / 'exercises.py'
        files['tests/test_transfer.py'] = LESSON / 'test_transfer.py'
        files['TEACHER.md'] = LESSON / 'TEACHER.md'
        files['PILOT.md'] = LESSON / 'PILOT.md'
    else:
        files[policy] = LESSON / 'starter_policy.py'
        files['exercises.py'] = LESSON / 'starter_exercises.py'
    return files


def anonymized(e):
    """No path label, model, verdict, reference bytes, per-block answers or gate code."""
    boot = {r['input_sha256']: r['outcome'] for r in e.records[CAPTURE]['boot']}
    samples = {}
    for letter, trial in zip('AB', e.lineage, strict=True):
        selected = sorted(((d, raw) for d, raw in zip(e.model.read_cases, e.files)
                           if d.trial == trial), key=lambda item: item[0].input_sha256)
        streams = [dict(id=label, size=len(blob), base64=encode(blob), input_sha256=d.input_sha256,
                        file_sha256=digest(blob), boot=boot[d.input_sha256], fsck=d.fsck_result)
                   for label, (d, blob) in zip('甲乙丙', selected, strict=True)]
        samples[letter] = dict(clear=selected[0][0].clear, streams=streams)
    hashes = {name: digest((SEED_DIR / 'traces' / name).read_bytes())
              for name in ('base.img.gz', 'b0-r2-12.json.gz')}
    return dict(format='crashlab.exercise.v1', capture_sha256=e.hashes[CAPTURE],
                sha256=hashes, samples=samples)


def export(path):
    require(not path.exists() and not path.is_symlink(), '请指定尚不存在的新目录')
    inputs = json_text(anonymized(replay()), pretty=True)
    path.mkdir(parents=True, exist_ok=False)
    for edition in ('student', 'answer'):
        dest = path / edition
        for name, source in materials(edition == 'answer').items():
            parent = (dest / name).parent
            parent.mkdir(parents=True, exist_ok=True)
            copyfile(source, dest / name)
        write(dest / 'data/observations.json', inputs)


def verify_new_export(path):
    """Only run freshly copied release files. Do not evaluate a submitted directory."""
    with TemporaryDirectory(prefix='test-class-') as cwd:
        for name in ('student', 'answer'):
            entry = (path / name / 'lab.py').resolve()
            p = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(entry), 'check'],
                               cwd=cwd, capture_output=True, encoding='utf-8', timeout=45)
            log = p.stdout + p.stderr
            failures = re.findall(r'^FAIL: (\w+) ', log, flags=re.M)
            passed = len(re.findall(r' \.\.\. ok$', log, flags=re.M))
            if name == 'student':
                ok = (p.returncode == 1 and tuple(failures) == GAPS and passed == 4 and
                      'FAILED (failures=6)' in log and log.count('AssertionError:') == len(GAPS))
            else:
                ok = p.returncode == 0 and passed == 15 and not failures
            require(ok and 'ERROR' not in log, f'{name} 检查失败\n{log}')
            print(f'{name}　通过 {passed} 项，预设断言失败 {len(failures)} 项，运行错误 0 项')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output', type=Path, help='新的导出目录')
    ap.add_argument('--check', action='store_true', help='从外部临时目录测试刚刚导出的两份工程')
    args = ap.parse_args()
    try:
        export(args.output)
        if args.check:
            verify_new_export(args.output)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        ap.error(str(exc))
    print('已导出 student/ 与 answer/　', args.output)


if __name__ == '__main__':
    if sys.platform == 'win32':
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding='utf-8')
    main()
