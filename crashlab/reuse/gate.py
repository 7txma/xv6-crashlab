"""Cross-check the independent C port at the actual xv6 commit/reuse sites."""
from collections import Counter
from dataclasses import dataclass
import re
import zlib

from ..trace import Trace, parse_events
from .checks import ROOT, SEED_DIR, compare, digest, read_bytes, require
from .protocol import POLICIES
from .records import field
from .scenarios import Scenario, catalogue, run
from .serial import unbase64

GATE = 'gate-v1.json'
PROBE = ROOT / 'workloads/reuse_gate.c'
FORMAT = 'crashlab.gate.v1'
CODES = dict(submit='S', cancel='C', reset='R', tick='T', drained='D', good='G')
CODES['old:0:0'] = 'A'
END = rb'CL_GATE_END [01]\r?\n\Z'


@dataclass
class Plan:
    number: int
    trial: int
    source: str
    clear: int
    workload: str
    barrier: int
    trace: Trace
    rule: str
    tags: int
    script: Scenario

    def command(self):
        # Only a small index crosses the xv6 syscall interface.
        return f'clrun {(self.number << 16) | 512} {self.workload}'

    def params(self):
        return [self.barrier, POLICIES.index(self.rule), self.tags, len(self.script.setup)]

    def identity(self):
        return dict(id=self.number, trial=self.trial, clear=self.clear, source=self.source,
                    scenario=self.script.name, rule=self.rule, tags=self.tags)


def plans(experiment):
    entries = []
    for d in experiment.read_cases:
        if d.path != 'early':
            continue
        trace = Trace.load(SEED_DIR / 'traces' / d.source)
        writes = [i for i, e in enumerate(trace.ev, 1) if e[0] == 'W']
        barrier = trace.quiet.index(writes[d.clear-1] + 1)
        for tags in (1, 2, 3, 4):
            for script in catalogue(tags):
                for rule in POLICIES:
                    # Full two-tag matrix. Also exercise wrap at other sizes.
                    if tags != 2 and (script.name != 'wrap' or rule not in ('both', 'guard')):
                        continue
                    entries.append(Plan(len(entries)+1, d.trial, d.source, d.clear, trace.script,
                                        barrier, trace, rule, tags, script))
    require(0 < len(entries) < 32768, 'bad gate plan count')
    return entries


def header(entries):
    rows = ['static const struct cl_plan cl_plans[] = {']
    for item in entries:
        params = ', '.join(map(str, item.params()))
        code = ''.join(CODES[e] for e in item.script.events)
        rows.append('  {' + params + ', "' + code + '"},')
    return '\n'.join(rows + ['};', ''])


def probe_bytes():
    return read_bytes(PROBE).replace(b'\r\n', b'\n')


def raw_serial(text, name):
    stream = zlib.decompressobj()
    try:
        data = stream.decompress(unbase64(text, name), 256 << 10)
    except zlib.error as exc:
        raise ValueError(name + ': invalid compressed serial data') from exc
    require(stream.eof and not stream.unused_data, name + ': incomplete, extra or oversized stream')
    return data


def write_line(event, code='W'):
    _, block, payload = event
    return f"CL_{code} {block} {payload.rstrip(bytes(1)).hex()}."


