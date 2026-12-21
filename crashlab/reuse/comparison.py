"""Run the four admission controls on identical pre-event snapshots."""
from collections import Counter
from itertools import combinations

from ..hotplug import Attempt
from ..hotplug_checks import sweep
from ..io_rules import classify
from .checks import require

MATCHERS = ('slot', 'generation', 'request', 'both')


def decisions(waiting, same_queue, same_request):
    return dict(slot=waiting, generation=waiting and same_queue,
                request=waiting and same_request, both=waiting and same_queue and same_request)


def ablation():
    counts = Counter()

    def observe(width, waiting, generation, attempt):
        counts[width, 'observed'] += 1
        for policy, matched in decisions(waiting, generation, attempt).items():
            counts[width, policy] += int(matched)

    rows = sweep(observe)
    for row in rows:
        n = row['width']
        require(counts[n, 'observed'] == row['stale'], 'missed a stage-nine notification')
        require(counts[n, 'slot'] == row['slot_only'], 'slot control changed')
        require(counts[n, 'both'] == row['accepted'], 'reference changed')
        row['matches'] = {p: counts[n, p] for p in MATCHERS}
    return dict(rows=rows, cases=sum(r['cases'] for r in rows),
                notifications=sum(r['stale'] for r in rows),
                matches={p: sum(r['matches'][p] for r in rows) for p in MATCHERS})


def admission(current, reply):
    if reply is None:
        return dict.fromkeys(MATCHERS, False)
    queue, tag = current
    origin, number = reply
    outcomes = decisions(True, origin == queue, number == tag)
    reference = classify(0, origin, number, queue, Attempt(tag, {0: queue}, 1))
    require(outcomes['both'] == (reference == 'accept'), 'stage-nine predicate differs')
    return outcomes


def controls(rows):
    """Original single-slot examples. Ground truth belongs to the observer only."""
    cases = []
    current = [2, 1]
    for name, reply, effective in [
            ('fresh', [2, 1], True), ('no_reply', None, False),
            ('older_request', [2, 4], False), ('previous_queue', [1, 1], False),
            ('wrapped_tag', [2, 1], False)]:
        admitted = admission(current, reply)
        results = {}
        for p, accepted in admitted.items():
            path = 'held' if not accepted else ('normal' if effective else 'early')
            results[p] = dict(path=path, errors=sum(r[path]['violation'] for r in rows))
        cases.append(dict(case=name, current=current, reply=reply, effective=effective,
                          admitted=admitted, results=results))
    return cases


def diagnose(cases):
    """Search in increasing test count; retain all minimum separating test sets."""
    for size in range(1, len(cases) + 1):
        winners = []
        for probes in combinations(cases, size):
            codes = {p: ''.join(str(int(t['admitted'][p])) for t in probes) for p in MATCHERS}
            if len(set(codes.values())) == len(MATCHERS):
                winners.append(dict(probes=[c['case'] for c in probes], codes=codes))
        if winners:
            return winners
    raise ValueError('controls do not separate the four matchers')
