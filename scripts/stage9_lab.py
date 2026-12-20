#!/usr/bin/env python3
"""Export self-contained student and reference editions of the I/O lab."""
import argparse
from pathlib import Path
from shutil import copyfile

ROOT = Path(__file__).resolve().parents[1]
TRACES = 'docs/validation/stage8-20261218/traces/'
FILES = [
    'LICENSE', 'xv6/LICENSE', 'UPSTREAM_COMMIT', 'docs/stage9-ai.md',
    TRACES + 'base.img.gz', TRACES + 'b0-r2-01.json.gz',
    'docs/validation/stage9-hotplug/qemu.json', 'docs/validation/stage9-hotplug/report.json',
    'workloads/stage9-ascend.json',
    'scripts/stage9.py', 'scripts/stage9.html', 'scripts/stage9_qemu.py',
    'scripts/test_stage9_lab.py', 'scripts/test_stage9.py',
    *['crashlab/' + name + '.py' for name in (
        '__init__', 'barriers', 'explore', 'fsmodel', 'gen', 'sanitizer', 'trace',
        'hotplug', 'hotplug_checks')],
]


def export(path):
    path.mkdir(parents=True, exist_ok=False)
    for edition in ('student', 'answer'):
        sources = {name: name for name in FILES}
        sources['README.md'] = 'labs/stage9/README.md'
        sources['crashlab/io_rules.py'] = 'labs/stage9/starter.py'
        if edition == 'answer':
            sources['crashlab/io_rules.py'] = 'crashlab/io_rules.py'
            sources['docs/stage9.md'] = 'docs/stage9.md'
        for name, source in sources.items():
            dest = path / edition / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            copyfile(ROOT / source, dest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='new directory')
    args = parser.parse_args()
    try:
        export(args.output)
    except OSError as exc:
        parser.error(str(exc))
    print('Wrote student/ and answer/ under', args.output)
