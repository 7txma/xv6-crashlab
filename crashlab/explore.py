"""Offline crash-state exploration over a recorded block trace.

Crash models (what the disk may contain when power is lost):

  prefix  every completed write is durable, in order (the stage 2-4 model)
  torn    as prefix, but the last 1024-byte write is cut at the 512-byte
          sector boundary (either half may have reached the disk)
  vcache  the device has a volatile write cache: any completed write since
          the last FLUSH may be lost.  Bounded: up to `drops` of the last
          `window` unflushed writes are lost.  With `nested`, recovery itself
          is interrupted the same way.

Oracle (derived from the trace, not hand written per workload):

  Let Q0..Qm be the on-disk states at the transaction boundaries of the
  uncrashed run.  A crash inside transaction j must recover to Q(j-1) or Qj
  (atomicity); a crash exactly at a boundary must recover to that boundary
  (durability).  Under vcache, any boundary state not older than the last
  transaction fully covered by a FLUSH is acceptable.

Verdict classes, strongest evidence first:

  recovery-fault  recovery would index outside the log or the disk
  structural      fsck invariant broken after recovery
  atomicity       consistent, but namespace/content matches no legal state
  durability      matches a boundary state that is too old (or too new)
  physical-only   namespace identical to a legal state, bytes differ
                  (e.g. garbage in a free block) -- reported, not a failure
"""
from collections import Counter
from itertools import combinations

from .fsmodel import BSIZE, SECTOR, Layout, RecoveryFault, fsck, state_diff

FAILURES = ('recovery-fault', 'structural', 'atomicity', 'durability')


