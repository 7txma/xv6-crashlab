"""Common stimuli for classroom playback, including a deliberately broken contract."""
from collections import Counter
from typing import NamedTuple

from .checks import require
from .exhaust import World, dispatch
from .protocol import POLICIES
from .storage import ALL_PATHS


class Scenario(NamedTuple):
    name: str
    setup: tuple[str, ...]
    suffix: tuple[str, ...]
    broken: bool = False

    @property
    def events(self):
        return self.setup + ('submit',) + self.suffix


def catalogue(tags):
    retire = ('submit', 'cancel')
    full = retire * tags
    late = 'old:0:0'
    service = (late, 'drained', 'good')
    return [
        Scenario('clean', (), ('good',)),
        Scenario('silent', (), ('tick', 'tick')),
        Scenario('retry', retire, service),
        Scenario('reset', ('submit', 'reset'), service),
        Scenario('wrap', full, (late, 'tick', 'drained', 'good')),
        Scenario('two_resets', ('submit', 'reset', 'reset'), service),
        Scenario('duplicate', ('submit', 'good', 'cancel') + retire * (tags-1), service),
        Scenario('delay', full, ('tick', late, 'tick', 'drained', 'tick', 'good')),
        Scenario('lost', full, ('tick', 'tick', late, 'tick')),
        Scenario('another_queue', full + ('reset',), ('good', 'drained', 'good')),
        Scenario('unsolicited', full + ('drained',), service),
        Scenario('broken_fence', full, ('drained', late, 'good'), broken=True),
    ]


def show_token(pair):
    return list(pair) if pair is not None else None


def run(script, rule, tags):
    """Only the marked submission controls the disk branch. Freeze at first release.

    'good' is a service opportunity for the live request, if any. A blocked
    controller has no such wire event. Setup cannot release the target B4.
    """
    world = World()
    rows, outcome = [], None
    blocked = timeout = durable = False
    target = len(script.setup)
    for index, event in enumerate(script.events):
        move = dispatch(world, event, rule, tags, broken=script.broken)
        port, action, wire = move.after.port, move.decision.action, move.wire
        if index < target:
            require(not move.wrong, 'setup incorrectly consumed stale result')
        else:
            if event == 'good' and wire is not None and outcome is None:
                durable = True
            if move.decision.accepted:
                require(outcome is None, f'{rule}: double release')
                outcome = 'early' if move.wrong else 'normal'
            blocked |= port.draining
            timeout |= port.timeout
        rows.append(dict(event=event, action=action, reply=show_token(wire.token) if wire else None,
                         generation=port.generation, cursor=port.cursor, active=show_token(port.active),
                         retired=[list(pair) for pair in sorted(port.retired)], waiting=port.draining,
                         timeout=port.timeout, released=outcome, durable=durable))
        world = move.after
    path = outcome or ('durable_stop' if durable else 'held')
    return dict(target=target, steps=rows, path=path, blocked=blocked, timed_out=timeout)


def survey(tags, storage):
    """The statistical unit is one marked request, not one boot per animated step."""
    regular, exceptions, totals = {}, {}, {}
    for script in catalogue(tags):
        dest = exceptions if script.broken else regular
        dest[script.name] = {rule: run(script, rule, tags) for rule in POLICIES}
    for rule in POLICIES:
        trials = [case[rule] for case in regular.values()]
        counts = Counter(r['path'] for r in trials)
        distribution = {name: counts[name] for name in ALL_PATHS}
        effects = Counter()
        for route, number in distribution.items():
            for kind, affected in storage[route].items():
                effects[kind] += number * affected
        totals[rule] = dict(marked=len(trials), paths=distribution,
                            stale_accepted=counts['early'], valid_completed=counts['normal'],
                            stalled=counts['held'] + counts['durable_stop'],
                            waited=sum(t['blocked'] for t in trials),
                            timed_out=sum(t['timed_out'] for t in trials),
                            projected=dict(effects), projections=sum(effects.values()))
    return dict(tags=tags, cases=regular, excluded=exceptions, totals=totals)
