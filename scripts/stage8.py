#!/usr/bin/env python3
"""Stage eight: record-once / explore-offline crash-consistency campaign.

  run      build the instrumented kernel, record workloads under QEMU and
           explore crash states offline (Linux/WSL, needs QEMU + RISC-V gcc)
  usertests  run upstream usertests on the barrier-hardened kernel
  render   write REPORT.md from an archived report.json
  replay   re-explore archived traces without QEMU and compare with the
           archived verdicts (any OS, pure Python; used by CI)
"""
import argparse
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from crashlab import gen, kpatch, trace as tracing  # noqa: E402
from crashlab.campaign import (analyse, fidelity, minimise, run_jobs, sha,  # noqa: E402
                               summarise)
from crashlab.explore import FAILURES  # noqa: E402

NATIVE_MODELS = ['prefix', 'torn', 'vcache1']
BARRIER_MODELS = ['prefix', 'torn', 'vcache2']
MUTANT_MODELS = ['prefix', 'torn']


def version(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True).stdout.splitlines()[0]
    except (OSError, IndexError):
        return 'unknown'


def compact(record):
    """What replay must reproduce exactly for one trace."""
    return dict(events=record['events'], transactions=record['transactions'],
                models={m: dict(states=v['states'], classes=v['classes'])
                        for m, v in record['models'].items()},
                sanitizer=sorted({f['rule'] for f in record['sanitizer']}))