class Explorer:
    def __init__(self, base, trace, recovery_barrier=0):
        self.layout = Layout(base)
        self.trace = trace
        self.recovery_barrier = recovery_barrier
        self.ev = trace.ev
        # pre[p]: overlay after the first p events.
        self.pre = [{}]
        self.block_writes = {}
        for index, event in enumerate(self.ev, 1):
            overlay = self.pre[-1]
            if event[0] == 'W':
                overlay = dict(overlay)
                overlay[event[1]] = event[2]
                self.block_writes.setdefault(event[1], []).append(index)
            self.pre.append(overlay)
        self.quiet = trace.quiet
        self.quiet_keys = [self.layout.normalize(self.pre[q], False) for q in self.quiet]
        self.key_index = {}
        for j, key in enumerate(self.quiet_keys):
            self.key_index.setdefault(key, set()).add(j)
        self._quiet_states = {}
        self._recovered = {}
        self._fsck = {}
        self.unique = set()

    # -- oracle -------------------------------------------------------------

    def txn_at(self, p):
        """(j, at_boundary) for a crash after p events."""
        for j, q in enumerate(self.quiet):
            if p == q:
                return j, True
            if p < q:
                return j, False
        raise IndexError(p)

    def legal_prefix(self, p):
        j, boundary = self.txn_at(p)
        return {j} if boundary else {j - 1, j}

    def legal_vcache(self, p):
        flushed = 0
        for index in range(p, 0, -1):
            if self.ev[index - 1][0] == 'F':
                flushed = index
                break
        floor = max(j for j, q in enumerate(self.quiet) if q <= flushed)
        return set(range(floor, self.txn_at(p)[0] + 1)), flushed

    def quiet_state(self, j):
        if j not in self._quiet_states:
            image = self.layout.materialize(self.pre[self.quiet[j]])
            try:
                self._quiet_states[j] = fsck(self.layout, image)
            except ValueError as error:
                self._quiet_states[j] = f'inconsistent: {error}'
        return self._quiet_states[j]

    def control_errors(self):
        """Boundary states of the uncrashed run that are already broken."""
        return [(j, s) for j in range(len(self.quiet))
                for s in [self.quiet_state(j)] if isinstance(s, str)]

    def judge(self, overlay, legal, recovered=None):
        """Classify one crash state.  Returns (class, detail)."""
        key = self.layout.normalize(overlay)
        self.unique.add(key)
        if recovered is None:
            cached = self._recovered.get(key)
            if cached is None:
                try:
                    after = self.layout.recover(overlay)
                    cached = (self.layout.normalize(after, False), after)
                except RecoveryFault as error:
                    cached = (None, str(error))
                self._recovered[key] = cached
        else:
            cached = (self.layout.normalize(recovered, False), recovered)
        after_key, after = cached
        if after_key is None:
            return 'recovery-fault', after
        matches = self.key_index.get(after_key)
        if matches:
            if matches & legal:
                return 'ok', ''
            # Byte-identical to an illegal boundary whose namespace equals a
            # legal one (e.g. create+unlink returns to the initial bytes).
            state = self.quiet_state(min(matches))
            for j in sorted(legal, reverse=True):
                if state == self.quiet_state(j):
                    return 'physical-only', f'namespace equals boundary {j}, bytes differ'
            return 'durability', f'recovers to boundary {min(matches)}, legal {sorted(legal)}'
        result = self._fsck.get(after_key)
        if result is None:
            try:
                result = fsck(self.layout, self.layout.materialize(after))
            except ValueError as error:
                result = str(error)
            self._fsck[after_key] = result
        if isinstance(result, str):
            return 'structural', result
        for j in sorted(legal, reverse=True):
            if result == self.quiet_state(j):
                return 'physical-only', f'namespace equals boundary {j}, bytes differ'
        for j in range(len(self.quiet)):
            if result == self.quiet_state(j):
                return 'durability', f'namespace equals boundary {j}, legal {sorted(legal)}'
        want = self.quiet_state(max(legal))
        return 'atomicity', state_diff(result, want) if isinstance(want, dict) else 'control state inconsistent'

    # -- crash models ---------------------------------------------------------

    def prefix(self):
        for p in range(len(self.ev) + 1):
            if p and self.ev[p - 1][0] != 'W':
                continue
            yield dict(p=p), self.pre[p], self.legal_prefix(p)

    def torn(self):
        for p in range(1, len(self.ev) + 1):
            event = self.ev[p - 1]
            if event[0] != 'W':
                continue
            old = self.layout.get(self.pre[p - 1], event[1])
            j = self.txn_at(p)[0]
            for name, data in (('first-sector', event[2][:SECTOR] + old[SECTOR:]),
                               ('second-sector', old[:SECTOR] + event[2][SECTOR:])):
                if data == old or data == event[2]:
                    continue
                overlay = dict(self.pre[p - 1])
                overlay[event[1]] = data
                yield dict(p=p, torn=name), overlay, {j - 1, j}

    def _drop(self, p, dropped):
        overlay = dict(self.pre[p])
        for block in {self.ev[i - 1][1] for i in dropped}:
            survivor = None
            for index in self.block_writes[block]:
                if index > p:
                    break
                if index not in dropped:
                    survivor = index
            if survivor is None:
                overlay.pop(block, None)
            else:
                overlay[block] = self.ev[survivor - 1][2]
        return overlay

    def vcache(self, drops=1, window=8, nested=True):
        for p in range(1, len(self.ev) + 1):
            if self.ev[p - 1][0] != 'W':
                continue
            legal, flushed = self.legal_vcache(p)
            volatile = [i for i in range(flushed + 1, p + 1) if self.ev[i - 1][0] == 'W'][-window:]
            candidates = [((), self.pre[p])] if nested else []
            for size in range(1, drops + 1):
                for dropped in combinations(volatile, size):
                    candidates.append((dropped, self._drop(p, set(dropped))))
            for dropped, overlay in candidates:
                if dropped:
                    yield dict(p=p, lost=list(dropped)), overlay, legal
                if nested and self.recovery_barrier < 1:
                    yield from self._nested(p, dropped, overlay, legal, drops)

    def _nested(self, p, dropped, overlay, legal, drops):
        """Crash during recovery: installs may be lost while the erase survives."""
        try:
            writes = self.layout.recovery_writes(overlay)
        except RecoveryFault:
            return
        installs, erase = writes[:-1], writes[-1]
        for size in range(1, min(drops, len(installs)) + 1):
            for lost in combinations(range(len(installs)), size):
                after = dict(overlay)
                for index, (block, data) in enumerate(installs):
                    if index not in lost:
                        after[block] = data
                after[erase[0]] = erase[1]
                yield (dict(p=p, lost=list(dropped), recovery_lost=[installs[i][0] for i in lost]),
                       overlay, legal, after)

    # -- driver ---------------------------------------------------------------

    def run(self, model, **options):
        """Explore one model.  Returns a JSON-ready summary."""
        classes = Counter()
        first = {}
        states = 0
        for item in getattr(self, model)(**options):
            where, overlay, legal = item[:3]
            verdict, detail = self.judge(overlay, legal, item[3] if len(item) > 3 else None)
            states += 1
            classes[verdict] += 1
            if verdict != 'ok' and verdict not in first:
                p = where['p']
                event = self.ev[p - 1] if p else None
                first[verdict] = dict(
                    where, detail=detail, txn=self.txn_at(p)[0], op=self.trace.op_of(p),
                    last_write=(dict(block=event[1], role=self.layout.role(event[1]))
                                if event and event[0] == 'W' else None))
        return dict(model=model, options=options, states=states,
                    classes=dict(classes), first=first,
                    failed=any(classes[c] for c in FAILURES))


def explore(base, trace, models, recovery_barrier=0):
    """Run several models over one trace."""
    explorer = Explorer(base, trace, recovery_barrier)
    results = [explorer.run(name, **options) for name, options in models]
    return dict(script=trace.script, bug=trace.bug, barrier=trace.barrier,
                events=len(trace.ev), writes=trace.writes, transactions=len(trace.quiet) - 1,
                control_errors=[f'boundary {j}: {s}' for j, s in explorer.control_errors()],
                unique_states=len(explorer.unique), results=results)
