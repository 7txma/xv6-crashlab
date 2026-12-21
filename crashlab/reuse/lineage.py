"""Follow a wrong byte from a guest read back to the two writers of one log slot."""
from ..fsmodel import BSIZE, fsck
from ..trace import Trace
from .checks import SEED_DIR, digest, require
from .storage import TARGET


def locate(layout, image, home):
    matches = []

    def visit(name, kind, blocks):
        if home in blocks:
            matches.append(dict(name=name, kind={1: 'dir', 2: 'file'}[kind],
                                offset=blocks.index(home) * BSIZE))

    fsck(layout, image, on_blocks=visit)
    require(len(matches) == 1, f'expected one owner for block {home}')
    return matches[0]


def explain(model, disk, guest):
    """Use the uninterrupted continuation only to explain the *intended* owner."""
    layout = model.layout
    note = model.explanations[disk.trial]
    header, slot, dst = note['header'], note['slot'], note['target']
    w = disk.clear
    trace = Trace.load(SEED_DIR / 'traces' / disk.source)
    ops = [(e[1], e[2]) for e in trace.ev if e[0] == 'W']
    before = max(i for i, (b, _) in enumerate(ops[:w-1], 1) if b == header)
    future = next(i for i, (b, _) in enumerate(ops, 1) if i > w and b == header)
    index = slot - layout.logstart - 1
    new_dst = layout.header(ops[future-1][1])[1][index]
    # Recover a clean continuation through the NEXT commit (not the crash cut).
    after = layout.materialize(layout.recover(dict(ops[:future])))
    intended = locate(layout, after, new_dst)
    got = layout.materialize(layout.recover(disk.overlay))
    actual = locate(layout, got, dst)
    require(actual['name'] == TARGET and actual['kind'] == 'file', 'wrong damaged file')
    offset = actual['offset']
    source, wrong = ops[w]
    require(source == slot and guest[offset:offset+BSIZE] == wrong, 'guest bytes do not match slot')
    require(wrong == after[new_dst*BSIZE:(new_dst+1)*BSIZE], 'future install does not match slot')
    control = next(d for d in model.disks if d.trial == disk.trial and d.path == 'held')
    original = layout.get(control.overlay, slot)
    require(original == control.content[offset:offset+BSIZE], 'old slot and correct file differ')
    require(guest[:offset] == control.content[:offset] and
            guest[offset+BSIZE:] == control.content[offset+BSIZE:], 'damage outside reused block')
    equal = [i + offset for i, (a, b) in enumerate(zip(original, wrong)) if a == b]
    return dict(old_commit=before, future_commit=future, old_home=dst, next_home=new_dst,
                victim=actual, intended=intended, slot=slot, header=header, block_size=BSIZE,
                unchanged_offsets=equal, new_slot_sha256=digest(wrong), old_slot_sha256=digest(original))


def lineages(model, files):
    return [(disk.trial, explain(model, disk, raw))
            for disk, raw in zip(model.read_cases, files) if disk.path == 'early']
