"""Compare SPIN's Promela transition relation with Python, offline.

The finite graph is regenerated from reachable Python worlds. The separate
liveness results are read from SPIN's transcripts, not fabricated by BFS.
"""
from collections import deque
import re

from .checks import ROOT, compare, digest, read_bytes, require
from .exhaust import World, actions, dispatch
from .records import field

FORMAL = 'spin-v1.json'
FORMAT = 'crashlab.spin.v1'
MODEL = ROOT / 'labs/stage10/formal/reuse.pml'
TESTS = [(n, mode) for n in (1, 2, 3, 4) for mode in ('edges', 'fair')]
TESTS += [(2, mode) for mode in ('unfair', 'lost', 'reject', 'unsafe', 'cover')]
EVENTS = ('submit', 'cancel', 'reset', 'tick', 'drained', 'good')


def source():
    return read_bytes(MODEL).replace(b'\r\n', b'\n')


def flags(tags, mode):
    """Pinned invocation. Never turn arguments read from an archive into commands."""
    spin = ['-o1', '-o2', f'-DN={tags}']
    gcc = ['-O0', '-DNOREDUCE']
    pan = ['-m10000', '-w16', '-b']
    if mode in ('edges', 'unsafe'):
        gcc.append('-DSAFETY')
        if mode == 'edges':
            spin.append('-DLIST_STATES')
            gcc.append('-DPRINTF')
    else:
        spin.append('-DWATCH')
        pan.append('-a')
        if mode != 'unfair':
            pan.append('-f')
    if mode in ('lost', 'reject', 'unsafe', 'cover'):
        spin.append('-D' + mode.upper())
    return dict(tags=tags, mode=mode, spin=spin, gcc=gcc, pan=pan)


def encode(world, n):
    p = world.port
    def mask(keys):
        return sum(1 << (g*n+t) for g, t in keys)
    active = 2*n if p.active is None else p.active[0]*n + p.active[1]
    return (p.generation, p.cursor, active, mask(p.retired), int(p.draining),
            int(p.timeout), mask(world.late))


def transitions(n):
    start = World()
    seen, todo = {start}, deque([start])
    while todo:
        world = todo.popleft()
        for op in actions(world):
            move = dispatch(world, op, 'guard', n)
            require(not move.wrong, 'guard accepted a stale reply')
            if op.startswith('old:'):
                _, g, t = op.split(':')
                code = 6 + int(g)*n + int(t)
            else:
                code = EVENTS.index(op)
            yield (*encode(world, n), code, *encode(move.after, n))
            if move.after not in seen:
                todo.append(move.after)
                seen.add(move.after)


def rank(state, n):
    return 2 if state[4] else int(state[2] != 2*n)


def check_edges(text, n, label):
    actual = []
    for line in text.splitlines():
        if line.startswith('EDGE '):
            require(re.fullmatch(r'EDGE(?: [0-9]{1,3}){15}', line), label + ': malformed edge')
            actual.append(tuple(map(int, line.split()[1:])))
    # Sort whole tuples, retaining duplicate arcs. Comparing just cardinalities
    # could miss a wrong successor or reversed event label.
    expected = sorted(transitions(n))
    actual.sort()
    compare(len(expected), len(actual), label + '.edges.length')
    states, pending, decreasing = set(), set(), set()
    for i, (gold, observed) in enumerate(zip(expected, actual)):
        compare(gold, observed, f'{label}.edges[{i}]')
        before, code, after = observed[:7], observed[7], observed[8:]
        states.add(before)
        r = rank(before, n)
        if not r or code in (1, 2):  # no obligation yet, or cancellation/reset
            continue
        pending.add(before)
        service = code == (4 if r == 2 else 5)
        compare(r - int(service), rank(after, n), f'{label}.rank[{i}]')
        if service:
            require(before not in decreasing, label + ': multiple progress events')
            decreasing.add(before)
    require(pending == decreasing, label + ': pending call without a progress event')
    return len(states), len(actual), len(decreasing)


def number(pattern, text, label):
    found = re.findall(pattern, text, re.M)
    require(len(found) == 1, label + ': missing or duplicate verifier counter')
    return int(found[0])


def check_spin(data, name=FORMAL):
    rows = field(data, 'runs', list, name)
    version = field(data, 'version', str, name)
    compiler = field(data, 'compiler', str, name)
    require(version.startswith('Spin Version ') and compiler, name + ': verifier version')
    compare(dict(format=FORMAT, version=version, compiler=compiler, model_sha256=digest(source()),
                 runs=rows), data, name)
    compare(len(TESTS), len(rows), name + '.runs.length')
    graphs, fair, controls = [], [], []
    for i, ((tags, mode), row) in enumerate(zip(TESTS, rows)):
        label = f'{name}.runs[{i}]'
        log = field(row, 'log', str, label)
        trail = field(row, 'trail', str, label)
        compare(dict(**flags(tags, mode), log=log, trail=trail), row, label)
        require('Full statespace search for:' in log and f'({version})' in log,
                label + ': missing full search')
        require('max search depth too small' not in log and 'out of memory' not in log,
                label + ': truncated search')
        stored = number(r'^\s*(\d+) states, stored', log, label)
        errors = number(r'depth reached \d+, errors: (\d+)', log, label)
        if mode not in ('edges', 'unsafe'):
            fairness = 'disabled' if mode == 'unfair' else 'enabled'
            require(re.search(r'acceptance\s+cycles\s+\+ \(fairness '+fairness+r'\)', log)
                    and '+ (response)' in log, label + ': missing response check or wrong fairness')
        if mode in ('edges', 'fair'):
            compare(0, errors, label + '.errors')
            require('Search not completed' not in log and not trail, label + ': incomplete search')
            if mode == 'edges':
                count, arcs, obligations = check_edges(log, tags, label)
                compare(count, stored, label + '.states')
                graphs.append(dict(tags=tags, states=count, edges=arcs, obligations=obligations))
            else:
                fair.append(dict(tags=tags, product_states=stored))
        else:
            compare(1, errors, label + '.errors')
            require('trail ends after' in trail, label + ': missing replay')
            if mode in ('unfair', 'lost', 'reject'):
                require('acceptance cycle' in log and 'START OF CYCLE' in trail and
                        re.search(r'marked:\s*1\b', trail), label + ': missing nonprogress cycle')
                if mode != 'unfair':
                    compare(int(mode == 'lost'), number(r'draining:\s*(\d+)', trail, label),
                            label + '.draining')
                outcome = 'cycle'
            else:
                target = 'accepted' if mode == 'unsafe' else 'marked'
                require('assertion violated' in log and f'!({target})' in log
                        and re.search(target+r':\s*1\b', trail), label + ': missing control witness')
                outcome = 'stale' if mode == 'unsafe' else 'reachable'
            controls.append(dict(mode=mode, outcome=outcome))
    return dict(format=FORMAT, version=version, graphs=graphs, fair=fair, controls=controls)
