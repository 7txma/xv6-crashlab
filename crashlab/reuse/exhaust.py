"""Reachable-state exploration; the observer is separate from the controller.

For the safety question, a set of possible late keys is enough. The environment
can replay any member arbitrarily often until a *valid* drain. Multiplicity and
age of retired attempts never constrain an action. This is a finite quotient of
that particular single-slot transport, not a model of arbitrary devices.
"""
from collections import deque
from typing import NamedTuple

from .protocol import Decision, Port, Token, Wire, step


class World(NamedTuple):
    port: Port = Port()
    late: frozenset[Token] = frozenset()


class Move(NamedTuple):
    after: World
    decision: Decision
    wire: Wire | None
    wrong: bool


def actions(world):
    # Include ignored inputs as self-loops. The environment cannot deliver a
    # current result if no request was issued, or a stale key after a drain.
    yield from ('submit', 'cancel', 'reset', 'tick', 'drained')
    if world.port.active is not None:
        yield 'good'
    for g, t in sorted(world.late):
        yield f'old:{g}:{t}'


def dispatch(world, event, rule, tags, *, broken=False, controller=step):
    """Translate the scheduler's label into wire fields, then score the decision."""
    port, late = world
    old = event.startswith('old:')
    if old:
        _, g, t = event.split(':')
        token = (int(g), int(t))
        if token not in late and not broken:
            raise ValueError(f'{event}: stale notification not enabled')
        wire = Wire('reply', token)
    elif event == 'good':
        if port.active is None:   # a scheduled service opportunity, but nothing in flight
            return Move(world, Decision(port, 'no-request'), None, False)
        wire = Wire('reply', port.active)
    else:
        wire = Wire(event)
    decision = controller(port, wire, rule, tags)
    # Only the observer distinguishes an old from a current completion.
    wrong = decision.accepted and (event != 'good' or port.active is None)
    if port.active is not None and (decision.accepted or event in ('cancel', 'reset')):
        late = late | {port.active}
    if event == 'drained' and port.draining:
        late = frozenset()
    return Move(World(decision.state, late), decision, wire, wrong)


def path(parents, world):
    result = []
    while parents[world] is not None:
        world, event = parents[world]
        result.append(event)
    return result[::-1]


def service(world, rule, tags, controller=step):
    """Supply the promised inputs, in order, with no new cancellation or reset."""
    events = []
    if world.port.draining:
        events.append('drained')
        world = dispatch(world, 'drained', rule, tags, controller=controller).after
    if world.port.active is None:
        return False, events
    events.append('good')
    done = dispatch(world, 'good', rule, tags, controller=controller)
    return (done.decision.accepted and not done.wrong and
            done.after.port.active is None and not done.after.port.draining), events


def explore(rule, tags, *, controller=step):
    """BFS to closure over all safe prefixes. Bad edges are terminal witnesses."""
    if type(tags) is not int or not 1 <= tags <= 4:
        raise ValueError('graph limit is 1..4 tags')
    origin = World()
    parents = {origin: None}
    queue = deque([origin])
    edges = unsafe = obligations = failed = blocked = overlaps = steps = 0
    witness = progress = None
    while queue:
        world = queue.popleft()
        port, late = world
        if port.active is not None and port.active in late:
            overlaps += 1
        if port.active is not None or port.draining:
            obligations += 1
            ok, sequence = service(world, rule, tags, controller)
            if not ok:
                failed += 1
                bad = path(parents, world) + sequence
                if progress is None or len(bad) < len(progress):
                    progress = bad
            else:
                steps = max(steps, len(sequence))
        for event in actions(world):
            edges += 1
            move = dispatch(world, event, rule, tags, controller=controller)
            if move.wrong:
                unsafe += 1
                if witness is None:
                    witness = path(parents, world) + [event]
                continue
            if move.decision.action == 'wait':
                blocked += 1
            if move.after not in parents:
                parents[move.after] = (world, event)
                queue.append(move.after)
    return dict(tags=tags, rule=rule, states=len(parents), edges=edges,
                bad_edges=unsafe, overlaps=overlaps, drain_edges=blocked, shortest=witness,
                service_states=obligations, failed_service=failed, service_witness=progress,
                max_service_steps=steps if obligations and not failed else None)
