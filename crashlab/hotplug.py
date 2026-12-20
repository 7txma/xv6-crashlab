"""Deterministic accelerator lifecycle, collective work and failure simulation.

An event is atomic. Only the coordinator owns committed state. A submission
belongs to one device incarnation AND one attempt at a logical training step.
No call in this module operates on hardware.
"""
from dataclasses import asdict, dataclass, field

from .io_rules import classify


class TransitionError(ValueError):
    """A management action violated a lifecycle precondition."""


@dataclass
class Device:
    state: str = 'ABSENT'
    generation: int = 0
    health: int | None = None
    sample: int = -1

    def require(self, *allowed):
        if self.state not in allowed:
            raise TransitionError(f'{self.state}: expected one of {allowed}')

    def new_generation(self, state):
        self.generation += 1
        self.state = state
        self.health = None
        self.sample = -1


@dataclass(frozen=True)
class Checkpoint:
    step: int = 0
    cursor: int = 0
    weight: int = 0
    momentum: int = 0


@dataclass
class Attempt:
    number: int
    members: dict
    deadline: int
    results: dict = field(default_factory=dict)


# The same global samples are split differently when membership changes.
# Integer arithmetic makes every ordering comparable to a serial reference.
BATCH = 12


def gradient(sample, weight):
    x = sample % 5 + 1
    target = 3 * x + sample % 7
    return x * (weight * x - target)


