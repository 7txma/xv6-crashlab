#!/usr/bin/env python3
"""Check an evidence archive against a previously saved stage-five report."""
import argparse
import json
from pathlib import Path, PurePosixPath
import re

from stage2 import sha
from stage5 import render, verify


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key: {key}')
        result[key] = value
    return result


def check(source, report):
    source, report = Path(source), Path(report)
    if source.is_symlink() or not source.is_dir():
        raise ValueError('source must be a regular directory')
    saved = json.loads(report.read_text(encoding='utf-8'), object_pairs_hook=unique_object)
    manifest = saved.get('evidence_sha256')
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError('missing evidence manifest')
    for name, digest in manifest.items():
        path = PurePosixPath(name)
        if (not name or path.is_absolute() or '..' in path.parts
                or '\\' in name or ':' in name or path.as_posix() != name):
            raise ValueError(f'unsafe manifest path: {name}')
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError(f'invalid digest: {name}')
    actual = {}
    for path in sorted(source.rglob('*')):
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise ValueError(f'linked evidence path: {path}')
        if path.is_file():
            actual[path.relative_to(source).as_posix()] = sha(path)
        elif not path.is_dir():
            raise ValueError(f'unsupported evidence entry: {path}')
    if actual.keys() != manifest.keys():
        raise ValueError('evidence file set mismatch')
    for name, digest in manifest.items():
        if actual[name] != digest:
            raise ValueError(f'evidence checksum mismatch: {name}')
    current = verify(source)
    if current != saved:
        raise ValueError('recomputed report mismatch')
    markdown = report.with_suffix('.md')
    if markdown.read_text(encoding='utf-8') != render(current):
        raise ValueError('Markdown report mismatch')
    return dict(status='PASS', verification='archived-evidence-integrity',
                files=len(actual), total_cuts=current['total_cuts'],
                controls=current['controls'], report_sha256=sha(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    try:
        result = check(args.source, args.report)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f'FAIL: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
