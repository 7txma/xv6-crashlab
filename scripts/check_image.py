#!/usr/bin/env python3
"""Read-only structural checks for a recovered, little-endian xv6 image."""
import struct
from pathlib import Path


def check_image(path):
    data = Path(path).read_bytes()
    def require(ok, message):
        if not ok:
            raise ValueError(message)
    require(len(data) >= 2048, 'truncated superblock')
    magic, size, nblocks, ninodes, nlog, logstart, istart, bstart = struct.unpack_from('<8I', data, 1024)
    require(magic == 0x10203040 and len(data) == size * 1024, 'invalid superblock/image size')
    first = size - nblocks
    require(2 <= logstart < logstart+nlog <= istart < bstart < first < size,
            'invalid filesystem regions')
    require(istart * 1024 + ninodes * 64 <= bstart * 1024, 'inode region overflow')
    require(bstart * 1024 + (size+7)//8 <= first * 1024, 'bitmap region overflow')
    require(struct.unpack_from('<I', data, logstart*1024)[0] == 0, 'recovery left committed log')
    owners = {}
    inodes = {}
    refs = {}
    def own(block, ino):
        require(first <= block < size, f'inode {ino}: out-of-range block {block}')
        require(block not in owners, f'duplicate block {block}')
        owners[block] = ino
    for ino in range(1, ninodes):
        typ, major, minor, links, length, *addrs = struct.unpack_from('<4h14I', data, istart*1024+ino*64)
        if typ == 0:
            continue
        require(typ in (1, 2, 3) and links > 0, f'inode {ino}: invalid type/link count')
        require(length <= (12+256)*1024, f'inode {ino}: oversized')
        blocks = addrs[:12]
        if addrs[12]:
            own(addrs[12], ino)
            blocks += list(struct.unpack_from('<256I', data, addrs[12]*1024))
        needed = (length+1023)//1024
        require(needed <= len(blocks) and all(blocks[:needed]), f'inode {ino}: hole')
        for block in blocks:
            if block:
                own(block, ino)
        inodes[ino] = (typ, links, length, blocks)
    require(1 in inodes and inodes[1][0] == 1, 'missing root')
    edges = {}
    directories = {}
    for ino, (typ, links, length, blocks) in inodes.items():
        if typ != 1:
            continue
        require(length % 16 == 0, f'directory {ino}: bad length')
        content = b''.join(data[b*1024:(b+1)*1024] for b in blocks[:(length+1023)//1024])[:length]
        names = set()
        entries = {}
        for offset in range(0, length, 16):
            target, name = struct.unpack_from('<H14s', content, offset)
            if not target:
                continue
            name = name.split(b'\0')[0]
            require(name and name not in names, f'directory {ino}: duplicate/empty name')
            require(target in inodes, f'directory {ino}: dangling entry')
            names.add(name)
            entries[name] = target
            if name not in (b'.', b'..'):
                refs[target] = refs.get(target, 0)+1
                edges.setdefault(ino, []).append(target)
        require(entries.get(b'.') == ino and entries.get(b'..') in inodes,
                f'directory {ino}: invalid dot entries')
        directories[ino] = entries
    seen, todo = set(), [1]
    while todo:
        ino = todo.pop()
        if ino not in seen:
            seen.add(ino)
            todo.extend(edges.get(ino, []))
    require(seen == set(inodes), 'unreachable allocated inode')
    parents = {ino: [] for ino in directories}
    for parent, entries in directories.items():
        for name, target in entries.items():
            if name not in (b'.', b'..') and target in directories:
                parents[target].append(parent)
    require(directories[1][b'..'] == 1 and not parents[1],
            'directory 1: invalid root parent')
    for ino, entries in directories.items():
        if ino != 1:
            require(len(parents[ino]) == 1 and entries[b'..'] == parents[ino][0],
                    f'directory {ino}: wrong parent')
        child_count = sum(1 for name, target in entries.items()
                          if name not in (b'.', b'..') and target in directories)
        require(inodes[ino][1] == 1 + child_count,
                f'directory {ino}: wrong link count')
    for ino, (typ, links, _, _) in inodes.items():
        if typ != 1:
            require(refs.get(ino, 0) == links, f'inode {ino}: wrong link count')
    for block in range(size):
        allocated = bool(data[bstart*1024+block//8] & (1 << (block%8)))
        require(allocated == (block < first or block in owners),
                f'bitmap mismatch at block {block}')
    return {'inodes': len(inodes), 'owned_blocks': len(owners)}
