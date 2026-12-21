"""Transfer exercise: how much of a reset domain does an acknowledgement cover?

This is a synthetic, frozen cohort with a single pending fence. Nothing here
queries hardware. A report bit proves that one member's old messages have been
drained; it is neither a health sample nor a successful data completion.
"""
from collections import Counter
from itertools import product

from ..hotplug_checks import scenarios, simulate
from .checks import require
from .exhaust import World, dispatch
from .protocol import Wire, step

MANAGERS = ('any', 'single', 'union')


def stage9_scopes():
    """Recover the scope of the same reset action in the two older scenarios."""
    out = {}
    source = scenarios()
    for name in ('ascend-reset', 'ascend-shared-reset'):
        trace = simulate(source[name])
        i = next(j for j, r in enumerate(trace) if r['event']['op'] == 'reset')
        row = trace[i]
        changed = [k for k, (a, b) in enumerate(zip(trace[i-1]['devices'], row['devices']))
                   if a['generation'] != b['generation']]
        out[name] = dict(event=i+1, requested=row['event']['slot'], affected=changed,
                         retry_members=row['members'])
    return out


def authorize(manager, full, first, second):
    """Only the member masks of this one pending fence are visible here."""
    if manager == 'any':
        return bool(first or second)
    if manager == 'single':
        return first == full or second == full
    if manager == 'union':
        return first | second == full
    raise ValueError('unknown coverage rule')


def pending():
    world = World()
    # One tag; two resets return to generation zero. All members are now fenced.
    for event in ('submit', 'reset', 'reset', 'submit'):
        world = dispatch(world, event, 'guard', 1).after
    require(world.port.draining and world.late == {(0, 0)}, 'missing precondition')
    return world


def evaluate(size, first, second):
    require(type(size) is int and 1 <= size <= 4, 'domain size must be 1..4')
    full = (1 << size) - 1
    require(all(type(bits) is int and 0 <= bits <= full for bits in (first, second)),
            'coverage mask outside domain')
    observed = first | second
    original = pending()
    outcomes = {}
    for manager in MANAGERS:
        if not authorize(manager, full, first, second):
            outcomes[manager] = 'stalled' if observed == full else 'wait'
            continue
        wrong = False
        for i in range(size):
            # Acting on the manager's decision restarts every local controller.
            # Only members explicitly covered by the two receipts are clean.
            port = step(original.port, Wire('drained'), 'guard', 1).state
            confirmed = observed & (1 << i)
            actual = World(port, frozenset() if confirmed else original.late)
            event = 'good' if confirmed else 'old:0:0'
            move = dispatch(actual, event, 'guard', 1)
            require(move.decision.accepted, 'unexpected missing group contribution')
            wrong |= move.wrong
        outcomes[manager] = 'unsafe' if wrong else 'complete'
    return dict(first=first, second=second, uncovered=full ^ observed, outcomes=outcomes)


def coverage():
    groups = []
    for n in range(1, 5):
        pairs = product(range(1 << n), repeat=2)
        rows = [evaluate(n, x, y) for x, y in pairs]
        totals = {m: dict(Counter(r['outcomes'][m] for r in rows)) for m in MANAGERS}
        groups.append(dict(size=n, trials=len(rows), totals=totals, rows=rows))
    return dict(format='crashlab.domain.v1', stage9=stage9_scopes(), domains=groups)
