#!/usr/bin/env python3
"""Compare the 16 commit FLUSH policies on the stage-eight archived seeds."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crashlab.barriers import study  # noqa: E402


def render(report):
    template = Path(__file__).with_suffix('.html').read_text(encoding='utf-8')
    payload = json.dumps(report, separators=(',', ':')).replace('<', '\\u003c')
    return template.replace('__REPORT_JSON__', payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--drops', type=int, choices=(1, 2), default=2)
    parser.add_argument('--window', type=int, choices=range(1, 9), default=8)
    parser.add_argument('--verify', action='store_true',
                        help='also re-run all policies independently with the original explorer')
    parser.add_argument('--out', type=Path, help='new directory for report.json and offline report.html')
    args = parser.parse_args()
    if args.out and args.out.exists():
        parser.error('output directory already exists')
    try:
        r = study(args.archive, args.drops, args.window, args.verify)
        if args.out:
            html = render(r)
            args.out.mkdir(parents=True)
            (args.out / 'report.json').write_text(json.dumps(r, indent=2) + '\n', encoding='utf-8')
            (args.out / 'report.html').write_text(html, encoding='utf-8')
    except (OSError, ValueError, KeyError, EOFError) as error:
        parser.error(str(error))
    print(f"{r['workloads']} seeds, {r['transactions']} transactions, {r['projections']} matched projections")
    print(f"window={r['window']} drops={r['drops']} nested=False")
    print('B1234   states   violations   failing seeds')
    for p in r['policies']:
        print(f" {p['keep']}   {p['states']:6}   {p['failures']:10}   {p['failing_workloads']:13}")
    print(f"{r['states']} policy cases, {r['judgments']} shared judgments")
    print('Inclusion-minimal passing policies:', ', '.join(r['minimal']) or 'none')
    if args.verify:
        print(f"Direct comparison passed for all {r['workloads'] * len(r['policies'])} seed/policy pairs")
    if r['probe']:
        print(f"Verified four-cut probe: {r['probe']['script']}, lose W(p-1) at p={r['probe']['cuts']}")
    else:
        print('No separating four-cut probe found in the tested adjacent losses')


if __name__ == '__main__':
    main()
