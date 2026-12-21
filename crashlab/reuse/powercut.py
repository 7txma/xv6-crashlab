"""Check a controlled volatile write followed by a stock-kernel reboot.

Unlike the synthetic image experiment, the only disk written by the collector
is the seed disk before the FIRST boot. The second guest inherits the backing
file unchanged. Replay checks the measured before/after hashes and both logs.
"""
from collections import Counter
import re

from ..trace import Trace
from .checks import ROOT, SEED_DIR, compare, digest, read_bytes, require
from .gate import GATE, Plan, check_serial, header, probe_bytes, raw_serial
from .records import describe_read, field
from .scenarios import Scenario, catalogue
from .serial import CAPTURE, read_payload, unbase64

POWERCUT = 'powercut-v1.json'
FORMAT = 'crashlab.powercut.v1'


def cache_bytes():
    return read_bytes(ROOT / 'workloads/volatile_clear.c').replace(b'\r\n', b'\n')


def cut_plans(experiment):
    """Same wrap stimulus, three controllers, plus an earlier stop while waiting."""
    wrap = next(s for s in catalogue(2) if s.name == 'wrap')
    pause = Scenario('before_drain', wrap.setup, wrap.suffix[:wrap.suffix.index('drained')])
    entries = []
    traces = {}
    for trial, item in enumerate(experiment.legacy['trials']):
        name, clear = item['source'], item['clear']
        if name not in traces:
            traces[name] = Trace.load(SEED_DIR / 'traces' / name)
        trace = traces[name]
        writes = [i for i, e in enumerate(trace.ev, 1) if e[0] == 'W']
        barrier = trace.quiet.index(writes[clear-1] + 1)
        for rule, script in [('guard', wrap), ('guard', pause), ('both', wrap), ('reject', wrap)]:
            entries.append(Plan(len(entries)+1, trial, name, clear, trace.script, barrier,
                                trace, rule, 2, script))
    require(0 < len(entries) < 32768, 'bad interruption plan count')
    return entries


def metadata(experiment, entries):
    return dict(format=FORMAT, upstream=read_bytes(ROOT / 'UPSTREAM_COMMIT').decode().strip(),
                probe_sha256=digest(probe_bytes()), cache_sha256=digest(cache_bytes()),
                plan_sha256=digest(header(entries).encode()), base_sha256=digest(experiment.layout.base))


def read_trials(experiment):
    return {d.trial for d in experiment.read_cases}


def check_restart(experiment, disk, raw, label):
    """MIT kernel/log.c prints only the destination, not the block contents."""
    prefix = raw.partition(b'$ ')[0]
    require(b'xv6 kernel is booting' in prefix and b'CL_' not in prefix,
            label + ': expected the uninstrumented kernel')
    destinations = [(int(i), int(b)) for i, b in re.findall(
        rb'^recovering tail (\d+) dst (\d+)\r?$', prefix, re.M)]
    compare(len(destinations), prefix.count(b'recovering tail '), label + '.markers')
    compare([(i, b) for i, (b, _) in enumerate(disk.writes[:-1])], destinations,
            label + '.destinations')
    if disk.trial in read_trials(experiment):
        blob = read_payload(raw, label)
        compare(disk.content, blob, label + '.cat')
        reading = describe_read(experiment, disk, blob)
        return 'shell', reading
    if re.search(rb'\npanic: [^\r\n]+\r?\n\Z', raw):
        require(disk.kind == 'structural' and disk.path == 'early', label + ': unexpected panic')
        return 'panic', None
    require(raw.endswith(b'$ ') and b'panic:' not in raw, label + ': missing shell prompt')
    return 'shell', None


def match_controls(experiment, prior, rows, name):
    """Same policy, same inputs, different fate for the buffered clear.

    In the directsync experiment a premature grant moves the slot too,
    but the prior clear survives. Check actual C decision words in both.
    """
    direct = {(r['trial'], r['rule']): r for r in prior[GATE]['runs']
              if r['tags'] == 2 and r['scenario'] == 'wrap'}
    matched = []
    for i, row in enumerate(rows):
        if row['trial'] not in read_trials(experiment) or row['scenario'] != 'wrap':
            continue
        label = f'{name}.runs[{i}].direct'
        control = direct[row['trial'], row['rule']]
        def steps(record):
            return re.findall(rb'^CL_STEP .+$', raw_serial(record, label), re.M)
        compare(control['path'], row['path'], label + '.path')
        compare(steps(control['zlib_serial']), steps(row['cut_serial']), label + '.decisions')
        changed = control['actual_sha256'] != row['interrupted_sha256']
        compare(row['path'] == 'early', changed, label + '.disk_changed')
        matched.append(dict(cut=row['id'], direct=control['id'], disk_changed=changed))
    return matched


def check_powercut(experiment, data, prior, name=POWERCUT):
    entries = cut_plans(experiment)
    rows = field(data, 'runs', list, name)
    compare(len(entries), len(rows), name + '.runs.length')
    qemu = field(data, 'qemu', str, name)
    require(qemu.startswith('QEMU emulator version '), name + '.qemu: missing version')
    kernels = field(data, 'kernels', dict, name)
    compare(['cut', 'stock'], sorted(kernels), name + '.kernels')
    for key, code in kernels.items():
        require(isinstance(code, str) and re.fullmatch('[0-9a-f]{64}', code),
                name + '.kernels.' + key + ': invalid digest')
    require(kernels['cut'] != kernels['stock'], name + ': expected separate kernels')
    compare(dict(**metadata(experiment, entries), qemu=qemu, kernels=kernels, runs=rows), data, name)
    disks = {(d.trial, d.path): d for d in experiment.disks + experiment.stopped}
    previous = {(r['trial'], r['path']): r for r in prior[CAPTURE]['boot']}
    runs, paths, outcomes, reads, total = set(), Counter(), Counter(), [], 0
    for i, (entry, row) in enumerate(zip(entries, rows)):
        label = f'{name}.runs[{i}]'
        start = field(row, 'cut_serial', str, label)
        finish = field(row, 'restart_serial', str, label)
        raw = raw_serial(start, label + '.cut_serial')
        path, steps = check_serial(entry, raw, label, buffered=True)
        total += steps
        key = (entry.trial, path)
        require(key not in runs, label + ': duplicate physical condition')
        disk = disks[key]
        outcome, reading = check_restart(experiment, disk,
                                         unbase64(finish, label + '.restart_serial'),
                                         label + '.restart')
        compare(previous[key]['outcome'], outcome, label + '.comparison')
        compare(dict(**entry.identity(), path=path, cut_serial=start, restart_serial=finish,
                     interrupted_sha256=disk.input_sha256, recovered_sha256=disk.expected_sha256,
                     outcome=outcome), row, label)
        runs.add(key)
        if reading is not None:
            reads.append(reading)
        paths[path] += 1
        outcomes[outcome] += 1
    require(runs == set(disks), name + ': incomplete physical conditions')
    return dict(format=FORMAT, qemu=qemu, kernels=kernels, pairs=len(rows), steps=total,
                controls=match_controls(experiment, prior, rows, name),
                unique_inputs=len({r['interrupted_sha256'] for r in rows}), paths=dict(paths),
                restart=dict(outcomes), reads=reads, guest_bytes=sum(r['size'] for r in reads))
