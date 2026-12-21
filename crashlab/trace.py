"""Run xv6 under QEMU and turn the probe's console output into a block trace."""
from dataclasses import dataclass, field
import gzip
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import time

BSIZE = 1024
EVENT = re.compile(rb'CL_(ARM \d+ \d+|OP \d+|RET -?\d+|TE|F|DONE|W \d+ [0-9a-f]*\.)\r?\n')


def qemu(kernel, image, command, timeout=60, log=None, until=rb'CL_DONE\r?\n',
         *, prompt=b'$ ', panic_line=False):
    """Boot once; type *command* at the first prompt (None: just reach it).

    Returns raw console bytes.  Stops when *until* matches the console tail,
    or at the prompt when no command is given.  A guest panic or timeout raises.
    A different prompt permits stopping at a kernel checkpoint before boot ends.
    panic_line permits tracing the entire xv6 panic line, up to its newline.
    """
    cmd = ['qemu-system-riscv64', '-machine', 'virt', '-bios', 'none',
           '-kernel', str(kernel), '-m', '128M', '-smp', '1', '-nographic',
           '-monitor', 'none', '-global', 'virtio-mmio.force-legacy=false',
           '-drive', f'file={image},if=none,format=raw,id=x0,cache=directsync',
           '-device', 'virtio-blk-device,drive=x0,bus=virtio-mmio-bus.0']
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    output = bytearray()
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            sent = False
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                for key, _ in sel.select(0.2):
                    chunk = os.read(key.fileobj.fileno(), 1 << 16)
                    if not chunk:
                        raise RuntimeError('QEMU exited early')
                    output.extend(chunk)
                if b'panic:' in output and (not panic_line or b'\n' in output[output.index(b'panic:'):]):
                    raise RuntimeError('guest panic: ' + output[-300:].decode(errors='replace'))
                if not sent and output.endswith(prompt):
                    if command is None:
                        return bytes(output)
                    proc.stdin.write((command + '\n').encode())
                    proc.stdin.flush()
                    sent = True
                if sent and re.search(until, output[-64:]):
                    return bytes(output)
                if proc.poll() is not None:
                    raise RuntimeError('QEMU exited early')
            raise TimeoutError('guest timeout')
    finally:
        if log:
            Path(log).write_bytes(bytes(output))
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdin.close()
        proc.stdout.close()


def parse_events(console):
    """Console bytes -> list of event tuples in emission order."""
    events = []
    for match in EVENT.finditer(console):
        parts = match.group(1).split(b' ')
        kind = parts[0].decode()
        if kind == 'W':
            data = bytes.fromhex(parts[2][:-1].decode())
            events.append(('W', int(parts[1]), data + bytes(BSIZE - len(data))))
        elif kind in ('OP', 'RET'):
            events.append((kind, int(parts[1])))
        elif kind == 'ARM':
            events.append(('ARM', int(parts[1]), int(parts[2])))
        else:
            events.append((kind,))
    return events


@dataclass
class Trace:
    """Durability-relevant events of one armed workload run.

    ev      list of ('W', block, data) and ('F',) in completion order
    quiet   event counts at quiescent points (transaction boundaries),
            starting with 0 and ending with len(ev)
    op_at   for each operation index, the event count when it started
    rets    operation return values
    """
    script: str
    bug: int
    barrier: int
    ev: list = field(default_factory=list)
    quiet: list = field(default_factory=lambda: [0])
    op_at: list = field(default_factory=list)
    rets: list = field(default_factory=list)

    @classmethod
    def from_events(cls, script, events):
        # Process exit may still print an (empty) transaction marker after DONE.
        if ('DONE',) in events:
            events = events[:events.index(('DONE',)) + 1]
        arms = [i for i, e in enumerate(events) if e[0] == 'ARM']
        if len(arms) != 1 or events[-1] != ('DONE',):
            raise ValueError('trace is not one complete armed run')
        # Boot-time recovery always rewrites the log header with n = 0 (the
        # stale block list stays); on a
        # quiescent base that is the only disk write before arming.
        if any(e[0] == 'W' and any(e[2][:4]) for e in events[:arms[0]]):
            raise ValueError('disk activity before arming: base image is not quiescent')
        trace = cls(script, events[arms[0]][1], events[arms[0]][2])
        for event in events[arms[0] + 1:-1]:
            if event[0] in ('W', 'F'):
                trace.ev.append(event)
            elif event[0] == 'TE':
                if trace.quiet[-1] != len(trace.ev):
                    trace.quiet.append(len(trace.ev))
            elif event[0] == 'OP':
                if event[1] != len(trace.op_at):
                    raise ValueError('operation markers out of order')
                trace.op_at.append(len(trace.ev))
            elif event[0] == 'RET':
                trace.rets.append(event[1])
        if trace.quiet[-1] != len(trace.ev):
            # Writes after the last commit marker: keep them as a final group.
            trace.quiet.append(len(trace.ev))
        return trace

    @property
    def writes(self):
        return sum(1 for e in self.ev if e[0] == 'W')

    def txn_of(self, count):
        """Index j of the transaction containing the count-th event (1-based)."""
        for j in range(1, len(self.quiet)):
            if count <= self.quiet[j]:
                return j
        raise IndexError(count)

    def op_of(self, count):
        """Index of the operation that issued the count-th event (1-based)."""
        op = -1
        for i, start in enumerate(self.op_at):
            if start < count:
                op = i
        return op

    def dump(self, path):
        doc = dict(script=self.script, bug=self.bug, barrier=self.barrier,
                   quiet=self.quiet, op_at=self.op_at, rets=self.rets,
                   ev=[[e[1], e[2].rstrip(b'\0').hex()] if e[0] == 'W' else 'F' for e in self.ev])
        with gzip.GzipFile(path, 'wb', mtime=0) as f:
            f.write(json.dumps(doc, separators=(',', ':')).encode())

    @classmethod
    def load(cls, path):
        with gzip.open(path, 'rb') as f:
            doc = json.loads(f.read())
        ev = []
        for item in doc['ev']:
            if item == 'F':
                ev.append(('F',))
            else:
                data = bytes.fromhex(item[1])
                ev.append(('W', item[0], data + bytes(BSIZE - len(data))))
        return cls(doc['script'], doc['bug'], doc['barrier'], ev, doc['quiet'], doc['op_at'], doc['rets'])


def record(kernel, base, script, bug=0, barrier=0, workdir=None, timeout=60, keep_log=None):
    """Run *script* once on a private copy of *base* and return its Trace."""
    command = f'clrun {bug | (barrier << 8)} {script}'.rstrip()
    if len(command) > 98:
        raise ValueError('script exceeds the xv6 shell line limit')
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    image = workdir / f'run-{os.getpid()}-{time.time_ns()}.img'
    shutil.copyfile(base, image)
    try:
        console = qemu(kernel, image, command, timeout, keep_log)
    finally:
        image.unlink(missing_ok=True)
    return Trace.from_events(script, parse_events(console))


def warm_base(kernel, fresh, out, timeout=60):
    """First boot creates /console; produce a quiescent base image."""
    shutil.copyfile(fresh, out)
    qemu(kernel, out, 'clrun 0', timeout)
    return out