def run(args):
    if os.name != 'posix':
        raise SystemExit('run needs Linux/WSL; use "replay" elsewhere')
    for tool in ['make', 'gcc', 'riscv64-linux-gnu-gcc', 'qemu-system-riscv64']:
        if not shutil.which(tool):
            raise SystemExit(f'missing tool: {tool}')
    out = args.out or ROOT / 'results' / f'stage8-{time.strftime("%Y%m%d-%H%M%S")}'
    out.mkdir(parents=True)
    work = out / 'work'
    work.mkdir()
    print(f'Artifacts: {out}', flush=True)
    started = time.time()
    kpatch.prepare(out / 'build')
    kernel, fresh = kpatch.build(out / 'build', out / 'build.log')
    base = tracing.warm_base(kernel, fresh, out / 'base.img')
    report = dict(stage=8, date=time.strftime('%Y-%m-%d'),
                  upstream_commit=(ROOT / 'UPSTREAM_COMMIT').read_text().split()[0],
                  tools=dict(qemu=version(['qemu-system-riscv64', '--version']),
                             gcc=version(['riscv64-linux-gnu-gcc', '--version'])),
                  kernel_sha256=sha(kernel), base_sha256=sha(base), workers=args.jobs)
    traces = out / 'traces'
    index = []

    def keep(bug, barrier, number):
        name = f'b{bug}-r{barrier}-{number:02d}.json.gz'
        return str(traces / name)

    # 1. Native kernel: three crash models over the whole workload suite.
    suites = {'seeds': gen.SEEDS}
    for length in range(1, args.depth + 1):
        suites[f'exhaustive-{length}'] = list(gen.exhaustive(length))
    suites['random'] = gen.randomized(args.random, seed=20261218)
    scripts = list(dict.fromkeys(s for group in suites.values() for s in group))
    seed_set = {s: i for i, s in enumerate(gen.SEEDS)}
    print(f'[1/5] native kernel: {len(scripts)} workloads', flush=True)
    jobs = [(s, 0, 0, NATIVE_MODELS, keep(0, 0, seed_set[s]) if s in seed_set else None)
            for s in scripts]
    records = run_jobs(kernel, base, work, jobs, args.jobs, 'native')
    report['native'] = dict(suite={k: len(v) for k, v in suites.items()},
                            distinct_workloads=len(scripts),
                            summary=summarise(records, NATIVE_MODELS))
    errors = [r for r in records if 'error' in r]
    index += [dict(file=Path(j[4]).name, models=NATIVE_MODELS, expected=compact(r))
              for j, r in zip(jobs, records) if j[4] and 'error' not in r]
    (out / 'native-records.json').write_text(json.dumps(records, separators=(',', ':')))

    # 2. Barrier study: does adding FLUSH requests close the vcache gap?
    small = list(dict.fromkeys(gen.SEEDS + [s for n in (1, 2, 3) for s in gen.exhaustive(n)]
                               + gen.randomized(args.random // 3, seed=8)))
    report['barrier'] = {}
    for level in (1, 2):
        print(f'[2/5] barrier level {level}: {len(small)} workloads', flush=True)
        jobs = [(s, 0, level, BARRIER_MODELS, keep(0, level, seed_set[s]) if s in seed_set else None)
                for s in small]
        records = run_jobs(kernel, base, work, jobs, args.jobs, f'barrier-{level}')
        errors += [r for r in records if 'error' in r]
        rules = sorted({f['rule'] for r in records if 'error' not in r for f in r['sanitizer']})
        report['barrier'][str(level)] = dict(summary=summarise(records, BARRIER_MODELS),
                                             sanitizer_rules=rules)
        index += [dict(file=Path(j[4]).name, models=BARRIER_MODELS, expected=compact(r))
                  for j, r in zip(jobs, records) if j[4] and 'error' not in r]

    # 3. Mutation study: nine planted defects, ordered-prefix and torn models.
    suite3 = list(dict.fromkeys(gen.SEEDS + [s for n in (1, 2, 3) for s in gen.exhaustive(n)]))
    report['mutants'] = []
    for bug in range(1, 10):
        name, description = kpatch.MUTANTS[bug]
        print(f'[3/5] mutant {bug} {name}: {len(suite3)} workloads', flush=True)
        jobs = [(s, bug, 0, MUTANT_MODELS, None) for s in suite3]
        records = run_jobs(kernel, base, work, jobs, args.jobs)
        errors += [r for r in records if 'error' in r]
        records = [r for r in records if 'error' not in r]
        summary = summarise(records, MUTANT_MODELS)
        failing = [r for r in records if any(r['models'][m]['failed'] for m in MUTANT_MODELS)]
        benign = [r for r in records if not any(r['models'][m]['failed'] for m in MUTANT_MODELS)
                  and any(r['models'][m]['classes'].get('physical-only') for m in MUTANT_MODELS)]
        flagged = [r for r in records if r['sanitizer']]
        primary = {}
        for r in flagged:
            rule = min(r['sanitizer'], key=lambda f: f['event'])
            primary[rule['rule']] = primary.get(rule['rule'], 0) + 1
        entry = dict(id=bug, name=name, description=description, workloads=len(records),
                     detected_workloads=len(failing), benign_only_workloads=len(benign),
                     sanitizer_workloads=len(flagged), sanitizer_primary_rules=primary,
                     summary=summary,
                     verdict='killed' if failing else ('equivalent' if benign or flagged else 'survived'))
        if flagged:
            example = min(flagged, key=lambda r: (r['script'].count(','), r['events']))
            entry['sanitizer_example'] = dict(script=example['script'],
                                              finding=min(example['sanitizer'], key=lambda f: f['event']))
        if failing:
            # Minimise the largest failing seed workload down to its essential operations.
            seeds = [r for r in failing if r['script'] in seed_set]
            pick = max(seeds or failing, key=lambda r: (r['script'].count(','), r['script']))
            model = next(m for m in MUTANT_MODELS if pick['models'][m]['failed'])
            target = next(c for c in FAILURES if c in pick['models'][model]['first'])
            entry['minimised'] = minimise(kernel, base, work, pick['script'], bug, 0, MUTANT_MODELS, target)
            trace = tracing.record(kernel, base, entry['minimised']['minimal'], bug, 0, work)
            path = keep(bug, 0, 0)
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            trace.dump(path)
            index.append(dict(file=Path(path).name, models=MUTANT_MODELS,
                              expected=compact(analyse(base.read_bytes(), trace, MUTANT_MODELS))))
        report['mutants'].append(entry)
    killed = sum(m['verdict'] == 'killed' for m in report['mutants'])
    report['mutation_score'] = dict(killed=killed, equivalent=sum(m['verdict'] == 'equivalent' for m in report['mutants']),
                                    total=len(report['mutants']))

    # 4. Model fidelity: the Python recovery model against the real kernel.
    print('[4/5] fidelity against the real kernel', flush=True)
    report['fidelity'] = fidelity(kernel, base, work, gen.SEEDS, args.jobs)

    # 5. Performance and bookkeeping.
    native = report['native']['summary']
    states = sum(m['states'] for m in native['models'].values())
    per_model_state = native['explore_seconds'] / max(states, 1)
    report['performance'] = dict(
        native_states=states, native_explore_cpu_seconds=native['explore_seconds'],
        native_record_cpu_seconds=native['record_seconds'],
        model_seconds_per_state=round(per_model_state, 7),
        kernel_seconds_per_state=report['fidelity']['kernel_seconds_per_state'],
        speedup=round(report['fidelity']['kernel_seconds_per_state'] / per_model_state, 1),
        wall_seconds=round(time.time() - started, 1))
    report['infrastructure_errors'] = errors
    native_ok = not any(native['models'][m]['failing_workloads'] for m in ('prefix', 'torn'))
    level2_ok = not any(v['failing_workloads'] for v in report['barrier']['2']['summary']['models'].values())
    report['status'] = 'PASS' if (native_ok and level2_ok and not errors and
                                  not report['fidelity']['disagreements']) else 'ATTENTION'
    (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    (traces / 'index.json').write_text(json.dumps(index, indent=1) + '\n')
    with open(base, 'rb') as src, gzip.GzipFile(traces / 'base.img.gz', 'wb', mtime=0) as dst:
        dst.write(src.read())
    if args.archive:
        args.archive.mkdir(parents=True)
        shutil.copytree(traces, args.archive / 'traces')
        shutil.copyfile(out / 'report.json', args.archive / 'report.json')
    shutil.rmtree(work)
    print(json.dumps(dict(status=report['status'], mutation_score=report['mutation_score'],
                          performance=report['performance']), indent=2))
    return 0 if report['status'] == 'PASS' else 1


def _usertests(job):
    tree, level, timeout = job
    kpatch.prepare(tree, barrier_default=level, quiet=True)
    kernel, image = kpatch.build(tree, tree.parent / f'{tree.name}.log')
    started = time.time()
    try:
        console = tracing.qemu(kernel, image, 'usertests', timeout,
                               tree.parent / f'{tree.name}-usertests.log',
                               until=rb'ALL TESTS PASSED\r?\n')
        passed = b'ALL TESTS PASSED' in console
        error = None
    except Exception as error_:
        passed, error = False, f'{type(error_).__name__}: {error_}'
    return dict(barrier=level, passed=passed, error=error, seconds=round(time.time() - started, 1),
                kernel_sha256=sha(kernel))


def usertests(args):
    """Full upstream usertests on the barrier-hardened kernel (and level 0)."""
    from multiprocessing import Pool
    out = args.out or ROOT / 'results' / f'stage8-usertests-{time.strftime("%Y%m%d-%H%M%S")}'
    out.mkdir(parents=True)
    with Pool(2) as pool:
        rows = pool.map(_usertests, [(out / f'barrier-{level}', level, args.timeout) for level in (0, 2)])
    result = dict(command='usertests', cpus=1, rows=rows,
                  note='probe kernel with tracing compiled out; barrier level is the compile-time default, '
                       'so boot-time recovery uses it too')
    (out / 'usertests.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return 0 if all(r['passed'] for r in rows) else 1


def render(args):
    """Write REPORT.md next to an archived report.json."""
    report = json.loads((args.archive / 'report.json').read_text())
    native = report['native']
    lines = [f"# 第八阶段实测报告（{report['date']}）", '',
             f"由 `scripts/stage8.py render` 根据 `report.json` 生成，数字均为本次实测。状态：**{report['status']}**。", '',
             f"- 上游提交：`{report['upstream_commit']}`",
             f"- 工具：{report['tools']['qemu']}；{report['tools']['gcc']}",
             f"- 探针内核 SHA-256：`{report['kernel_sha256']}`",
             f"- 基准镜像 SHA-256：`{report['base_sha256']}`", '',
             '## 1. 原生 xv6：三种崩溃模型', '',
             f"负载 {native['distinct_workloads']} 个（" + '、'.join(f'{k} {v}' for k, v in native['suite'].items())
             + f"，去重后计数），共 {native['summary']['writes']} 次块写、{native['summary']['transactions']} 个事务。", '',
             '| 模型 | 崩溃状态数 | 通过 | 结构损坏 | 原子性 | 持久性 | 恢复故障 | 仅字节差异 | 失败负载数 |',
             '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']

    def row(name, entry):
        c = entry['classes']
        return (f"| {name} | {entry['states']} | {c.get('ok', 0)} | {c.get('structural', 0)} | {c.get('atomicity', 0)} "
                f"| {c.get('durability', 0)} | {c.get('recovery-fault', 0)} | {c.get('physical-only', 0)} | {entry['failing_workloads']} |")
    for name, entry in native['summary']['models'].items():
        lines.append(row(name, entry))
    worst = native['summary']['models']['vcache1'].get('smallest_failing')
    if worst:
        lines += ['', f"易失缓存模型下最小失败现场：负载 `{worst['script']}`，第 {worst['p']} 次写之后崩溃，"
                  f"丢失写 {worst.get('lost') or '无'}，恢复期丢失安装块 {worst.get('recovery_lost') or '无'}，"
                  f"判定 {worst['verdict']}：{worst['detail']}。"]
    lines += ['', '## 2. 写屏障加固', '',
              '| 屏障级别 | 模型 | 崩溃状态数 | 通过 | 结构损坏 | 原子性 | 持久性 | 恢复故障 | 仅字节差异 | 失败负载数 |',
              '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for level, item in report['barrier'].items():
        for name, entry in item['summary']['models'].items():
            lines.append(f'| {level} ' + row(name, entry))
        lines.append(f"| {level} | 协议检查器 | 规则：{'、'.join(item['sanitizer_rules']) or '无'} | | | | | | | |")
    hole = report['barrier']['1']['summary']['models']['vcache2'].get('smallest_failing')
    if hole:
        lines += ['', f"级别 1 的最小失败现场：负载 `{hole['script']}`，第 {hole['p']} 个事件后崩溃，丢失写 {hole.get('lost')}，"
                  f"判定 {hole['verdict']}：{hole['detail']}。"]
    lines += ['', '## 3. 变异分析（植入缺陷）', '',
              f"变异得分：{report['mutation_score']['killed']}/{report['mutation_score']['total']} 被杀死，"
              f"{report['mutation_score']['equivalent']} 个判定为等价变异体。模型：有序前缀 + 撕裂写。", '',
              '| 编号 | 缺陷 | 结论 | 检出负载/总负载 | 仅字节差异负载 | 协议检查器首要规则 | 最小化后的复现负载 |',
              '| ---: | --- | --- | ---: | ---: | --- | --- |']
    for m in report['mutants']:
        rules = '、'.join(f'{k}×{v}' for k, v in sorted(m['sanitizer_primary_rules'].items())) or '无'
        minimal = m.get('minimised', {}).get('minimal')
        lines.append(f"| {m['id']} | {m['name']}：{m['description']} | {m['verdict']} | {m['detected_workloads']}/{m['workloads']} "
                     f"| {m['benign_only_workloads']} | {rules} | {('`' + minimal + '`') if minimal else '—'} |")
    f = report['fidelity']
    perf = report['performance']
    lines += ['', '## 4. 模型保真度（与真实内核差分）', '',
              f"{f['scripts']} 个种子负载的全部 {f['states']} 个有序前缀崩溃镜像交给真实 xv6 内核启动恢复："
              f"恢复写序列与恢复后磁盘逐字节一致 {f['agree']} 个，不一致 {len(f['disagreements'])} 个。", '',
              '## 5. 性能', '',
              f"- 原生内核阶段共判定 {perf['native_states']} 个崩溃状态，离线探索 CPU 时间 {perf['native_explore_cpu_seconds']} 秒，"
              f"录制 CPU 时间 {perf['native_record_cpu_seconds']} 秒。",
              f"- 离线模型每状态 {perf['model_seconds_per_state'] * 1e6:.0f} 微秒；真实内核启动恢复每状态 {perf['kernel_seconds_per_state']} 秒；"
              f"比值约 {perf['speedup']} 倍。",
              f"- 全流程墙钟时间 {perf['wall_seconds']} 秒，{report['workers']} 个并行进程。"]
    tests = args.archive / 'usertests.json'
    if tests.exists():
        lines += ['', '## 6. 加固内核回归', '', '| 屏障级别（编译期默认） | usertests | 用时（秒） |', '| ---: | --- | ---: |']
        for r in json.loads(tests.read_text())['rows']:
            lines.append(f"| {r['barrier']} | {'ALL TESTS PASSED' if r['passed'] else '失败：' + str(r['error'])} | {r['seconds']} |")
    lines += ['', f"基础设施错误：{len(report['infrastructure_errors'])} 条。"]
    (args.archive / 'REPORT.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(args.archive / 'REPORT.md')
    return 0


def replay(args):
    traces = args.archive / 'traces'
    index = json.loads((traces / 'index.json').read_text(encoding='utf-8'))
    files = {p.name for p in traces.glob('*.json.gz') if p.is_file() and not p.is_symlink()}
    # Check both membership and count so duplicates cannot mask a missing trace.
    if (not isinstance(index, list) or not index or len(index) != len(files)
            or any(not isinstance(e, dict) or not isinstance(e.get('file'), str) for e in index)
            or {e['file'] for e in index} != files):
        print('Invalid trace index: expected every .json.gz file exactly once in a nonempty archive',
              file=sys.stderr)
        return 1
    with gzip.open(traces / 'base.img.gz', 'rb') as f:
        base = f.read()
    states = 0
    for entry in index:
        trace = tracing.Trace.load(traces / entry['file'])
        got = compact(analyse(base, trace, entry['models']))
        if got != entry['expected']:
            print(f"MISMATCH {entry['file']}\n  expected {entry['expected']}\n  got      {got}")
            return 1
        states += sum(m['states'] for m in got['models'].values())
    print(f'replayed {len(index)} archived traces, {states} crash states: all verdicts reproduced')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    r = sub.add_parser('run')
    r.add_argument('--depth', type=int, default=4, help='bounded-exhaustive workload length')
    r.add_argument('--random', type=int, default=300, help='number of random workloads')
    r.add_argument('--jobs', type=int, default=os.cpu_count() or 1)
    r.add_argument('--out', type=Path)
    r.add_argument('--archive', type=Path, help='new directory for traces + report')
    r.set_defaults(func=run)
    u = sub.add_parser('usertests')
    u.add_argument('--timeout', type=int, default=2400)
    u.add_argument('--out', type=Path)
    u.set_defaults(func=usertests)
    g = sub.add_parser('render')
    g.add_argument('archive', type=Path)
    g.set_defaults(func=render)
    p = sub.add_parser('replay')
    p.add_argument('archive', type=Path)
    p.set_defaults(func=replay)
    args = parser.parse_args()
    if getattr(args, 'archive', None) and args.command == 'run' and args.archive.exists():
        parser.error('archive destination must not exist')
    raise SystemExit(args.func(args))


if __name__ == '__main__':
    main()
