#!/usr/bin/env python3
"""Exhaustive create/write/unlink and mkdir/rmdir crash regression suite."""
import argparse
import json
import os
from pathlib import Path
import shutil
import time

from stage2 import ROOT, campaign
from stage3 import diagnose, signature
from reduce_case import select_minima

WORKLOADS = {0: 'empty', 1: 'create', 3: 'create-write', 5: 'create-unlink',
             7: 'create-write-unlink', 8: 'mkdir', 24: 'mkdir-rmdir'}


def summarize(reports):
    if set(reports) != set(WORKLOADS):
        raise ValueError('incomplete workload coverage')
    rows = []
    for mask, report in reports.items():
        if report.get('operations') != mask:
            raise ValueError('workload identity mismatch')
        cases = report['cases']
        if any(c['status'] != 'PASS' for c in cases if c['variant'] == 'normal'):
            raise ValueError('normal-version regression')
        if any(c['variant'] not in ('normal', 'early-clear') or
               c['status'] not in ('PASS', 'FAIL') for c in cases):
            raise ValueError('invalid case result')
        failures = [c for c in cases if c['status'] == 'FAIL']
        if any(signature(c['detail']) == 'unclassified' for c in failures):
            raise ValueError('unclassified failure requires investigation')
        rows.append(dict(mask=mask, workload=WORKLOADS[mask], cuts=len(cases),
                         failures=len(failures),
                         signatures=sorted({signature(c['detail']) for c in failures})))
    minima = select_minima(reports)
    if not minima:
        raise ValueError('no planted defect detected')
    return dict(status='PASS', workloads=rows, total_cuts=sum(r['cuts'] for r in rows),
                controls=2 * len(reports), minima=minima,
                scope='All dependency-valid subsequences within create/write/unlink and mkdir/rmdir; operation-count then completed-write-prefix minima per variant/signature across this finite suite. No arbitrary syscall reduction or physical power-loss claim.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--timeout', type=int, default=45)
    parser.add_argument('--archive', type=Path, help='new archive directory (JSON and logs only)')
    args = parser.parse_args()
    if os.name != 'posix':
        parser.error('run in Linux/WSL')
    if args.archive and args.archive.exists():
        parser.error('archive destination must not exist')
    out = ROOT / 'results' / f'stage4-{time.strftime("%Y%m%d-%H%M%S")}-{time.time_ns() % 1000000:06d}'
    out.mkdir(parents=True)
    print(f'Artifacts: {out}', flush=True)
    try:
        reports = {}
        for mask, name in WORKLOADS.items():
            directory = out / f'ops-{mask}'
            directory.mkdir()
            print(f'Workload: {name}', flush=True)
            campaign(directory, args.timeout, mask)
            report = json.loads((directory / 'report.json').read_text())
            reports[mask] = report
            if mask:
                diagnosis = diagnose(directory, verify_images=True)
                (directory / 'diagnosis.json').write_text(json.dumps(diagnosis, indent=2) + '\n')
            # Fail immediately on normal regressions or unclassified failures.
            if any(c['status'] != 'PASS' and (c['variant'] == 'normal' or
                   signature(c['detail']) == 'unclassified') for c in report['cases']):
                raise ValueError(f'workload {name}: regression or infrastructure error')
        result = summarize(reports)
        (out / 'suite.json').write_text(json.dumps(result, indent=2) + '\n')
        if args.archive:
            args.archive.mkdir(parents=True)
            for file in out.rglob('*'):
                relative = file.relative_to(out)
                if 'build' not in relative.parts and file.suffix in ('.json', '.log'):
                    dest = args.archive / relative
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(file, dest)
        print(json.dumps(result, indent=2), flush=True)
    except Exception as error:
        (out / 'error.json').write_text(json.dumps(dict(status='ERROR', error=str(error)), indent=2))
        raise


if __name__ == '__main__':
    main()
