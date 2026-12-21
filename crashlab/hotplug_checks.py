"""Scenarios and independent safety checks for the stage-nine virtual pool."""
from dataclasses import asdict
from itertools import permutations

from .hotplug import Pool, reference


def require(condition, message):
    if not condition:
        raise ValueError(message)


def event(op, slot=None, generation=1, **fields):
    if slot is not None:
        fields.update(slot=slot, generation=generation)
    return dict(op=op, **fields)


def done(slot, attempt, generation=1):
    return event('complete', slot, generation, attempt=attempt)


def dcmi(slot, health, seq=1, generation=1, rc=0):
    return dict(op='dcmi', card_id=slot, device_id=0, generation=generation,
                seq=seq, rc=rc, health=health)


def connect(slot, generation=1, ascend=False):
    observations = [dcmi(slot, 0, generation=generation)] if ascend else []
    return [dict(op='attach', slot=slot), *observations, event('ready', slot, generation)]


def scenarios():
    start = event('start')
    two = connect(0) + connect(1)
    first = [start, done(0, 1), done(1, 1)]
    cases = {
        'slot-reuse': dict(size=1, events=[
            *connect(0), start, event('loss', 0), event('detach', 0),
            *connect(0, 2), done(0, 1), done(0, 2, 2)]),
        'loss-rejoin': dict(size=2, events=[
            *two, *first, start, done(0, 2), event('loss', 1), done(0, 2),
            event('detach', 1), *connect(1, 2), done(1, 2), done(0, 3),
            start, done(1, 4, 2), done(1, 4, 2), done(0, 4)]),
        'elastic-drain': dict(size=3, events=[
            *connect(0), start, *connect(1), done(0, 1),
            start, *connect(2), event('drain', 0), done(1, 2), done(0, 2),
            event('detach', 0), start, done(2, 3), done(1, 3)]),
        'timeout-retry': dict(size=2, events=[
            *two, start, done(0, 1), event('tick'), event('tick'), event('tick'),
            event('loss', 0), event('reset', 1), done(1, 1), event('ready', 1, 2),
            done(0, 2), done(1, 3, 2)]),
        'ascend-health': dict(profile='ascend', size=2, events=[
            *connect(0, ascend=True), *connect(1, ascend=True),
            start, dcmi(0, 1, 2), dcmi(0, 2, 3), done(0, 1), done(1, 1),
            start, dcmi(1, None, 2, rc=-1), dcmi(1, 0xffffffff, 3),
            event('detach', 1), *connect(1, 2, ascend=True), dcmi(1, 3, 4),
            dcmi(1, 3, 0, 2), done(1, 2), done(1, 3, 2)]),
    }
    # A matched pair: identical fault, different scope of reset. All samples
    # are synthetic. A reset is an explicit management event, never a DCMI call.
    for profile in ('ascend', 'ascend-shared'):
        shared = profile == 'ascend-shared'
        cases[profile + '-reset'] = dict(profile=profile, size=2, events=[
            *connect(0, ascend=True), *connect(1, ascend=True), *first,
            start, done(0, 2), event('reset', 1), done(1, 2),
            *([dcmi(0, 0, generation=2), event('ready', 0, 2)] if shared else []),
            dcmi(1, 0, generation=2), event('ready', 1, 2),
            done(0, 3, 2 if shared else 1), start, done(0, 4, 2 if shared else 1),
            done(1, 4, 2)])
    return cases


def audit(pool):
    """A partial step must never publish weights, optimizer state or cursor."""
    a = pool.active
    online = {i for i, d in enumerate(pool.devices) if d.state == 'ONLINE'}
    require(not pool.waiting or (not online and a is None), 'stranded request')
    require(pool.attempts == pool.saved.step + pool.rollbacks + int(a is not None),
            'unaccounted attempt')
    for i, d in enumerate(pool.devices):
        if d.state == 'DRAINING':
            require(a and i in a.members, 'drain with no remaining work')
    if a:
        require(a.deadline > pool.clock and a.results.keys() < a.members.keys(),
                'expired or already complete group')
        for i, generation in a.members.items():
            d = pool.device(i)
            require(d.state in ('ONLINE', 'DRAINING') and d.generation == generation,
                    'active rank references a retired device')


