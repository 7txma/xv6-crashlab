#!/usr/bin/env python3
"""Validate archived evidence and publish a reproducible Markdown/JSON report."""
import argparse
import json
from pathlib import Path
import re

from stage2 import ROOT, sha
from stage3 import diagnose
from stage4 import WORKLOADS, summarize


def verify(source):
    source = Path(source)
    reports = {}
    rows = []
    for mask, name in WORKLOADS.items():
        directory = source / f'ops-{mask}'
        report = json.loads((directory / 'report.json').read_text())
        reports[mask] = report
        if report['qemu_cache'] != 'directsync':
            raise ValueError('unsupported cache model')
        for key in ('base_sha256', 'kernel_sha256'):
            if not re.fullmatch('[0-9a-f]{64}', report[key]):
                raise ValueError('invalid artifact digest')
        for variant in ('normal', 'early-clear'):
            control = (directory / variant / 'control.log').read_text()
            recovery = (directory / variant / 'control-recovery.log').read_text()
            expected = {0: 'absent', 1: 'empty', 3: 'full', 5: 'absent',
                        7: 'absent', 8: 'directory', 24: 'absent'}[mask]
            if 'CL_DONE' not in control or f'CL_PASS {expected}' not in recovery:
                raise ValueError('invalid control evidence')
            if mask == 0 and 'CL_WRITE ' in control:
                raise ValueError('empty workload has writes')
            if any(token in control + recovery for token in ('CL_FAIL', 'panic:')):
                raise ValueError('control failure')
            cases = [c for c in report['cases'] if c['variant'] == variant]
            rows.append(dict(mask=mask, workload=name, variant=variant,
                             cuts=len(cases), failures=sum(c['status'] == 'FAIL' for c in cases)))
        if mask:
            diagnosis = diagnose(directory)
            saved = json.loads((directory / 'diagnosis.json').read_text())
            # Image-only fields are unavailable in the portable archive.
            for key in ('source_report_sha256', 'model', 'cases', 'failures'):
                if diagnosis[key] != saved[key]:
                    raise ValueError(f'diagnosis mismatch: {key}')
            findings = [{k: v for k, v in f.items() if k != 'committed_log_entries_at_crash'}
                        for f in saved['findings']]
            if json.loads(json.dumps(diagnosis['findings'])) != findings:
                raise ValueError('diagnosis findings mismatch')
        elif report['cases']:
            raise ValueError('empty workload has cases')
    suite = summarize(reports)
    if suite != json.loads((source / 'suite.json').read_text()):
        raise ValueError('suite summary mismatch')
    manifest = {p.relative_to(source).as_posix(): sha(p)
                for p in sorted(source.rglob('*')) if p.is_file()}
    return dict(status='PASS', verification='archived-traces-only',
                total_cuts=suite['total_cuts'], controls=suite['controls'],
                rows=rows, minima=suite['minima'], evidence_sha256=manifest)


def render(result):
    lines = ['# 第五阶段实验交付报告', '',
             '验证模式：归档轨迹复核。未重新执行 QEMU，未复核未归档的磁盘镜像。', '',
             f"共 {result['total_cuts']} 个崩溃点、{result['controls']} 个控制组。", '',
             '| 用例 | 版本 | 崩溃点 | 失败点 |', '| --- | --- | ---: | ---: |']
    for r in result['rows']:
        lines.append(f"| {r['workload']} | {r['variant']} | {r['cuts']} | {r['failures']} |")
    lines += ['', '## 有限候选集中的最小反例', '',
              '| 故障类别 | 操作 mask | 操作数 | 写完成前缀 |', '| --- | ---: | ---: | ---: |']
    for m in result['minima']:
        lines.append(f"| {m['signature']} | {m['operations']} | {m['operation_count']} | {m['cut']} |")
    lines += ['', '模型限制：单核、串行、1024 字节块写原子且按序保留；不覆盖撕裂写、重排、设备缓存丢失和恢复中再次崩溃。', '',
              '失败来自 early-clear 已知植入缺陷，不代表发现上游 xv6 新 Bug。', '',
              'JSON 清单保存输入证据的 SHA-256，供后续比对；清单本身不是数字签名或独立真实性证明。', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'docs/validation/stage4-20261217')
    parser.add_argument('--output', type=Path, required=True, help='new output directory')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('output directory must not exist')
    if args.output.resolve().is_relative_to(args.source.resolve()):
        parser.error('output must be outside source evidence')
    result = verify(args.source)
    args.output.mkdir(parents=True)
    (args.output / 'report.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    (args.output / 'report.md').write_text(render(result), encoding='utf-8')
    print(f"PASS: {result['total_cuts']} cuts, {result['controls']} controls; {args.output}")


if __name__ == '__main__':
    main()