def check_serial(plan, raw, where, *, buffered=False):
    """Check the exact input, every C state, the FLUSH position and disk output."""
    echo = b'$ ' + plan.command().encode() + b'\n'
    require(raw.count(echo) == 1, where + ': missing command echo')
    log = raw.partition(echo)[2]
    require(log.startswith(b'CL_ARM 0 2\n') and log.count(b'CL_GATE_BEGIN ') == 1,
            where + ': missing gate entry')
    require(re.search(END, log), where + ': missing gate exit')
    actual = run(plan.script, plan.rule, plan.tags)
    path = actual['path']
    p = plan.trace.quiet[plan.barrier]  # 1-based FLUSH event position
    clear, reuse = plan.trace.ev[p-2], plan.trace.ev[p]
    begin = 'CL_GATE_BEGIN ' + ' '.join(map(str, plan.params()))
    compare(int(buffered), log.count(b'CL_BUF '), where + '.buffered')
    if buffered:
        require((write_line(clear, 'BUF') + '\n' + begin + '\n').encode() in log,
                where + ': missing or changed volatile clear')
    expected = [begin]
    durable = False
    steps = 0
    for i, s in enumerate(actual['steps']):
        steps += 1
        if s['durable'] and not durable:
            if buffered:
                expected.append(write_line(clear))
            expected.append('CL_F')
            durable = True
        n = plan.tags
        active = s['active']
        key = -1 if active is None else n*active[0] + active[1]
        retired = sum(1 << (n*g+t) for g, t in s['retired'])
        values = [i, s['generation'], s['cursor'], key, retired, int(s['waiting']),
                  int(s['timeout']), int(s['action'] == 'complete')]
        expected.append('CL_STEP ' + ' '.join(map(str, values)))
        if s['released']:
            break
    granted = path in ('normal', 'early')
    if granted:
        expected.append(write_line(reuse))
    expected.append(f'CL_GATE_END {int(granted)}')
    tail = log[log.index(b'CL_GATE_BEGIN '):]
    lines = [line.decode('ascii') for line in tail.splitlines()
             if line.startswith((b'CL_GATE_', b'CL_STEP ', b'CL_F', b'CL_W '))]
    compare(expected, lines, where + '.gate')
    # Compare every prior block including data to the independent stage-eight
    # recording. ONLY the selected B4 and next slot write may vary.
    promised = plan.trace.ev[:p-1-int(buffered and not durable)]
    if durable:
        promised.append(('F',))
    if granted:
        promised.append(reuse)
    events = [e for e in parse_events(log) if e[0] in ('W', 'F')]
    compare(len(events), log.count(b'CL_W ') + log.count(b'CL_F'), where + '.markers')
    compare(len(promised), len(events), where + '.events.length')
    for index, (a, b) in enumerate(zip(promised, events)):
        require(a == b, f'{where}.events[{index}]: changed disk event')
    return path, steps


def check_gate(experiment, data, name=GATE):
    entries = plans(experiment)
    rows = field(data, 'runs', list, name)
    compare(len(entries), len(rows), name + '.runs.length')
    qemu = field(data, 'qemu', str, name)
    kernel = field(data, 'kernel_sha256', str, name)
    require(qemu.startswith('QEMU emulator version '), name + '.qemu: missing version')
    require(re.fullmatch('[0-9a-f]{64}', kernel), name + '.kernel_sha256: invalid digest')
    compare(dict(format=FORMAT, qemu=qemu, kernel_sha256=kernel, runs=rows,
                 probe_sha256=digest(probe_bytes()), plan_sha256=digest(header(entries).encode()),
                 base_sha256=digest(experiment.layout.base)), data, name)
    normal = {d.trial: d for d in experiment.disks if d.path == 'normal'}
    counts, broken, steps = Counter(), Counter(), 0
    for i, (plan, row) in enumerate(zip(entries, rows)):
        where = f'{name}.runs[{i}]'
        serial = field(row, 'zlib_serial', str, where)
        raw = raw_serial(serial, where + '.zlib_serial')
        path, size = check_serial(plan, raw, where)
        steps += size
        (broken if plan.script.broken else counts)[path] += 1
        # In this separate run, nothing removes the clear from the disk.
        # The QEMU drive uses directsync. Even an early release preserves it.
        reused = path in ('normal', 'early')
        disk = normal[plan.trial] if reused else experiment.stopped[plan.trial]
        compare(dict(**plan.identity(), path=path, zlib_serial=serial, actual_sha256=disk.input_sha256),
                row, where)
    return dict(format=FORMAT, qemu=qemu, kernel_sha256=kernel, observations=len(entries),
                steps=steps, compliant_inputs=dict(counts), broken_contract=dict(broken))
