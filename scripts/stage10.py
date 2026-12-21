#!/usr/bin/env python3
"""CrashLab 第十阶段　有限编号与日志复用，默认离线运行。"""
import argparse
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crashlab.reuse.archive import replay  # noqa: E402
from crashlab.reuse.checks import ARCHIVE, decode, json_text, read_bytes, require  # noqa: E402
from crashlab.reuse.continuations import build, plan  # noqa: E402
from crashlab.reuse.domain import evaluate  # noqa: E402
from crashlab.reuse.exhaust import World, dispatch, explore  # noqa: E402
from crashlab.reuse.faults import FAULTS, fault_sweep, witness_table  # noqa: E402
from crashlab.reuse.formal import check_spin  # noqa: E402
from crashlab.reuse.gate import check_gate  # noqa: E402
from crashlab.reuse.powercut import check_powercut  # noqa: E402
from crashlab.reuse.protocol import POLICIES  # noqa: E402
from crashlab.reuse.report import render, summary  # noqa: E402
from crashlab.reuse.serial import check_capture  # noqa: E402


def arguments():
    ap = argparse.ArgumentParser(description=__doc__)
    commands = ap.add_subparsers(dest='action', required=True)
    check = commands.add_parser('replay', help='只读复算及核对归档')
    check.add_argument('archive', type=Path)
    check.add_argument('--capture', type=Path, help='另验本地新采集的 capture-v1.json')
    check.add_argument('--gate', type=Path, help='另验本地新采集的 gate-v1.json')
    check.add_argument('--powercut', type=Path, help='另验同盘重启记录 powercut-v1.json')
    check.add_argument('--spin', type=Path, help='另验本地 SPIN 模型验证记录 spin-v1.json')
    formal = commands.add_parser('spin', help='可选，使用 SPIN 与 GCC 检验安全和公平条件下的进度')
    formal.add_argument('--out', required=True, type=Path, help='尚不存在的目录')
    for op, help_text in [('run', '生成独立网页、JSON 和 Markdown 报告'),
                          ('capture', '可选 QEMU 实测恢复、启动和读取'),
                          ('gate', '可选 QEMU 实测内核日志槽放行行为'),
                          ('powercut', '可选 QEMU 暂存清头写并用原版内核重启同一虚拟盘')]:
        command = commands.add_parser(op, help=help_text)
        command.add_argument('--out', type=Path, required=True, help='尚不存在的目录')
        if op != 'run':
            command.add_argument('--jobs', type=int, choices=range(1, 9), default=3)
    trace = commands.add_parser('trace', help='输入自己的调度，或查询最短反例')
    trace.add_argument('--tags', type=int, choices=range(1, 5), default=2)
    trace.add_argument('--rule', choices=POLICIES, default='guard')
    trace.add_argument('events', nargs='*', help='submit cancel reset old:0:0 tick drained good')
    suffix = commands.add_parser('plan', help='给定任意合法前缀，找最短误收后缀和合法完成对照')
    suffix.add_argument('--tags', type=int, choices=range(1, 5), default=2)
    suffix.add_argument('--rule', choices=POLICIES, default='both')
    suffix.add_argument('--steady', action='store_true', help='只在后续搜索中禁用取消和重建')
    suffix.add_argument('events', nargs='*', help='已有输入，例 submit good submit')
    faults = commands.add_parser('faults', help='搜索八种错误改法的反例')
    faults.add_argument('--show', choices=FAULTS, help='显示指定变异的逐步输出')
    faults.add_argument('--tags', type=int, choices=range(1, 5), default=2)
    domain = commands.add_parser('domain', help='两个排空回执能否覆盖同一复位域')
    domain.add_argument('--size', type=int, choices=range(1, 5), default=2)
    domain.add_argument('--first', type=int, default=1, help='第一张回执的成员掩码')
    domain.add_argument('--second', type=int, default=0, help='第二张回执的成员掩码')
    cat = commands.add_parser('bytes', help='查看已核验的三条用户态字节流')
    cat.add_argument('--clear', type=int, required=True, help='清头写序号')
    cat.add_argument('--offset', type=int, help='十进制偏移，默认首处差异')
    witness = commands.add_parser('witness', help='导出一例可独立核验的错误块与三组完整读取')
    witness.add_argument('--clear', type=int, required=True)
    witness.add_argument('--out', type=Path, required=True, help='尚不存在的目录')
    return ap