def slot_only_match(pool, e):
    """Control policy on the same pre-event state, ignoring both version tokens."""
    a = pool.active
    return bool(e.get('op') == 'complete' and a and e.get('slot') in a.members
                and e['slot'] not in a.results)


def simulate(config):
    """Run an explicit JSON event stream. Preserve rejected late notifications."""
    if not isinstance(config, dict) or not isinstance(config.get('events'), list):
        raise ValueError('expected a configuration containing an events array')
    pool = Pool(**{k: v for k, v in config.items() if k != 'events'})
    steps = 0
    trace = []
    for n, e in enumerate(config['events'], 1):
        before = pool.snapshot()
        try:
            require(isinstance(e, dict), 'expected an event object')
            matched = slot_only_match(pool, e)
            outcome = pool.apply(**e)
            audit(pool)
            after = pool.snapshot()
            if outcome.startswith('stale-') or outcome == 'duplicate':
                require(before == after, 'late event changed live state')
            if outcome == 'commit':
                steps += 1
                require(pool.saved == reference(steps), 'diverged from serial execution')
            else:
                require(before['checkpoint'] == after['checkpoint'], 'partial commit')
            trace.append(dict(event=e, result=outcome, slot_only=matched, **after))
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f'event {n} {e}: {exc}') from exc
    require(trace, 'empty event stream')
    return trace


def sweep(observe=None):
    """Exhaust one-loss cuts at step 2. Observe only immutable pre-event facts."""
    rows = []
    for n in range(1, 5):
        cases = rollbacks = stale = slot_only = accepted = 0
        for order in permutations(range(n)):
            for cut in range(n + 1):
                for victim in range(n):
                    pool = Pool(n)
                    for slot in range(n):
                        for e in connect(slot):
                            pool.apply(**e)
                    pool.apply(op='start')
                    for slot in range(n):
                        pool.apply(**done(slot, 1))
                    pool.apply(op='start')
                    for slot in order[:cut]:
                        pool.apply(**done(slot, 2))
                    label = f'{order=} {cut=} {victim=}'
                    pool.apply(**event('loss', victim))
                    audit(pool)
                    require(pool.saved == reference(1 + int(cut == n)), label)
                    require(pool.rollbacks == int(cut < n), label)
                    pool.apply(**event('detach', victim))
                    for e in connect(victim, 2):
                        pool.apply(**e)
                    unchanged = pool.snapshot()
                    retry = [i for i in range(n) if i != victim or n == 1] if cut < n else []
                    require(unchanged['members'] == retry, label)
                    for slot in order:
                        late = done(slot, 2)
                        match = slot_only_match(pool, late)
                        slot_only += int(match)
                        if observe is not None:
                            observe(n, match, pool.device(slot).generation == late['generation'],
                                    pool.active is not None and pool.active.number == late['attempt'])
                        result = pool.apply(**late)
                        accepted += int(result in ('partial', 'commit'))
                        expected = 'stale-generation' if slot == victim else 'stale-attempt'
                        require(result == expected,
                                f'{label}, old completion from slot {slot}: '
                                f'expected {expected}, got {result}')
                        require(unchanged == pool.snapshot(), f'{label}: late result changed state')
                        stale += 1
                    for slot in retry:
                        pool.apply(**done(slot, 3, 2 if slot == victim else 1))
                    audit(pool)
                    require(pool.saved == reference(2) and not pool.active and not pool.waiting, label)
                    cases += 1
                    rollbacks += pool.rollbacks
        rows.append(dict(width=n, cases=cases, rollbacks=rollbacks, stale=stale,
                         slot_only=slot_only, accepted=accepted))
    return rows


def run_suite():
    traces = {name: simulate(config) for name, config in scenarios().items()}
    expected = {'slot-reuse': 1, 'loss-rejoin': 3, 'elastic-drain': 3, 'timeout-retry': 1,
                'ascend-health': 2, 'ascend-reset': 3, 'ascend-shared-reset': 3}
    for name, trace in traces.items():
        end = trace[-1]
        require(not end['members'] and not end['waiting'], f'{name} did not finish')
        require(end['checkpoint'] == asdict(reference(expected[name])), f'{name} unexpected progress')
    return dict(schema=1, traces=traces, sweep=sweep())
