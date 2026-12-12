#!/usr/bin/env python3
"""Exhaustively reduce the fixed create/write workload using fresh QEMU runs."""
import argparse
import json
from pathlib import Path
import time

from stage2 import ROOT, campaign
from stage3 import signature


def select_minima(reports):
    groups = {}
    for mask, report in reports.items():
        for row in report['cases']:
            if row['status'] == 'FAIL':
                key = (row['variant'], signature(row['detail']))
                # Unknown infrastructure errors must never count as a reduced bug.
                if key[1] == 'unclassified':
                    raise ValueError('unclassified failure requires investigation')
                groups.setdefault(key, []).append((mask, row))
    return [dict(variant=key[0], signature=key[1], operations=mask,
                 operation_count=mask.bit_count(), cut=row['cut'], detail=row['detail'],
                 crash_image=f'ops-{mask}/' + row['crash_image'], crash_sha256=row['crash_sha256'])
            for key, candidates in sorted(groups.items())
            for mask, row in [min(candidates, key=lambda item: (item[0].bit_count(), item[1]['cut']))]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--timeout', type=int, default=45)
    args = parser.parse_args()
    out = ROOT / 'results' / f'reduction-{time.strftime("%Y%m%d-%H%M%S")}'
    out.mkdir(parents=True)
    print(f'Artifacts: {out}', flush=True)
    try:
        reports = {}
        for mask in (0, 1, 3):
            directory = out / f'ops-{mask}'
            directory.mkdir()
            campaign(directory, args.timeout, mask)
            reports[mask] = json.loads((directory / 'report.json').read_text())
            if any(r['status'] != 'PASS' for r in reports[mask]['cases'] if r['variant'] == 'normal'):
                raise ValueError('normal-version regression')
        minima = select_minima(reports)
        if not minima:
            raise ValueError('no reproducible defect')
        result = dict(status='PASS', masks_tested=[0, 1, 3], minima=minima,
                      scope='All dependency-valid subsequences of create/write; shortest completed-write cut per signature. Write without create is invalid on a fresh image.')
        (out / 'reduction.json').write_text(json.dumps(result, indent=2) + '\n')
    except Exception as error:
        (out / 'error.json').write_text(json.dumps(dict(status='ERROR', error=str(error)), indent=2))
        raise


if __name__ == '__main__':
    main()