def trace_inputs(args):
    if not args.events:
        print(json_text(explore(args.rule, args.tags), pretty=True), end='')
        return
    world = World()
    for i, event in enumerate(args.events, 1):
        move = dispatch(world, event, args.rule, args.tags)
        world = move.after
        p = world.port
        print(f'{i:02} {event:12} {move.decision.action:11} active={p.active} '
              f'retired={sorted(p.retired)} draining={p.draining} timeout={p.timeout}')
        if move.wrong:
            print('反例成立，旧通知被误收。停止展开。')
            break


def show_bytes(evidence, args):
    observations = [(r, blob) for r, blob in zip(evidence.history['reads'], evidence.files)
                    if r['clear'] == args.clear]
    require(len(observations) == 3, '此边界没有三组读取记录')
    damaged = next(r for r, _ in observations if r['path'] == 'early')
    offset = damaged['first_offset'] if args.offset is None else args.offset
    require(0 <= offset < min(len(blob) for _, blob in observations), '偏移超出文件长度')
    for row, blob in observations:
        print(f"W{row['clear']} {row['path']:7} [{offset}] {blob[offset:offset+16].hex(' ')}")
    print(f"整份文件有 {damaged['differing_bytes']} 个不同字节，首处在 {damaged['first_offset']}。")


def main(argv=None):
    ap = arguments()
    args = ap.parse_args(argv)
    try:
        if args.action == 'trace':
            return trace_inputs(args)
        if args.action == 'plan':
            print(json_text(plan(build(args.rule, args.tags), args.events, args.steady),
                            pretty=True), end='')
            return
        if args.action == 'domain':
            print(json_text(evaluate(args.size, args.first, args.second), pretty=True), end='')
            return
        if args.action == 'faults':
            for f in fault_sweep(args.tags):
                if not args.show or f['id'] == args.show:
                    r = f['result']
                    print(f"{f['id']}　{f['label']}　误收边 {r['bad_edges']}，"
                          f"进度失败状态 {r['failed_service']}")
                    if args.show:
                        lines = witness_table(args.show, args.tags)
                        print('\n'.join(lines) or '该编号范围内未发现反例')
            return
        if hasattr(args, 'out'):
            require(not args.out.exists() and not args.out.is_symlink(),
                    f'请指定尚不存在的新目录 / {args.out}')
        evidence = replay(getattr(args, 'archive', ARCHIVE))
        if args.action == 'bytes':
            return show_bytes(evidence, args)
        if args.action == 'spin':
            from crashlab.reuse.spin_capture import collect_spin
            print(json_text(collect_spin(args.out), pretty=True), end='')
            return
        if args.action == 'witness':
            from crashlab.reuse.witness import export_witness
            export_witness(evidence, args.clear, args.out)
            print('独立复核脚本　', args.out / 'verify_witness.py')
            return
        if args.action in ('capture', 'gate', 'powercut'):
            if args.action == 'capture':
                from crashlab.reuse.capture import collect
                result = collect(evidence.model, evidence.records, args.out, args.jobs)
            elif args.action == 'gate':
                from crashlab.reuse.gate_capture import collect_gate
                result = collect_gate(evidence.model, args.out, args.jobs)
            else:
                from crashlab.reuse.powercut_capture import collect_powercut
                result = collect_powercut(evidence.model, evidence.records, args.out, args.jobs)
            print(json_text(result, pretty=True), end='')
            return
        details = []
        if args.action == 'run':
            render(evidence, args.out)
            details.append(str(args.out / 'report.html'))
        elif args.action == 'replay':
            if args.capture:
                doc = decode(read_bytes(args.capture), args.capture.name)
                result, _ = check_capture(evidence.model, doc, evidence.records, args.capture.name)
                details.append('本地采集复核通过 ' + json_text(result).rstrip())
            if args.gate:
                doc = decode(read_bytes(args.gate), args.gate.name)
                result = check_gate(evidence.model, doc, args.gate.name)
                details.append('本地内核对照复核通过 ' + json_text(result).rstrip())
            if args.powercut:
                doc = decode(read_bytes(args.powercut), args.powercut.name)
                result = check_powercut(evidence.model, doc, evidence.records, args.powercut.name)
                details.append(f"同盘重启复核通过　{result['pairs']} 对启动，"
                               f"{len(result['reads'])} 次文件读回，{result['guest_bytes']} 字节")
            if args.spin:
                doc = decode(read_bytes(args.spin), args.spin.name)
                result = check_spin(doc, args.spin.name)
                details.append(f"本地 SPIN 记录复核通过　{result['version']}")
        print('离线复核通过。本次未启动 QEMU。')
        print('\n'.join(summary(evidence) + details))
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        ap.error(str(exc))


if __name__ == '__main__':
    if sys.platform == 'win32':
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding='utf-8')
    main()
