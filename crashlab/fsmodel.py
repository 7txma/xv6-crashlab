"""Host-side model of the xv6 on-disk format: layout, log recovery, fsck.

Block states are represented as an *overlay*: a dict {block number: 1024
bytes} on top of an immutable base image.  This keeps a crash state a few
hundred bytes of Python references instead of a 2 MB copy.
"""
import hashlib
import struct

BSIZE = 1024
SECTOR = 512


class RecoveryFault(Exception):
    """The kernel's recovery code would misbehave on this image."""


class Layout:
    def __init__(self, base):
        (magic, self.size, self.nblocks, self.ninodes, self.nlog,
         self.logstart, self.istart, self.bstart) = struct.unpack_from('<8I', base, BSIZE)
        if magic != 0x10203040 or len(base) != self.size * BSIZE:
            raise ValueError('not an xv6 image')
        self.first = self.size - self.nblocks
        self.logblocks = self.nlog - 1
        self.base = base

    def get(self, overlay, block):
        data = overlay.get(block)
        return self.base[block * BSIZE:(block + 1) * BSIZE] if data is None else data

    def role(self, block):
        if block == self.logstart:
            return 'log-header'
        if self.logstart < block < self.logstart + self.nlog:
            return 'log-data'
        if self.istart <= block < self.bstart:
            return 'inode'
        if self.bstart <= block < self.first:
            return 'bitmap'
        if self.first <= block < self.size:
            return 'data'
        return 'super' if block == 1 else 'boot'

    def is_log(self, block):
        return self.logstart <= block < self.logstart + self.nlog

    def header(self, data):
        """(n, [block numbers]) of a log header block."""
        n = struct.unpack_from('<i', data)[0]
        count = min(max(n, 0), self.logblocks)
        return n, list(struct.unpack_from(f'<{count}i', data, 4))

    def normalize(self, overlay, include_log=True):
        """Hashable identity of an overlay, ignoring blocks equal to base."""
        base = self.base
        return frozenset(
            (b, d) for b, d in overlay.items()
            if (include_log or not self.logstart <= b < self.logstart + self.nlog)
            and d != base[b * BSIZE:(b + 1) * BSIZE])

    def materialize(self, overlay):
        image = bytearray(self.base)
        for block, data in overlay.items():
            image[block * BSIZE:(block + 1) * BSIZE] = data
        return image

    # -- recovery ---------------------------------------------------------

    def recovery_writes(self, overlay):
        """The block writes recover_from_log() issues, in order.

        Mirrors kernel/log.c: install every listed block from its log slot,
        then rewrite the header with n = 0.  write_head() only overwrites n
        and the first n list entries, so the stale block list survives.
        """
        head = self.get(overlay, self.logstart)
        n, blocks = self.header(head)
        if n > self.logblocks:
            raise RecoveryFault(f'log header count {n} exceeds LOGBLOCKS')
        writes = []
        for slot, block in enumerate(blocks):
            if not 0 <= block < self.size:
                raise RecoveryFault(f'log header names block {block} outside the disk')
            writes.append((block, self.get(overlay, self.logstart + 1 + slot)))
        writes.append((self.logstart, bytes(4) + head[4:]))
        return writes

    def recover(self, overlay):
        recovered = dict(overlay)
        for block, data in self.recovery_writes(overlay):
            recovered[block] = data
        return recovered


