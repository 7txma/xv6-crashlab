"""From a completion decision to a crash image, then to user-visible bytes.

The event stream includes writes and FLUSHes. w is a 1-based write number,
whereas p is a 1-based position in that stream. We cross-check two independent
ways to build each image before trusting its predicted recovery.
"""
from collections import Counter
from dataclasses import dataclass, replace
import gzip

from ..barriers import SEEDS, sites
from ..explore import Explorer, FAILURES
from ..fsmodel import Layout, fsck
from ..trace import Trace
from .checks import SEED_DIR, compare, decode, digest, read_bytes, require
from .comparison import ablation, controls

PATHS = ('normal', 'held', 'early')
ALL_PATHS = PATHS + ('durable_stop',)
TARGET = 'd/a'


@dataclass
class DiskCase:
    trial: int
    source: str
    clear: int
    path: str
    kind: str
    overlay: dict
    writes: list
    input_sha256: str
    expected_sha256: str
    fsck_result: str
    content: bytes | None

    def identity(self):
        return dict(source=self.source, clear=self.clear, path=self.path, trial=self.trial,
                    predicted=self.kind, input_sha256=self.input_sha256,
                    expected_sha256=self.expected_sha256)


@dataclass
class Experiment:
    layout: Layout
    legacy: dict
    disks: list[DiskCase]
    explanations: list[dict]
    stopped: list[DiskCase]

    @property
    def read_cases(self):
        # Use each semantic failure and BOTH controls for the same boundary.
        return [d for d in self.disks if self.legacy['trials'][d.trial]['early']['kind'] == 'atomicity']


def check_disk(layout, data):
    found = {}

    def observe(name, blob):
        if name == TARGET:
            found[name] = blob

    try:
        fsck(layout, data, on_file=observe)
    except ValueError as exc:
        return str(exc), None
    return 'ok', found.get(TARGET)


def without_flush(trace, pos):
    require(trace.ev[pos - 1] == ('F',), 'expected a completed FLUSH')
    def remap(offsets):
        return [i - int(i >= pos) for i in offsets]
    return replace(trace, ev=trace.ev[:pos-1] + trace.ev[pos:], barrier=-1,
                   quiet=remap(trace.quiet), op_at=remap(trace.op_at))


def verdict(model, image, legal):
    kind, detail = model.judge(image, legal)
    return dict(kind=kind, detail=detail, violation=kind in FAILURES)


def replay_writes(trace, w, path):
    """Direct construction, independent of Explorer.vcache and its drop logic."""
    require(path in ALL_PATHS, 'unknown disk path')
    writes = [e for e in trace.ev if e[0] == 'W']
    cut = w if path in ('held', 'durable_stop') else w + 1
    return {b: data for i, (_, b, data) in enumerate(writes[:cut], 1)
            if path in ('normal', 'durable_stop') or i != w}


def case(layout, trace, images, trial, row, path):
    w = row['clear']
    overlay = replay_writes(trace, w, path)
    require(overlay == images[path], f"{row['source']} W{w} {path}: image builders differ")
    expected = layout.materialize(layout.recover(overlay))
    consistency, content = check_disk(layout, expected)
    kind = row[path]['kind']
    require((kind == 'structural') == (consistency != 'ok'), f'fsck mismatch at W{w}')
    return DiskCase(trial, row['source'], w, path, kind, overlay,
                    layout.recovery_writes(overlay), digest(layout.materialize(overlay)),
                    digest(expected), consistency, content)