def update(saved, total):
    momentum = saved.momentum // 2 + total
    return Checkpoint(saved.step + 1, saved.cursor + BATCH,
                      saved.weight - momentum // (BATCH * 16), momentum)


def reference(steps):
    saved = Checkpoint()
    for _ in range(steps):
        total = sum(gradient(i, saved.weight) for i in range(saved.cursor, saved.cursor + BATCH))
        saved = update(saved, total)
    return saved


class Pool:
    """One synchronous group with a fixed slot inventory and elastic membership.

    For Ascend profiles, addresses maps slot index to (card_id, device_id).
    The optional shared reset domain models a particular system-level policy.
    """

    def __init__(self, size=2, profile='gpu', timeout=3, addresses=None):
        if profile not in ('gpu', 'ascend', 'ascend-shared'):
            raise ValueError('unknown device profile')
        if type(size) is not int or not 1 <= size <= BATCH or type(timeout) is not int or timeout < 1:
            raise ValueError('expected 1..12 slots and a positive timeout')
        self.profile = profile
        self.devices = [Device() for _ in range(size)]
        self.timeout = timeout
        if addresses is None:
            addresses = [(i, 0) for i in range(size)]
        self.addresses = [tuple(pair) for pair in addresses]
        if (len(self.addresses) != size or len(set(self.addresses)) != size
                or any(len(pair) != 2 or any(type(v) is not int or v < 0 for v in pair)
                       for pair in self.addresses)):
            raise ValueError('expected unique nonnegative DCMI address pairs')
        self.clock = self.attempts = self.rollbacks = 0
        self.saved = Checkpoint()
        self.active = None
        self.waiting = False

    def device(self, slot):
        if type(slot) is not int or not 0 <= slot < len(self.devices):
            raise ValueError('unknown slot')
        return self.devices[slot]

    def _schedule(self):
        if self.waiting:
            group = {i: d.generation for i, d in enumerate(self.devices) if d.state == 'ONLINE'}
            if group:
                self.attempts += 1
                self.active = Attempt(self.attempts, group, self.clock + self.timeout)
                self.waiting = False

    def _release(self, rollback):
        for i in self.active.members:
            if self.devices[i].state == 'DRAINING':
                self.devices[i].state = 'OFFLINE'
        self.active = None
        self.waiting = rollback
        if rollback:
            self.rollbacks += 1

    def _invalidate(self, slots, reset=False):
        # Change the entire reset domain before allowing a single retry.
        for i in slots:
            if reset:
                self.devices[i].new_generation('RECOVERING')
            else:
                self.devices[i].state = 'LOST'
        if self.active and slots.intersection(self.active.members):
            self._release(rollback=True)

    def _drain(self, slot):
        d = self.devices[slot]
        d.require('ONLINE')
        d.state = 'DRAINING' if self.active and slot in self.active.members else 'OFFLINE'
        return d.state.lower()

    def _complete(self, slot, generation, attempt):
        a = self.active
        status = classify(slot, generation, attempt, self.device(slot).generation, a)
        if status != 'accept':
            return status
        rank = list(a.members).index(slot)
        first = self.saved.cursor + rank
        end = self.saved.cursor + BATCH
        a.results[slot] = sum(gradient(i, self.saved.weight) for i in range(first, end, len(a.members)))
        if len(a.results) < len(a.members):
            return 'partial'
        self.saved = update(self.saved, sum(a.results.values()))
        self._release(rollback=False)
        return 'commit'

    def _health(self, slot, seq, rc, health=None):
        """Offline DCMI sample. Severity actions are local research policy."""
        d = self.devices[slot]
        if type(seq) is not int or seq < 0 or type(rc) is not int:
            raise ValueError('invalid DCMI sequence or return code')
        if seq <= d.sample:
            return 'stale-sample'
        if d.state in ('ABSENT', 'OFFLINE', 'LOST'):
            return 'inactive'
        d.sample = seq
        if rc != 0 or type(health) is not int or health not in (0, 1, 2, 3, 0xffffffff):
            d.health = None
            return 'unknown-health'
        d.health = health
        if health in (3, 0xffffffff):
            self._invalidate({slot})
            return 'missing' if health == 0xffffffff else 'isolated'
        if health == 2 and d.state == 'ONLINE':
            return self._drain(slot)
        return ('healthy', 'warning', 'major')[health]

    def _dispatch(self, op, slot=None, generation=None, **args):
        if op not in ('start', 'tick', 'dcmi', 'attach', 'ready', 'drain',
                      'detach', 'loss', 'reset', 'complete'):
            raise ValueError(f'unknown event {op}')
        if op == 'dcmi':
            required = {'card_id', 'device_id', 'seq', 'rc'}
            if slot is not None or not required <= args.keys() <= required | {'health'}:
                raise ValueError('invalid DCMI fields')
        elif args.keys() != ({'attempt'} if op == 'complete' else set()):
            raise ValueError(f'invalid fields for {op}')
        if ((op in ('start', 'tick') and slot is not None)
                or (op in ('start', 'tick', 'attach') and generation is not None)):
            raise ValueError(f'invalid token for {op}')
        if op == 'start':
            if self.active or self.waiting:
                raise TransitionError('step already pending')
            self.waiting = True
            return 'requested'
        if op == 'tick':
            self.clock += 1
            if self.active and self.clock >= self.active.deadline:
                self._invalidate(self.active.members.keys() - self.active.results.keys())
                return 'timeout'
            return 'tick'
        if op == 'dcmi':
            if self.profile == 'gpu':
                raise TransitionError('DCMI requires an Ascend profile')
            pair = (args.pop('card_id'), args.pop('device_id'))
            if any(type(v) is not int for v in pair) or pair not in self.addresses:
                raise ValueError('unmapped DCMI address')
            slot = self.addresses.index(pair)
        d = self.device(slot)
        if op == 'attach':
            d.require('ABSENT')
            d.new_generation('DETECTED')
            return 'detected'
        if type(generation) is not int or generation < 1:
            raise ValueError('device generation required')
        if op == 'complete':
            if type(args['attempt']) is not int or args['attempt'] < 1:
                raise ValueError('completion token needs a positive attempt number')
            return self._complete(slot, generation, args['attempt'])
        if generation != d.generation:
            return 'stale-generation'
        if op == 'dcmi':
            return self._health(slot, **args)
        if op == 'ready':
            d.require('DETECTED', 'RECOVERING')
            if self.profile != 'gpu' and d.health != 0:
                raise TransitionError('fresh healthy DCMI sample required')
            d.state = 'ONLINE'
            return 'online'
        if op == 'drain':
            return self._drain(slot)
        if op == 'detach':
            d.require('OFFLINE', 'LOST')
            d.state = 'ABSENT'
            return 'detached'
        if op == 'loss':
            d.require('DETECTED', 'ONLINE', 'DRAINING', 'RECOVERING')
            self._invalidate({slot})
            return 'lost'
        if op == 'reset':
            d.require('ONLINE', 'DRAINING', 'LOST', 'DETECTED', 'RECOVERING')
            affected = {slot}
            if self.profile == 'ascend-shared':
                affected = {i for i, dev in enumerate(self.devices)
                            if dev.state not in ('ABSENT', 'OFFLINE')}
            self._invalidate(affected, reset=True)
            return 'reset'

    def apply(self, **event):
        result = self._dispatch(**event)
        self._schedule()
        return result

    def snapshot(self):
        a = self.active
        return dict(clock=self.clock, attempts=self.attempts, rollbacks=self.rollbacks,
                    devices=[asdict(d) for d in self.devices], checkpoint=asdict(self.saved),
                    waiting=self.waiting, members=list(a.members) if a else [],
                    completed=sorted(a.results) if a else [], deadline=a.deadline if a else None)
