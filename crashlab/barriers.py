"""Compare all static subsets of the four commit FLUSH sites in a stage-8 trace.

Number writes (not events) from 1. A lost set D at cut p is reachable for a
policy iff its last completed flush before W_p covered fewer than min(D)
writes. Reachable policies share a disk image but may have *different* legal
transaction boundaries. Group by that lower bound before sharing a judgment.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import replace
import gzip
import hashlib
from itertools import combinations
import json

from .explore import Explorer, FAILURES
from .fsmodel import Layout
from .gen import SEEDS
from .sanitizer import sanitize
from .trace import Trace

POLICIES = tuple(f'{i:04b}' for i in range(16))  # B1, B2, B3, B4


def sites(base, trace):
    """Validate the recorded WAL phases and map write ordinals to FLUSH sites."""
    if (trace.bug != 0 or trace.barrier != 2 or not trace.ev or not trace.quiet
            or trace.quiet[0] != 0 or trace.quiet[-1] != len(trace.ev)
            or any(a >= b for a, b in zip(trace.quiet, trace.quiet[1:]))
            or trace.op_at != sorted(trace.op_at)
            or any(not 0 <= pos <= len(trace.ev) for pos in trace.op_at)):
        raise ValueError('expected a complete, unmutated level-2 trace')
    layout = Layout(base)
    result = {}
    writes = 0
    for start, end in zip(trace.quiet, trace.quiet[1:]):
        phases = []
        for event in trace.ev[start:end]:
            if event == ('F',):
                result[writes] = phases.count('F')
                phases.append('F')
                continue
            if event[0] != 'W':
                raise ValueError('unexpected trace event')
            _, block, data = event
            writes += 1
            role = layout.role(block)
            if role == 'log-header':
                phases.append('C' if layout.header(data)[0] else 'E')
            elif role == 'log-data':
                phases.append('L')
            elif role in ('inode', 'bitmap', 'data'):
                phases.append('H')
            else:
                raise ValueError(f'unexpected write to block {block}')
        n = phases.count('L')
        if not n or ''.join(phases) != 'L' * n + 'FCF' + 'H' * n + 'FEF':
            raise ValueError(f'invalid commit phases at event {start + 1}')
    if sanitize(base, trace, expect_barriers=True):
        raise ValueError('invalid WAL control trace')
    return result


def project(trace, keep):
    """Remove FLUSH events, remapping both transaction and operation markers."""
    if keep not in POLICIES:
        raise ValueError('expected four bits in B1..B4 order')
    ev, counts = [], [0]
    site = 0
    for event in trace.ev:
        if event != ('F',) or keep[site] == '1':
            ev.append(event)
        if event == ('F',):
            site = (site + 1) % 4
        counts.append(len(ev))
    return replace(trace, ev=ev, quiet=[counts[q] for q in trace.quiet],
                   op_at=[counts[q] for q in trace.op_at],
                   barrier={'0000': 0, '1110': 1, '1111': 2}.get(keep, -1))


def compare(base, trace, drops=2, window=8, verify=False):
    """One shared sweep, optionally checked against 16 ordinary explorations."""
    if drops not in (1, 2) or not 1 <= window <= 8:
        raise ValueError('expected drops in 1..2 and window in 1..8')
    flushes = sites(base, trace)
    plain = project(trace, '0000')
    explorer = Explorer(base, plain)
    if explorer.control_errors():
        raise ValueError('inconsistent non-crash boundary')
    counts = {keep: Counter() for keep in POLICIES}
    witnesses = {}
    adjacent = defaultdict(set)
    last = dict.fromkeys(POLICIES, 0)
    judgments = 0
    previous = 0
    # With all FLUSHes removed, vcache enumerates the union of all lost sets.
    # Recovery always runs to completion, even for the all-zero policy.
    for where, overlay, _ in explorer.vcache(drops=drops, window=window, nested=False):
        p, lost = where['p'], where['lost']
        if p != previous:
            # Every cut has at least the candidate where just W_p is lost.
            # A FLUSH after W_p takes effect only at the *next* cut.
            if previous in flushes:
                for keep in POLICIES:
                    if keep[flushes[previous]] == '1':
                        last[keep] = previous
            previous = p
            txn = plain.txn_of(p)
            floors = {k: bisect_right(plain.quiet, w) - 1 for k, w in last.items()}
        groups = defaultdict(list)
        for keep, flushed in last.items():
            if flushed < lost[0]:
                groups[floors[keep]].append(keep)
        for floor, policies in groups.items():
            verdict, detail = explorer.judge(overlay, set(range(floor, txn + 1)))
            judgments += 1
            for keep in policies:
                counts[keep][verdict] += 1
                if verdict in FAILURES and lost == [p - 1]:
                    adjacent[p].add(keep)
                if verdict in FAILURES and keep not in witnesses:
                    blocks = [plain.ev[i - 1][1] for i in lost]
                    block = plain.ev[p - 1][1]
                    witnesses[keep] = dict(script=trace.script, txn=txn, cut=p, lost=lost,
                                           block=block, role=explorer.layout.role(block),
                                           lost_blocks=blocks, lost_roles=list(map(explorer.layout.role, blocks)),
                                           floor=floor, verdict=verdict, detail=detail)
    if verify:
        for keep in POLICIES:
            ref = Explorer(base, project(trace, keep)).run(
                'vcache', drops=drops, window=window, nested=False)
            if counts[keep] != ref['classes']:
                raise ValueError(f'{trace.script} / {keep}: differs from direct exploration')
    return counts, witnesses, judgments, adjacent


def signatures(cuts, hits):
    """A 1 means the specified loss is reachable AND causes a violation."""
    return {k: ''.join('1' if k in hits[p] else '0' for p in cuts) for k in POLICIES}


def find_probe(hits):
    """Find four binary tests separating all 16 policies on a single workload.

    Four is the information-theoretic minimum. To attain it, all 16 result
    strings must occur, so each column must split the policies exactly 8:8.
    Keep only the earliest occurrence of each distinct balanced column.
    """
    columns = {}
    for p in sorted(hits):
        if len(hits[p]) == 8:
            columns.setdefault(frozenset(hits[p]), p)
    for cuts in combinations(columns.values(), 4):
        codes = signatures(cuts, hits)
        if len(set(codes.values())) == 16:
            return dict(cuts=list(cuts), signatures=codes)
    return None


def check_probe(base, trace, probe):
    """Re-evaluate each test on the original per-policy stage-8 model."""
    sites(base, trace)
    cuts = probe['cuts']
    if (len(cuts) != 4 or len(set(cuts)) != 4
            or any(not 2 <= p <= trace.writes for p in cuts)
            or len(set(probe['signatures'].values())) != 16):
        raise ValueError('invalid four-cut probe')
    hits = defaultdict(set)
    for keep in POLICIES:
        projected = project(trace, keep)
        explorer = Explorer(base, projected)
        # Translate event offsets back to write ordinals independently of sites().
        writes = [i for i, e in enumerate(projected.ev, 1) if e[0] == 'W']
        pairs = {(writes[p - 1], writes[p - 2]): p for p in cuts}
        for where, overlay, legal in explorer.vcache(drops=1, window=2, nested=False):
            p = pairs.get((where['p'], where['lost'][0]))
            if p is not None and explorer.judge(overlay, legal)[0] in FAILURES:
                hits[p].add(keep)
    if signatures(cuts, hits) != probe['signatures']:
        raise ValueError('probe differs from direct exploration')


def minimal_policies(passing):
    """Compute inclusion-minimal sets without assuming monotonicity."""
    masks = {int(s, 2) for s in passing}
    return [f'{m:04b}' for m in sorted(masks) if not any(n != m and n & m == n for n in masks)]


def study(archive, drops=2, window=8, verify=False):
    """Use the matched, fault-free stage-8 seed triples as experimental controls."""
    root = archive / 'traces'
    with gzip.open(root / 'base.img.gz', 'rb') as f:
        base = f.read()
    digest = hashlib.sha256(base).hexdigest()
    if digest != json.loads((archive / 'report.json').read_text(encoding='utf-8'))['base_sha256']:
        raise ValueError('base image does not match the archive report')
    entries = json.loads((root / 'index.json').read_text(encoding='utf-8'))
    index = {e['file']: e['expected'] for e in entries}
    if len(index) != len(entries):
        raise ValueError('duplicate trace in index')
    totals = {k: Counter() for k in POLICIES}
    failing = defaultdict(list)
    judgments = transactions = 0
    probes = []
    for i, script in enumerate(SEEDS):
        names = [f'b0-r{level}-{i:02d}.json.gz' for level in range(3)]
        if any(n not in index for n in names):
            raise ValueError(f'missing trace for seed {i}')
        native, partial, full = [Trace.load(root / n) for n in names]
        if (full.script != script or project(full, '0000') != native
                or project(full, '1110') != partial):
            raise ValueError(f'projection mismatch for {names[2]}')
        counts, witnesses, calls, adjacent = compare(base, full, drops, window, verify)
        candidate = find_probe(adjacent)
        if candidate:
            probes.append(dict(candidate, script=script, file=names[2], writes=full.writes))
        if (drops, window) == (2, 8):
            for level, keep in [(1, '1110'), (2, '1111')]:
                expected = index[names[level]]['models']['vcache2']
                if (sum(counts[keep].values()) != expected['states']
                        or counts[keep] != expected['classes']):
                    raise ValueError(f'archived verdict mismatch for {names[level]}')
        judgments += calls
        transactions += len(full.quiet) - 1
        for keep, classes in counts.items():
            totals[keep].update(classes)
            if keep in witnesses:
                failing[keep].append(dict(file=names[2], **witnesses[keep]))

    policies = []
    for keep, classes in totals.items():
        example = min(failing[keep], default=None, key=lambda w: (
            w['script'].count(','), w['cut'], len(w['lost']), w['file']))
        policies.append(dict(keep=keep, states=sum(classes.values()), classes=dict(classes),
                             failures=sum(classes[v] for v in FAILURES),
                             failing_workloads=len(failing[keep]), witness=example))
    probe = min(probes, default=None, key=lambda x: (x['writes'], x['file']))
    if probe:
        check_probe(base, Trace.load(root / probe['file']), probe)
    return dict(workloads=len(SEEDS), transactions=transactions, projections=2 * len(SEEDS),
                base_sha256=digest, drops=drops, window=window, nested=False,
                states=sum(p['states'] for p in policies), judgments=judgments, probe=probe,
                minimal=minimal_policies(p['keep'] for p in policies if not p['failures']),
                policies=policies)
