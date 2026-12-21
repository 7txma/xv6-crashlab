"""One FLUSH slot, two queue generations, finitely many tags.

This module is also shipped to students. Its import boundary is intentional:
neither events nor the controller carry a test name, time stamp, identity oracle
or any evidence about the actual disk. Only the external observer has those.
"""
from typing import NamedTuple

from . import policy

MATCHERS = ('slot', 'generation', 'request', 'both')
POLICIES = MATCHERS + ('guard', 'coarse', 'reject')
Token = tuple[int, int]


class Port(NamedTuple):
    generation: int = 0
    cursor: int = 0
    active: Token | None = None
    retired: frozenset[Token] = frozenset()
    draining: bool = False
    timeout: bool = False


class Wire(NamedTuple):
    op: str
    token: Token | None = None


class Decision(NamedTuple):
    state: Port
    action: str
    accepted: bool = False


def matches(rule, active, token):
    if rule == 'guard':
        return policy.admit(active, token)
    if active is None or rule == 'reject':
        return False
    if rule == 'slot':
        return True
    if rule == 'generation':
        return active[0] == token[0]
    if rule == 'request':
        return active[1] == token[1]
    return active == token


def issue(port, rule, tags):
    g, start = port.generation, port.cursor
    if rule == 'guard':
        tag = policy.allocate(g, start, tags, port.retired)
    elif rule == 'coarse':
        # More conservative: collapse both generations into one quarantine.
        used = {t for _, t in port.retired}
        tag = next((t for j in range(tags) if (t := (start+j) % tags) not in used), None)
    else:
        tag = start
    if tag is None:
        return Decision(port._replace(draining=True), 'wait')
    return Decision(Port(g, (tag+1) % tags, (g, tag), port.retired), 'issue')


def release(port, rule):
    retired = port.retired
    if rule == 'guard':
        retired = policy.retire(retired, port.active)
    elif rule == 'coarse':
        retired = retired | {port.active}
    return Port(port.generation, port.cursor, None, retired)


def step(port, event, rule, tags):
    """The only allocation/acceptance path. No callback into the scheduler."""
    op, token = event
    if rule not in POLICIES or type(tags) is not int or not 1 <= tags <= 8:
        raise ValueError('invalid rule or tag count (1..8)')
    if op == 'reply':
        if (type(token) is not tuple or len(token) != 2 or
                any(type(field) is not int for field in token) or
                token[0] not in (0, 1) or not 0 <= token[1] < tags):
            raise ValueError('invalid reply fields')
        if matches(rule, port.active, token):
            return Decision(release(port, rule), 'complete', True)
        return Decision(port, 'ignore')
    if token is not None or op not in ('submit', 'cancel', 'reset', 'drained', 'tick'):
        raise ValueError('invalid control event')
    if op == 'tick':
        if port.active is not None or port.draining:
            return Decision(port._replace(timeout=True), 'timeout')
        return Decision(port, 'idle')
    if port.draining:
        if op == 'drained':
            # A single outstanding fence covers both generations. Its reply
            # cannot be replayed. There is no time-based reclamation.
            next_port = Port(port.generation, port.cursor)
            return issue(next_port, rule, tags)._replace(action='resume')
        return Decision(port, 'frozen')
    if op == 'submit':
        return Decision(port, 'busy') if port.active is not None else issue(port, rule, tags)
    if op in ('cancel', 'reset'):
        if port.active is not None:
            port = release(port, rule)
        elif op == 'cancel':
            return Decision(port, 'idle')
        if op == 'reset':
            port = Port(port.generation ^ 1, 0, None, port.retired)
        return Decision(port, op)
    return Decision(port, 'ignore')
