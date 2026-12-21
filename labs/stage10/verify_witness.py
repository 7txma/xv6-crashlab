#!/usr/bin/env python3
"""Independently check one exported d/a case with Python 3.10+.

Format references: MIT xv6-riscv fa2ddcb, kernel/fs.h and kernel/log.c,
and CrashLab workloads/clrun.c. Only the two supplied short direct-block
files are in scope. This checker imports no CrashLab code.
"""
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import sys

HERE = Path(__file__).resolve().parent
B = 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def data(name):
    path = HERE / name
    require(path.is_file() and not path.is_symlink() and path.stat().st_size < 4 << 20,
            f'{name}: invalid input')
    if name.endswith('.gz'):
        with gzip.open(path, 'rb') as f:
            blob = f.read(4 << 20)
        require(len(blob) < 4 << 20, name + ': too large')
        return blob
    return path.read_bytes()


def sha(blob):
    return sha256(blob).hexdigest()


def block(disk, addr):
    require(0 <= addr < len(disk)//B, f'invalid block {addr}')
    return bytes(disk[B*addr:B*(addr+1)])


def put(disk, addr, raw):
    require(0 <= addr < len(disk)//B and len(raw) == B, f'invalid write {addr}')
    disk[B*addr:B*(addr+1)] = raw


def inode(disk, ino, start, kind):
    # Four shorts, length, 12 direct addresses, one indirect address.
    fields = struct.unpack_from('<4h14I', disk, start*B + 64*ino)
    length = fields[4]
    require(fields[0] == kind and 0 < length <= 12*B, f'inode {ino}: expected short direct file')
    numbers = fields[5:5+(length+B-1)//B]
    require(all(numbers), f'inode {ino}: hole')
    return b''.join(block(disk, b) for b in numbers)[:length], numbers


def file_a(disk, start):
    ino = 1
    for component in (b'd', b'a'):
        raw, _ = inode(disk, ino, start, 1)
        matches = [n for n, name in struct.iter_unpack('<H14s', raw)
                   if n and name.split(b'\0', 1)[0] == component]
        require(len(matches) == 1, f'missing or duplicate entry {component!r}')
        ino = matches[0]
    return inode(disk, ino, start, 2)


def restore(disk, logstart, nlog, serial, label):
    head = block(disk, logstart)
    count, = struct.unpack_from('<I', head)
    require(count < nlog, label + ': bad log count')
    destinations = list(struct.unpack_from(f'<{count}I', head, 4))
    assignments = [(dst, block(disk, logstart+1+i)) for i, dst in enumerate(destinations)]
    assignments.append((logstart, bytes(4)+head[4:]))
    require(serial.endswith(b'CL_RECOVERY_DONE\n'), label + ': absent recovery stop')
    lines = re.findall(rb'^CL_W (\d+) ([0-9a-f]*)\.\n', serial, re.M)
    require(serial.count(b'CL_W ') == len(lines) == len(assignments), label + ': recovery count')
    for (addr, expected), (number, payload) in zip(assignments, lines):
        observed = bytes.fromhex(payload.decode()).ljust(B, b'\0')
        require((addr, expected) == (int(number), observed), f'{label}: recovery write to {addr}')
        put(disk, int(number), observed)
    return destinations


def read_back(raw, label):
    before = b'$ cat d/a;echo CL_READ_DONE\n'
    suffix = b'CL_READ_DONE\n$ '
    require(raw.count(before) == 1 and raw.endswith(suffix), label + ': read framing')
    return raw.partition(before)[2][:-len(suffix)]


def check_pair(name, base, expected, clear, w, destinations, payload):
    """Replay only actual CL_W completions. CL_BUF never changes these bytes."""
    first = data(name+'.cut.log')
    second = data(name+'.stock.log')
    require(first.count(b'CL_ARM 0 2\n') == 1, name + ': missing arm')
    run = first.partition(b'CL_ARM 0 2\n')[2]
    location, value = clear
    held = f'CL_BUF {location} {value}.\n'.encode()
    require(run.count(b'CL_BUF ') == 1 and held in run, name + ': wrong buffered clear')
    start, _, tail = run.partition(held)
    require(start.count(b'CL_W ') == w-1, name + ': wrong cut')
    writes = re.findall(rb'^CL_W (\d+) ([0-9a-f]*)\.\n', first, re.M)
    require(first.count(b'CL_W ') == len(writes), name + ': incomplete disk write')
    replayed = bytearray(base)
    for address, raw in writes:
        put(replayed, int(address), bytes.fromhex(raw.decode()).ljust(B, b'\0'))
    require(replayed == expected, name + ': first guest disk differs')
    count = int(name == 'normal')
    require(tail.count(b'CL_F\n') == count, name + ': FLUSH count')
    require(tail.endswith(b'CL_GATE_END %d\n' % int(name != 'held')), name + ': gate end')
    targets = [(int(i), int(dst)) for i, dst in re.findall(
        rb'^recovering tail (\d+) dst (\d+)\n', second.partition(b'$ ')[0], re.M)]
    require(targets == list(enumerate(destinations)), name + ': stock recovery targets differ')
    require(read_back(second, name) == payload, name + ': stock cat differs')


def check():
    desc = json.loads(data('case.json'))
    trace = json.loads(data('trace.json.gz'))
    base = data('base.img.gz')
    require(desc['format'] == 'crashlab.witness.v1' and sha(base) == desc['base'], 'bad base')
    magic, size, _, _, nlog, logstart, istart, _ = struct.unpack_from('<8I', base, B)
    require(magic == 0x10203040 and size*B == len(base), 'bad superblock')
    w = desc['clear']
    writes = [i for i, e in enumerate(trace['ev']) if e != 'F']
    require(type(w) is int and 1 <= w < len(writes), 'bad cut')
    at = writes[w-1]
    require(trace['ev'][at][0] == logstart and trace['ev'][at+1] == 'F' and
            trace['ev'][at+2][0] == logstart+1, 'not a B4 boundary')
    require(int.from_bytes(bytes.fromhex(trace['ev'][at][1])[:4], 'little') == 0, 'not a clear')
    pattern = bytearray()
    for op in trace['script'].split(','):
        if op.startswith('a:d/a:'):
            _, _, length, seed = op.split(':')
            n, s = int(length), int(seed)
            require(0 < n <= 12*B-len(pattern) and 0 <= s < 256, 'bad append')
            for i in range(n):
                pattern.append((s*37 + i*11 + (i >> 8)*5 + 1) & 255)
    require(pattern, 'no reference bytes')
    by_name = {}
    for name in ('normal', 'held', 'early'):
        record = desc['records'][name]
        disk = bytearray(base)
        # Sequential sector-independent reconstruction. No overlay or fsck API.
        for j, pos in enumerate(writes[:w + (name != 'held')], 1):
            if j == w and name != 'normal':
                continue
            addr, raw = trace['ev'][pos]
            put(disk, addr, bytes.fromhex(raw).ljust(B, b'\0'))
        require(sha(disk) == record['input'], f'{name}: input digest')
        interrupted = bytes(disk)
        slot = block(disk, logstart+1)
        destinations = restore(disk, logstart, nlog, data(name+'.recovery.log'), name)
        require(sha(disk) == record['after'], f'{name}: final disk digest')
        file_bytes, homes = file_a(disk, istart)
        payload = read_back(data(name+'.read.log'), name)
        require(file_bytes == payload == data(name+'.bin'), name + ': cat and recovered file differ')
        check_pair(name, base, interrupted, trace['ev'][at], w, destinations, payload)
        require(len(payload) <= len(pattern), name + ': invalid file length')
        changes = [i for i, value in enumerate(payload) if pattern[i] != value]
        print(name, 'bytes', len(payload), 'first', changes[0] if changes else None,
              'different', len(changes))
        if name == 'early':
            require(changes and destinations and destinations[0] in homes, 'no wrong home')
            offset = homes.index(destinations[0])*B
            require(payload[offset:offset+B] == slot, 'wrong block is not from reused slot')
            require(offset <= min(changes) and max(changes) < offset+B, 'outside damaged block')
            print('W', w+1, 'log slot', logstart+1, '-> home', destinations[0],
                  '-> d/a offset', offset)
        else:
            require(not changes, name + ': corrupted control')
        by_name[name] = payload
    require(by_name['normal'] == by_name['held'] and
            len(by_name['normal']) == len(by_name['early']), 'controls or lengths differ')
    print('PASS: three disks, guest writes, stock reboots, file bytes and wrong-block provenance')


if __name__ == '__main__':
    try:
        check()
    except (ValueError, OSError, EOFError, struct.error, TypeError, IndexError, KeyError) as error:
        print('witness:', error, file=sys.stderr)
        raise SystemExit(1)
