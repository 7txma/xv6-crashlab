"""Check old, lossy guest records against recomputation, without inventing evidence."""
from collections import Counter

from ..fsmodel import BSIZE
from .checks import compare, digest, require
from .storage import TARGET

ORIGINALS = ('results.json', 'recovery.json', 'boot.json', 'reads.json')


def reference(workload):
    """Independent translation of clrun.c fill(). j resets on each append."""
    payload = bytearray()
    for op in workload.split(','):
        if op == f'c:{TARGET}':
            payload.clear()
        elif op.startswith(f'a:{TARGET}:'):
            _, _, length, seed = op.split(':')
            payload.extend((int(seed)*37 + j*11 + (j >> 8)*5 + 1) % 256 for j in range(int(length)))
        elif TARGET in op:
            raise ValueError(f'unsupported reference operation: {op}')
    require(payload, 'no append to reference file')
    return bytes(payload)


def describe_read(experiment, disk, data):
    """Rebuild all legacy read fields from a model file or a new serial payload."""
    before = reference(experiment.legacy['trials'][disk.trial]['workload'])
    require(0 < len(data) <= len(before), f'W{disk.clear}: unexpected read size')
    diffs = [i for i, (a, b) in enumerate(zip(before, data)) if a != b]
    first = diffs[0] if diffs else None
    counts = Counter(i // BSIZE for i in diffs)
    row = dict(clear=disk.clear, path=disk.path, size=len(data),
               input_sha256=disk.input_sha256, file_sha256=digest(data),
               prefix_sha256=digest(before[:len(data)]), differing_bytes=len(diffs),
               first_offset=first, expected_byte=before[first] if diffs else None,
               actual_byte=data[first] if diffs else None,
               per_block=[counts[i // BSIZE] for i in range(0, len(data), BSIZE)])
    if diffs:
        row.update(expected_sample=list(before[first:first+12]), actual_sample=list(data[first:first+12]))
    require(bool(diffs) == (disk.kind == 'atomicity'), f'W{disk.clear}: unexpected byte comparison')
    return row


def field(mapping, key, cls, name):
    require(type(mapping) is dict, f'{name}: object required')
    require(key in mapping and type(mapping[key]) is cls, f'{name}.{key}: expected {cls.__name__}')
    return mapping[key]


def check_observer(experiment, doc, filename, metadata):
    """Reported shell vs panic is empirical. Check membership, then a pinned log digest."""
    shell = filename == 'boot.json'
    observed = field(doc, 'observations', list, filename)
    compare(len(experiment.disks), len(observed), filename + '.observations.length')
    rows = []
    for i, (disk, row) in enumerate(zip(experiment.disks, observed)):
        label = f'{filename}.observations[{i}]'
        expected = disk.identity()
        outcome = field(row, 'outcome', str, label)
        if shell and outcome == 'panic':
            require(disk.path == 'early' and disk.kind == 'structural',
                    f'{label}.outcome: panic outside the fault group')
            error = field(row, 'error', str, label)
            require('panic:' in error, label + '.error: no panic marker')
            expected.update(outcome='panic', matches=False, error=error)
        else:
            expected.update(outcome='shell' if shell else 'recovered',
                            actual_sha256=disk.expected_sha256,
                            recovery_blocks=[block for block, _ in disk.writes],
                            same_writes=True, same_bytes=True, fsck=disk.fsck_result, matches=True)
            if disk.kind == 'atomicity':
                expected['file_sizes'] = {TARGET: len(disk.content)}
        compare(expected, row, label)
        rows.append(expected)

    # These fields are observations, not predictions of the file-system model.
    panic = {str(i): digest(row['error'].encode('utf-8'))
             for i, row in enumerate(rows) if row['outcome'] == 'panic'}
    for index in sorted(panic.keys() | metadata['panic'].keys()):
        label = f'{filename}.observations[{index}]'
        compare(metadata['panic'].get(index), panic.get(index), label + '.outcome/error')
    expected = dict(mode='shell' if shell else 'recovery',
                    outcomes=dict(Counter(r['outcome'] for r in rows)),
                    qemu=metadata['qemu'], kernel_sha256=metadata['kernel_sha256'],
                    trials=len(rows), input_images=len({r['input_sha256'] for r in rows}),
                    matched=sum(r['matches'] for r in rows),
                    mismatches_by_path=dict(Counter(r['path'] for r in rows if not r['matches'])),
                    observations=rows)
    compare(expected, doc, filename)


def check_legacy(experiment, docs, metadata):
    compare(experiment.legacy, docs['results.json'], 'results.json')
    for name in ('recovery.json', 'boot.json'):
        check_observer(experiment, docs[name], name, metadata[name])
    expected = [describe_read(experiment, d, d.content) for d in experiment.read_cases]
    compare(expected, docs['reads.json'], 'reads.json')
    # Retain the experimental unit. The same disk bytes can occur in multiple trials.
    boot = docs['boot.json']['observations']
    early = [b for b in boot if b['path'] == 'early']
    totals = Counter(b['predicted'] if b['outcome'] == 'shell' else 'panic' for b in early)
    return dict(observations=len(boot), distinct_images=len({d.input_sha256 for d in experiment.disks}),
                early_images=len({row['input_sha256'] for row in early}), early_boot=dict(totals),
                recovery=docs['recovery.json']['outcomes'], boot=docs['boot.json']['outcomes'],
                reads=expected)
