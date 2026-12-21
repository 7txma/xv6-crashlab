"""Shortest counterexamples after an arbitrary, student-chosen safe prefix.

The scheduler can see potential duplicates. The controller sees only a Wire.
A stale acceptance terminates a path, and has no fictitious successor state.
"""
from collections import deque

from .checks import require
from .exhaust import World, actions, dispatch
from .protocol import POLICIES

STALE = -1
RESTRICTED = ('reset', 'cancel')


def state(world):
    """Keep scheduler-only fields separate from the port."""
    p = world.port
    return dict(generation=p.generation, cursor=p.cursor,
                active=list(p.active) if p.active is not None else None,
                retired=[list(pair) for pair in sorted(p.retired)],
                waiting=p.draining, timeout=p.timeout,
                late=[list(pair) for pair in sorted(world.late)])


def distances(nodes, steady):
    """One reverse BFS answers a shortest-suffix query from every safe state."""
    # STALE is a separate sink in this search, never a Python list index.
    incoming = {i: [] for i in range(len(nodes))}
    incoming[STALE] = []
    for i, node in enumerate(nodes):
        for event, (_, j) in node['arcs'].items():
            if not steady or event not in RESTRICTED:
                incoming[j].append(i)
    cost = {STALE: 0}
    todo = deque([STALE])
    while todo:
        j = todo.popleft()
        for i in incoming[j]:
            if i not in cost:
                cost[i] = cost[j] + 1
                todo.append(i)
    return [cost.get(i) for i in range(len(nodes))]


def steady_distance(node, tags):
    """Closed form for the both-fields matcher. Does not read the edge table.

    Without cancellation or reset, prior generations are irrelevant. A live
    call either overlaps a possible duplicate or must first finish legally.
    From idle, each advance costs a submit and a current completion. After a
    full turn even a previously empty set contains the cursor's starting tag.
    """
    generation = node['generation']
    pending = {t for g, t in node['late'] if g == generation}
    prefix = 0
    if node['active'] is not None:
        current = node['active'][1]
        if current in pending:
            return 1
        pending.add(current)
        prefix = 1
    distance = min(((t - node['cursor']) % tags for t in pending), default=tags)
    return prefix + 2 * distance + 2


def build(rule, tags):
    require(rule in POLICIES and type(tags) is int and 1 <= tags <= 4, 'expected a rule and 1..4 tags')
    ids = {World(): 0}
    todo = deque(ids)
    nodes = []
    while todo:
        world = todo.popleft()
        arcs = {}
        for event in actions(world):
            m = dispatch(world, event, rule, tags)
            if m.wrong:
                target = STALE
            else:
                if m.after not in ids:
                    ids[m.after] = len(ids)
                    todo.append(m.after)
                target = ids[m.after]
            arcs[event] = [m.decision.action, target]
        nodes.append(dict(**state(world), arcs=arcs))
    graph = dict(rule=rule, tags=tags, nodes=nodes,
                 unrestricted=distances(nodes, False), steady=distances(nodes, True))
    if rule == 'both':
        require([steady_distance(node, tags) for node in nodes] == graph['steady'],
                'round-robin formula disagrees with shortest distances')
    return graph


def shortest(graph, start=0, steady=False):
    """Descend a shortest-distance label. Ties follow the observer's event order."""
    costs = graph['steady' if steady else 'unrestricted']
    if start == STALE:
        return []
    if costs[start] is None:
        return None
    result = []
    i = start
    while i != STALE:
        for event, (_, j) in graph['nodes'][i]['arcs'].items():
            if steady and event in RESTRICTED:
                continue
            if (0 if j == STALE else costs[j]) == costs[i] - 1:
                result.append(event)
                i = j
                break
        else:
            raise ValueError('no edge realizes the reported distance')
    return result


def offer(graph, index):
    """Construct a positive control, even when starting from an idle slot."""
    nodes = graph['nodes']
    sequence = []
    if nodes[index]['active'] is None and not nodes[index]['waiting']:
        sequence.append('submit')
        index = nodes[index]['arcs']['submit'][1]
    if nodes[index]['waiting']:
        sequence.append('drained')
        index = nodes[index]['arcs']['drained'][1]
    sequence.append('good')
    verdict, _ = nodes[index]['arcs']['good']
    return dict(events=sequence, completed=verdict == 'complete')


def plan(graph, prefix, steady=False):
    """Return a CLI answer. The steady constraint applies only AFTER the prefix."""
    prefix = list(prefix)
    index = 0
    actions_taken = []
    for k, event in enumerate(prefix, 1):
        require(index != STALE, f'step {k}: prefix already accepted a stale reply')
        arcs = graph['nodes'][index]['arcs']
        require(event in arcs, f'step {k}: {event} not enabled')
        action, index = arcs[event]
        actions_taken.append(action)
    live = index != STALE
    return dict(rule=graph['rule'], tags=graph['tags'], prefix=prefix,
                actions=actions_taken, stale=not live, node=index if live else None,
                after_prefix='steady' if steady else 'unrestricted',
                shortest_suffix=shortest(graph, index, steady),
                service=offer(graph, index) if live else None)


def tables(protocol):
    """Build the browser tables and cross-check the separately counted graph."""
    all_tables = {}
    for variant in protocol['variants']:
        by_rule = {}
        for reference in variant['graph']:
            graph = build(reference['rule'], variant['tags'])
            nodes = graph['nodes']
            require(len(nodes) == reference['states'] and
                    sum(len(n['arcs']) for n in nodes) == reference['edges'] and
                    sum(j == STALE for n in nodes for _, j in n['arcs'].values()) ==
                    reference['bad_edges'] and shortest(graph) == reference['shortest'],
                    f"graph disagrees with {reference['rule']} / {variant['tags']}")
            by_rule[graph['rule']] = graph
        all_tables[str(variant['tags'])] = by_rule
    return all_tables
