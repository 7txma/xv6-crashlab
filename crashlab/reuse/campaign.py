"""Reproducible, separately versioned finite-ID experiments."""
from collections import Counter

from .checks import require
from .comparison import diagnose
from .diagnose import synthesis
from .domain import coverage
from .exhaust import explore
from .faults import fault_sweep
from .protocol import POLICIES, Port, Wire, step
from .scenarios import survey
from .storage import ALL_PATHS

PROTOCOL = 'protocol-v1.json'
WIDTHS = (1, 2, 3, 4)


def serviced(port, rule, tags, reset):
    if reset:
        port = step(port, Wire('reset'), rule, tags).state
    issue = step(port, Wire('submit'), rule, tags)
    drained = issue.state.draining
    if drained:
        issue = step(issue.state, Wire('drained'), rule, tags)
    ack = step(issue.state, Wire('reply', issue.state.active), rule, tags)
    require(ack.accepted and ack.state.active is None, f'{rule}: failed a legal completion')
    return ack.state, int(drained)


def cost(tags, length=12):
    """Count fence requests on identical reset words, merging equal prefixes.

    One successful call, then length-1 choices: stay or reset before each call.
    A required drain always returns here. This counts protocol events, not time.
    """
    require(type(length) is int and 1 <= length <= 32, 'cost length must be in 1..32')
    frontier = Counter({(Port(), Port(), 0, 0): 1})
    for index in range(length):
        out = Counter()
        for (paired, simple, p, s), multiplicity in frontier.items():
            for reset in ((False, True) if index else (False,)):
                x, a = serviced(paired, 'guard', tags, reset)
                y, b = serviced(simple, 'coarse', tags, reset)
                out[x, y, p+a, s+b] += multiplicity
        frontier = out
    joint = Counter()
    for (_, _, p, s), count in frontier.items():
        joint[p, s] += count
    require(sum(joint.values()) == 1 << (length-1), 'incomplete reset words')
    return dict(calls=length, words=sum(joint.values()),
                paired_total=sum(p*n for (p, _), n in joint.items()),
                coarse_total=sum(s*n for (_, s), n in joint.items()),
                paired_fewer=sum(n for (p, s), n in joint.items() if p < s),
                paired_more=sum(n for (p, s), n in joint.items() if p > s),
                histogram=[dict(guard=a, coarse=b, words=count)
                           for (a, b), count in sorted(joint.items())])


def campaign(experiment):
    disks = experiment.disks + experiment.stopped
    storage = {route: dict(Counter(d.kind for d in disks if d.path == route)) for route in ALL_PATHS}
    widths = []
    for tags in WIDTHS:
        bundle = survey(tags, storage)
        bundle['graph'] = [explore(rule, tags) for rule in POLICIES]
        bundle['diagnostic'] = synthesis(bundle['cases'])
        bundle['cost'] = cost(tags)
        widths.append(bundle)
    return dict(format='crashlab.protocol.v1', storage=storage, generations=2,
                original_probes=diagnose(experiment.legacy['cases']), variants=widths,
                mutants=fault_sweep(), coverage=coverage())
