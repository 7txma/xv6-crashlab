"""Read what a disk saw, from QEMU's blklogwrites filter.

The filter sits between the virtio device and the image and appends every
write and flush to a log in the dm-log-writes format.  Nothing inside the
guest is instrumented, so an unmodified or a student's kernel can be judged,
with any number of CPUs.
"""
import struct

from .fsmodel import BSIZE, SECTOR, Layout
from .trace import Trace

MAGIC = 0x6a736677736872
FLUSH, FUA, DISCARD = 1, 2, 4


def parse(raw):
    """Log file bytes -> [('W', block, data) | ('F',)] in completion order."""
    magic, version, count, size = struct.unpack_from('<QQQL', raw)
    if magic != MAGIC or version != 1:
        raise ValueError('not a blklogwrites log')
    events, at = [], size
    for _ in range(count):
        sector, sectors, flags, _ = struct.unpack_from('<QQQQ', raw, at)
        at += size
        if flags & DISCARD:
            continue
        if sectors:
            step = BSIZE // SECTOR
            if sector % step or sectors % step:
                raise ValueError(f'write is not block aligned: sector {sector}, {sectors} sectors')
            for offset in range(0, sectors, step):
                start = at + offset * SECTOR
                events.append(('W', (sector + offset) // step, raw[start:start + BSIZE]))
            at += sectors * size
        if flags & (FLUSH | FUA):
            events.append(('F',))
    return events


def workload_events(base, events):
    """Drop what a boot writes on a clean disk: the header erased once more."""
    layout = Layout(base)
    for index, event in enumerate(events):
        if event[0] == 'W' and not (event[1] == layout.logstart and layout.header(event[2])[0] == 0):
            return events[index:]
    return []


def to_trace(base, script, events):
    """Cut the write sequence into transactions at each erased commit record.

    Flushes that directly follow an erase belong to the transaction they end.
    """
    layout = Layout(base)
    trace = Trace(script, 0, 0, ev=list(events))
    committed = closing = False
    for count, event in enumerate(events, 1):
        if event[0] == 'F':
            if closing:
                trace.quiet[-1] = count
            continue
        closing = False
        if event[1] != layout.logstart:
            continue
        if layout.header(event[2])[0] != 0:
            committed = True
        elif committed:
            trace.quiet.append(count)
            committed, closing = False, True
    if trace.quiet[-1] != len(events):
        trace.quiet.append(len(events))
    return trace


def write_number(trace, index):
    """W number of the index-th event; flushes are not counted."""
    return sum(event[0] == 'W' for event in trace.ev[:index])


def flushes(trace):
    return sum(event[0] == 'F' for event in trace.ev)


def write_through(trace):
    """Does a flush follow every single write?"""
    kinds = [event[0] for event in trace.ev]
    return all(kinds[i + 1:i + 2] == ['F'] for i, kind in enumerate(kinds) if kind == 'W')
