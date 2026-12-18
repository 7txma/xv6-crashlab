#!/usr/bin/env python3
"""Build and verify portable CrashLab evidence ZIP bundles."""
import argparse
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import zipfile

from stage2 import sha
from stage6 import check

MAX_FILES = 2048
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
RESERVED = {'con', 'prn', 'aux', 'nul'} | {
    f'{prefix}{n}' for prefix in ('com', 'lpt') for n in range(1, 10)}


def validate_entries(entries):
    if not entries or len(entries) > MAX_FILES:
        raise ValueError('invalid bundle file count')
    names = set()
    total = 0
    for entry in entries:
        name = entry.filename
        path = PurePosixPath(name)
        if (not name or name != entry.orig_filename or path.is_absolute() or path.as_posix() != name
                or any(c in name for c in '\\:<>"|?*')
                or any(ord(c) < 32 for c in name)
                or any(p in ('.', '..') or p.endswith((' ', '.'))
                       or p.split('.')[0].casefold() in RESERVED for p in path.parts)):
            raise ValueError(f'unsafe bundle path: {name}')
        if not (name.startswith('evidence/') or name in ('report/report.json', 'report/report.md')):
            raise ValueError(f'unexpected bundle path: {name}')
        mode = entry.external_attr >> 16
        if (entry.is_dir() or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                or entry.flag_bits & 1):
            raise ValueError(f'unsupported bundle entry: {name}')
        if name.casefold() in names:
            raise ValueError(f'duplicate bundle path: {name}')
        names.add(name.casefold())
        total += entry.file_size
        if entry.file_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
            raise ValueError('bundle size limit exceeded')
    for name in names:
        if any(str(parent) in names for parent in PurePosixPath(name).parents):
            raise ValueError('bundle file/directory collision')
    if not {'report/report.json', 'report/report.md'} <= names:
        raise ValueError('missing bundle reports')


def verify_bundle(bundle):
    with zipfile.ZipFile(bundle) as archive:
        entries = archive.infolist()
        validate_entries(entries)
        with tempfile.TemporaryDirectory(prefix='crashlab-bundle-') as temp:
            root = Path(temp)
            # All metadata is validated before writing; never extract into a user directory.
            for entry in entries:
                target = root / entry.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as src, target.open('xb') as dest:
                    shutil.copyfileobj(src, dest)
            result = check(root / 'evidence', root / 'report/report.json')
    return dict(result, verification='portable-evidence-bundle',
                bundle_sha256=sha(Path(bundle)), bundle_files=len(entries))


def build(source, report, output):
    source, report, output = Path(source), Path(report), Path(output)
    if output.exists():
        raise ValueError('output must not exist')
    if output.resolve().is_relative_to(source.resolve()):
        raise ValueError('output must be outside evidence')
    check(source, report)
    files = [(f'evidence/{p.relative_to(source).as_posix()}', p)
             for p in source.rglob('*') if p.is_file()]
    files += [('report/report.json', report), ('report/report.md', report.with_suffix('.md'))]
    with tempfile.TemporaryDirectory(prefix='crashlab-pack-') as temp:
        bundle = Path(temp) / 'evidence.zip'
        with zipfile.ZipFile(bundle, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, path in sorted(files):
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | 0o644) << 16
                entry.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(entry, path.read_bytes())
        result = verify_bundle(bundle)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('xb') as dest, bundle.open('rb') as src:
            shutil.copyfileobj(src, dest)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    pack = commands.add_parser('pack')
    pack.add_argument('--source', type=Path, required=True)
    pack.add_argument('--report', type=Path, required=True)
    pack.add_argument('--output', type=Path, required=True)
    verify = commands.add_parser('verify')
    verify.add_argument('bundle', type=Path)
    args = parser.parse_args()
    try:
        result = (build(args.source, args.report, args.output) if args.command == 'pack'
                  else verify_bundle(args.bundle))
    except (ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile,
            RuntimeError, NotImplementedError) as error:
        parser.exit(1, f'FAIL: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