def fsck(layout, data, *, on_file=None, on_blocks=None):
    """Check structural invariants and return the abstract namespace.

    Raises ValueError(message) on the first violated invariant.  On success
    returns {path: description}, where regular files carry size, link count,
    a content digest and the canonical path of their inode (so hard links are
    part of the compared state) and directories carry their link count.
    An optional observer can compare each regular file's bytes to a guest read.
    on_blocks(path, type, blocks) exposes immutable data-block maps after fsck.
    """
    def require(ok, message):
        if not ok:
            raise ValueError(message)
    size, first = layout.size, layout.first
    istart, bstart, ninodes = layout.istart, layout.bstart, layout.ninodes
    owners, inodes, refs = {}, {}, {}

    def own(block, ino):
        require(first <= block < size, f'inode {ino}: out-of-range block {block}')
        require(block not in owners, f'duplicate block {block}')
        owners[block] = ino

    raw = data[istart * BSIZE:istart * BSIZE + ninodes * 64]
    for ino, fields in enumerate(struct.iter_unpack('<4h14I', raw)):
        typ, major, minor, links, length, *addrs = fields
        if ino == 0 or typ == 0:
            continue
        require(typ in (1, 2, 3), f'inode {ino}: invalid type')
        require(links > 0, f'inode {ino}: orphan (allocated with no links)')
        require(length <= (12 + 256) * BSIZE, f'inode {ino}: oversized')
        blocks = addrs[:12]
        if addrs[12]:
            own(addrs[12], ino)
            blocks = blocks + list(struct.unpack_from('<256I', data, addrs[12] * BSIZE))
        needed = (length + BSIZE - 1) // BSIZE
        require(all(blocks[:needed]), f'inode {ino}: hole')
        for block in blocks:
            if block:
                own(block, ino)
        inodes[ino] = (typ, links, length, blocks, major, minor)
    require(1 in inodes and inodes[1][0] == 1, 'missing root')

    def content(ino):
        _, _, length, blocks, _, _ = inodes[ino]
        return b''.join(data[b * BSIZE:(b + 1) * BSIZE]
                        for b in blocks[:(length + BSIZE - 1) // BSIZE])[:length]

    directories = {}
    for ino, (typ, links, length, blocks, _, _) in inodes.items():
        if typ != 1:
            continue
        require(length % 16 == 0, f'directory {ino}: bad length')
        entries = {}
        for target, name in struct.iter_unpack('<H14s', content(ino)):
            if not target:
                continue
            name = name.split(b'\0')[0]
            require(name and name not in entries, f'directory {ino}: duplicate/empty name')
            require(target in inodes, f'directory {ino}: dangling entry')
            entries[name] = target
            if name not in (b'.', b'..'):
                refs[target] = refs.get(target, 0) + 1
        require(entries.get(b'.') == ino and entries.get(b'..') in inodes,
                f'directory {ino}: invalid dot entries')
        directories[ino] = entries

    parents = {ino: [] for ino in directories}
    for parent, entries in directories.items():
        for name, target in entries.items():
            if name not in (b'.', b'..') and target in directories:
                parents[target].append(parent)
    require(directories[1][b'..'] == 1 and not parents[1], 'directory 1: invalid root parent')
    for ino, entries in directories.items():
        if ino != 1:
            require(len(parents[ino]) == 1 and entries[b'..'] == parents[ino][0],
                    f'directory {ino}: wrong parent')
        children = sum(1 for name, target in entries.items()
                       if name not in (b'.', b'..') and target in directories)
        require(inodes[ino][1] == 1 + children, f'directory {ino}: wrong link count')

    # Walk the namespace; every allocated inode must be reachable.
    paths, seen, todo = {}, {1}, [(1, '')]
    while todo:
        ino, prefix = todo.pop()
        for name, target in sorted(directories[ino].items()):
            if name in (b'.', b'..'):
                continue
            path = prefix + name.decode('latin-1')
            paths.setdefault(target, []).append(path)
            if target in directories and target not in seen:
                seen.add(target)
                todo.append((target, path + '/'))
            seen.add(target)
    require(seen == set(inodes), 'unreachable allocated inode')
    for ino, (typ, links, _, _, _, _) in inodes.items():
        if typ != 1:
            require(refs.get(ino, 0) == links, f'inode {ino}: wrong link count')

    bitmap = int.from_bytes(data[bstart * BSIZE:bstart * BSIZE + (size + 7) // 8], 'little')
    expected = (1 << first) - 1
    for block in owners:
        expected |= 1 << block
    if bitmap & ((1 << size) - 1) != expected:
        diff = (bitmap & ((1 << size) - 1)) ^ expected
        block = (diff & -diff).bit_length() - 1
        kind = 'leaked' if bitmap >> block & 1 else 'in use but marked free'
        require(False, f'bitmap mismatch at block {block} ({kind})')

    state = {}
    for ino, names in paths.items():
        typ, links, length, blocks, major, minor = inodes[ino]
        for path in names:
            if on_blocks is not None:
                on_blocks(path, typ, tuple(blocks[:(length + BSIZE - 1) // BSIZE]))
            if typ == 1:
                state[path] = ('dir', links)
            elif typ == 2:
                blob = content(ino)
                if on_file is not None:
                    on_file(path, blob)
                state[path] = ('file', length, links, min(names),
                               hashlib.blake2b(blob, digest_size=8).hexdigest())
            else:
                state[path] = ('dev', major, minor, links)
    return state


def state_diff(got, want, limit=4):
    """Short human-readable difference between two abstract states."""
    notes = []
    for path in sorted(set(got) | set(want)):
        a, b = got.get(path), want.get(path)
        if a == b:
            continue
        if a is None:
            notes.append(f'missing {path}')
        elif b is None:
            notes.append(f'unexpected {path}')
        elif a[0] == b[0] == 'file' and a[1] != b[1]:
            notes.append(f'{path}: size {a[1]} instead of {b[1]}')
        elif a[0] == b[0] == 'file' and a[4] != b[4]:
            notes.append(f'{path}: wrong content')
        else:
            notes.append(f'{path}: {a[0]}/{a[1:3]} instead of {b[0]}/{b[1:3]}')
    extra = len(notes) - limit
    return '; '.join(notes[:limit]) + (f'; +{extra} more' if extra > 0 else '')
