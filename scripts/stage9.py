#!/usr/bin/env python3
"""Run or replay the deterministic accelerator hotplug lab. Python 3.10+."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from crashlab.hotplug_checks import run_suite, simulate  # noqa: E402


def experiment(config=None):
    if config is None:
        return run_suite()
    return dict(schema=1, config=config, traces={'custom': simulate(config)}, sweep=[])


def report_text(report):
    # One line per observation keeps a changed event visible in a diff.
    lines = ['{', f'  "schema": {report["schema"]},']
    if 'config' in report:
        lines.append('  "config": ' + json.dumps(report['config']) + ',')
    lines.append('  "sweep": ' + json.dumps(report['sweep']) + ',')
    lines.append('  "traces": {')
    sections = []
    for name, rows in report['traces'].items():
        body = ',\n'.join('      ' + json.dumps(row) for row in rows)
        sections.append(f'    {json.dumps(name)}: [\n{body}\n    ]')
    lines.extend([',\n'.join(sections), '  }', '}', ''])
    return '\n'.join(lines)


def write_report(path, report):
    template = Path(__file__).with_suffix('.html').read_text(encoding='utf-8')
    data = report_text(report)
    html = template.replace('/*REPORT*/', data.replace('<', r'\u003c'))
    path.mkdir(parents=True, exist_ok=False)
    (path / 'report.json').write_text(data, encoding='utf-8', newline='\n')
    (path / 'report.html').write_text(html, encoding='utf-8', newline='\n')


def replay(path):
    saved = json.loads((path / 'report.json').read_text(encoding='utf-8'))
    if not isinstance(saved, dict) or saved.get('schema') != 1:
        raise ValueError('unexpected stage-nine report format')
    fresh = experiment(saved.get('config'))
    if json.dumps(fresh, sort_keys=True) != json.dumps(saved, sort_keys=True):
        raise ValueError('stage-nine replay mismatch')
    return fresh


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='cmd', required=True)
    run = commands.add_parser('run')
    run.add_argument('--scenario', type=Path, help='custom JSON configuration')
    run.add_argument('--out', type=Path, help='new directory for report.json and report.html')
    commands.add_parser('replay').add_argument('path', type=Path)
    args = parser.parse_args()
    try:
        if args.cmd == 'run':
            config = None
            if args.scenario:
                config = json.loads(args.scenario.read_text(encoding='utf-8-sig'))
                if not isinstance(config, dict):
                    raise ValueError('scenario must be a JSON object')
            report = experiment(config)
            if args.out:
                write_report(args.out, report)
                print(args.out / 'report.html')
        else:
            report = replay(args.path)
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    for name, trace in report['traces'].items():
        end = trace[-1]
        print(f"{name}: {len(trace)} events, {end['checkpoint']['step']} commits, "
              f"{end['rollbacks']} rollbacks, waiting={end['waiting']}, active={end['members']}")
    if report['sweep']:
        counts = [sum(r[key] for r in report['sweep'])
                  for key in ('cases', 'rollbacks', 'stale', 'slot_only')]
        print('{} schedules, {} rollbacks, {} late completions rejected, '
              '{} false matches with slot alone'.format(*counts))
    if args.cmd == 'replay':
        print('stage-nine replay matched all recorded observations')


if __name__ == '__main__':
    main()