def boundaries(base, trace, source):
    flushes = sites(base, trace)
    observed = Explorer(base, trace)
    require(not observed.control_errors(), f'{source}: inconsistent no-crash control')
    writes = [p for p, e in enumerate(trace.ev, 1) if e[0] == 'W']
    for w, site in flushes.items():
        if site != 3 or w == len(writes):
            continue
        clear, reuse = writes[w-1:w+1]
        barrier = clear + 1
        require(reuse == barrier+1 and barrier in trace.quiet, 'unexpected B4 position')
        head, slot = trace.ev[clear-1][1], trace.ev[reuse-1][1]
        layout = observed.layout
        require(layout.role(head) == 'log-header' and layout.role(slot) == 'log-data',
                f'{source}: wrong roles at W{w}')
        promised, covered = observed.legal_vcache(reuse)
        require(covered == barrier, 'B4 did not cover the clear')
        images = dict(normal=observed.pre[reuse])
        outcomes = dict(normal=verdict(observed, images['normal'], promised))
        # One B4 has not completed. Preserve ALL other FLUSHes. The hypothetical
        # transport permits the next write to persist first if the host lets it run.
        model = Explorer(base, without_flush(trace, barrier))
        for where, overlay, legal in model.vcache(drops=1, window=2, nested=False):
            p = where['p']
            if p > reuse-1:
                break
            if p not in (clear, reuse-1) or where['lost'] != [clear]:
                continue
            if p == clear:
                images['held'] = overlay
                outcomes['held'] = verdict(model, overlay, legal)
            else:
                images['early'] = overlay
                outcomes['early'] = verdict(model, overlay, promised)
                outcomes['relaxed'] = verdict(model, overlay, legal)
        require(set(images) == set(PATHS), f'{source}: missing drop case at W{w}')
        require(not outcomes['held']['violation'] and not outcomes['normal']['violation'],
                f'{source}: control failed at W{w}')
        row = dict(source=source, workload=trace.script, clear=w, reuse=w+1, **outcomes)
        # Give the student the concrete block reached through the obsolete header.
        _, targets = layout.header(layout.get(images['early'], head))
        index = slot - layout.logstart - 1
        require(0 <= index < len(targets), 'no target associated with reused slot')
        detail = dict(header=head, slot=slot, target=targets[index],
                      target_role=layout.role(targets[index]), legal=sorted(promised))
        if outcomes['early']['kind'] == 'atomicity':
            detail['legal_files'] = [
                dict(txn=j, size=observed.quiet_state(j)[TARGET][1],
                     blake2b_64=observed.quiet_state(j)[TARGET][4]) for j in sorted(promised)]
        # A controller which refuses even the genuine completion can stall
        # *after* the clear is durable. Do not model it as a lost clear.
        images['durable_stop'] = observed.pre[barrier]
        durable, covered = observed.legal_vcache(barrier)
        require(covered == barrier, 'drained prefix does not include its B4')
        detail['durable_stop'] = verdict(observed, images['durable_stop'], durable)
        yield row, images, detail


def seed_files():
    names = ['base.img.gz'] + [f'b0-r2-{i:02d}.json.gz' for i in range(len(SEEDS))]
    return ['report.json'] + ['traces/' + name for name in names]


def compute(archive=SEED_DIR):
    traces = archive / 'traces'
    base = gzip.decompress(read_bytes(traces / 'base.img.gz'))
    report = decode(read_bytes(archive / 'report.json'), 'stage8/report.json')
    compare(report['base_sha256'], digest(base), 'base.img.gz')
    layout = Layout(base)
    rows, disks, explanations, stopped = [], [], [], []
    transactions = 0
    for i, script in enumerate(SEEDS):
        source = f'b0-r2-{i:02d}.json.gz'
        trace = Trace.load(traces / source)
        compare(script, trace.script, source)
        transactions += len(trace.quiet)-1
        for row, images, detail in boundaries(base, trace, source):
            for path in PATHS:
                disks.append(case(layout, trace, images, len(rows), row, path))
            extended = dict(row, durable_stop=detail['durable_stop'])
            stopped.append(case(layout, trace, images, len(rows), extended, 'durable_stop'))
            rows.append(row)
            explanations.append(detail)
    require(len(rows) == transactions - len(SEEDS), 'missing a reuse boundary')
    stats = {p: dict(Counter(r[p]['kind'] for r in rows)) for p in (*PATHS, 'relaxed')}
    legacy = dict(baseline='f944d36', ablation=ablation(), seeds=len(SEEDS),
                  transactions=transactions, boundaries=len(rows), stats=stats,
                  affected_seeds=len({r['source'] for r in rows if r['early']['violation']}),
                  cases=controls(rows), trials=rows)
    return Experiment(layout, legacy, disks, explanations, stopped)
