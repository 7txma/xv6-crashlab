#!/usr/bin/env python3
"""Diagnose and minimize completed-write prefixes from a stage-two campaign."""
import argparse
import json
from pathlib import Path
import re
import struct

from check_image import check_image
from stage2 import sha


def signature(detail):
    for pattern, code in [
        (r'^unreachable allocated inode$', 'unreachable-inode'),
        (r'^bitmap mismatch at block \d+$', 'bitmap-mismatch'),
        (r'^duplicate block \d+$', 'duplicate-block'),
        (r'^directory \d+: dangling entry$', 'dangling-entry'),
        (r'^directory \d+: (wrong parent|invalid root parent|invalid dot entries)$', 'directory-parent'),
        (r'^directory \d+: wrong link count$', 'directory-links'),
        (r'^CL_FAIL', 'workload-content'),
    ]:
        if re.search(pattern, detail):
            return code
    return 'unclassified'


def diagnose(source, verify_images=False):
    source = Path(source).resolve()
    report = json.loads((source / 'report.json').read_text())
    cases = report['cases']
    groups = {}
    traces = {}
    for variant in sorted({row['variant'] for row in cases}):
        if variant not in ('normal', 'early-clear'):
            raise ValueError('unsupported variant')
        text = (source / variant / 'control.log').read_text()
        writes = [(int(n), int(b)) for n, b in re.findall(r'CL_WRITE (\d+) (\d+)', text)]
        rows = sorted((r for r in cases if r['variant'] == variant), key=lambda r: r['cut'])
        if not writes or [n for n, _ in writes] != list(range(1, len(writes)+1)) or 'CL_DONE' not in text:
            raise ValueError('invalid control trace')
        if [r['cut'] for r in rows] != list(range(1, len(writes)+1)):
            raise ValueError('incomplete prefix coverage')
        traces[variant] = writes
        for row in rows:
            cut = row['cut']
            log = (source / variant / f'cut-{cut:03d}.log').read_text()
            prefix = [(int(n), int(b)) for n, b in re.findall(r'CL_WRITE (\d+) (\d+)', log)]
            if prefix != writes[:cut] or not re.search(rf'CL_STOP {cut}\s', log) or row['block'] != writes[cut-1][1]:
                raise ValueError('cut trace differs from control prefix')
            if row['status'] not in ('PASS', 'FAIL'):
                raise ValueError('invalid case status')
            if verify_images:
                image = (source / row['crash_image']).resolve()
                if not image.is_relative_to(source):
                    raise ValueError('image path escapes campaign')
                if sha(image) != row['crash_sha256']:
                    raise ValueError('crash image checksum mismatch')
                recovered = source / variant / f'cut-{cut:03d}-recovered.img'
                try:
                    check_image(recovered)
                    detail = None
                except ValueError as error:
                    detail = str(error)
                # Recheck structural failures; content/boot failures require guest replay.
                if detail is not None and (row['status'] != 'FAIL' or detail != row['detail']):
                    raise ValueError('recovered image disagrees with recorded result')
                if detail is None and signature(row['detail']) in ('unreachable-inode', 'bitmap-mismatch', 'duplicate-block', 'dangling-entry', 'directory-parent', 'directory-links'):
                    raise ValueError('recorded structural failure no longer reproduces')
            if row['status'] == 'FAIL':
                groups.setdefault((variant, signature(row['detail'])), []).append(row)
    findings = []
    for (variant, code), rows in sorted(groups.items()):
        first = min(rows, key=lambda r: r['cut'])
        finding = dict(variant=variant, signature=code, failing_cuts=[r['cut'] for r in rows],
                       shortest_prefix=first['cut'], detail=first['detail'],
                       crash_image=first['crash_image'], crash_sha256=first['crash_sha256'],
                       writes=traces[variant][:first['cut']],
                       reproduction=dict(command=f"crashcase run {first['cut']} {int(variant == 'early-clear')} {report.get('operations', 3)}",
                                         recovery_command=f"crashcase check any {report.get('operations', 3)}",
                                         base_sha256=report['base_sha256'], kernel_sha256=report['kernel_sha256']))
        if verify_images:
            data = (source / first['crash_image']).read_bytes()
            logstart = struct.unpack_from('<I', data, 1024+20)[0]
            finding['committed_log_entries_at_crash'] = struct.unpack_from('<I', data, logstart*1024)[0]
        findings.append(finding)
    return dict(source_report_sha256=sha(source / 'report.json'), model=report['model'],
                verification='image-hashes-and-recovered-structure' if verify_images else 'archived-traces-only',
                cases=len(cases), failures=sum(r['status'] == 'FAIL' for r in cases), findings=findings,
                minimality='Exhaustive shortest completed-write prefix per variant/signature for this fixed workload; no operation deletion or new guest replay.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign', type=Path)
    parser.add_argument('--verify-images', action='store_true')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    result = diagnose(args.campaign, args.verify_images)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(f"{result['cases']} prefixes, {result['failures']} failures, {len(result['findings'])} groups: {args.output}")


if __name__ == '__main__':
    main()
