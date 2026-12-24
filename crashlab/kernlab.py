"""Grade an xv6 kernel whose log must survive a volatile disk write cache.

One boot per workload records the writes and flushes the disk received.  The
rest happens on the host: enumerate which completed writes a power failure may
lose, run log recovery, and compare with the transaction boundaries.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import tempfile
import time

from .blklog import flushes, parse, to_trace, workload_events, write_number, write_through
from .explore import FAILURES, Explorer
from .fsmodel import Layout, fsck
from .trace import Trace

# (number of CPUs, script). '+' separates scripts that run at the same time.
WORKLOADS = (
    (1, 'c:a'),
    (1, 'c:a,w:a:24:1'),
    (1, 'c:a,w:a:3000:1,w:a:3000:2'),
    (1, 'c:a,a:a:5000:1,a:a:5000:2'),
    (1, 'c:a,w:a:2000:3,t:a,w:a:1500:4'),
    (1, 'm:d,c:d/a,w:d/a:5000:1,l:d/a:b,u:d/a'),
    (3, 'c:a,w:a:3000:1+c:b,w:b:3000:2+m:d,c:d/x'),
    (3, 'c:a,w:a:6000:4,u:a+c:b,w:b:6000:5,t:b'),
)
# Power fails right after the commit record is durable; the next boot runs AFTER.
INTERRUPTED = ('c:a,w:a:24:1', 'c:a,a:a:5000:1,a:a:5000:2')
AFTER = 'c:z,w:z:900:7'
MODEL = dict(drops=2, window=8, nested=False)
PER_TRANSACTION = 4
POINTS = dict(driver=20, crash=40, cost=20, recovery=20)
TITLES = dict(driver='刷盘请求', crash='掉电安全', cost='刷盘次数', recovery='恢复途中再掉电')
ROLES = {'log-header': '日志头', 'log-data': '日志槽', 'inode': 'inode 块', 'bitmap': '位图块', 'data': '数据块'}
VERDICTS = {'recovery-fault': '恢复出错', 'structural': '结构损坏', 'atomicity': '事务只剩一半',
            'durability': '已提交的事务丢失'}


class GuestError(Exception):
    """The kernel under test panicked, hung or failed an operation."""


def tail(console, lines=6):
    return '\n'.join(console.decode(errors='replace').replace('\r', '').splitlines()[-lines:])


def boot(kernel, image, command, *, cpus=1, timeout=40, log=None):
    """Boot once, run *command* at the prompt and return the console output."""
    disk = f'driver=raw,node-name=disk,file.driver=file,file.filename={image}'
    args = ['qemu-system-riscv64', '-machine', 'virt', '-bios', 'none', '-kernel', str(kernel),
            '-m', '128M', '-smp', str(cpus), '-nographic', '-monitor', 'none',
            '-global', 'virtio-mmio.force-legacy=false', '-blockdev', disk]
    if log:
        Path(log).write_bytes(b'')
        args += ['-blockdev', f'driver=raw,node-name=log,file.driver=file,file.filename={log}',
                 '-blockdev', 'driver=blklogwrites,node-name=seen,file=disk,log=log,'
                              'log-super-update-interval=1']
    args += ['-device', f'virtio-blk-device,drive={"seen" if log else "disk"},bus=virtio-mmio-bus.0']
    done = rb'WL_DONE (\d+)\r?\n\$ $' if command else rb'\$ $'
    output, sent, deadline = bytearray(), command is None, time.monotonic() + timeout
    process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        with selectors.DefaultSelector() as ready:
            ready.register(process.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                for key, _ in ready.select(0.2):
                    chunk = os.read(key.fileobj.fileno(), 1 << 16)
                    if not chunk:
                        raise GuestError('QEMU 提前退出\n' + tail(output))
                    output += chunk
                if b'panic:' in output:
                    raise GuestError('内核 panic\n' + tail(output))
                if not sent and output.endswith(b'$ '):
                    process.stdin.write(command.encode() + b'\n')
                    process.stdin.flush()
                    sent = True
                    continue
                found = re.search(done, output[-64:]) if sent else None
                if found:
                    if command and found.group(1) != b'0':
                        raise GuestError('文件操作返回错误\n' + tail(output))
                    return bytes(output)
        raise GuestError(f'{timeout} 秒内没有完成\n' + tail(output))
    finally:
        process.kill()         # a graceful exit would add a flush the guest never sent
        process.wait()
        process.stdin.close()
        process.stdout.close()


def namespace(base, trace):
    """Digest of all paths, sizes, links and contents after the workload."""
    layout, overlay = Layout(base), {}
    for event in trace.ev:
        if event[0] == 'W':
            overlay[event[1]] = event[2]
    state = fsck(layout, layout.materialize(overlay))
    return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()


def clean_tree(source, target):
    """Copy xv6 without build products."""
    products = {'fs.img', 'usys.S', '.gdbinit', 'test-xv6.out'}

    def skip(folder, names):
        folder = Path(folder)
        return [n for n in names if n in products or n.endswith(('.o', '.d', '.asm', '.sym'))
                or n.startswith('_') and folder.name == 'user'
                or n in ('kernel', 'mkfs') and (folder / n).is_file()]
    shutil.copytree(source, target, ignore=skip)


def build(kernel, lab, work):
    """Compile a private copy: the submitted kernel/, everything else from the lab.

    Returns the kernel and a clean image that has booted once.
    """
    tree = Path(work) / 'tree'
    clean_tree(lab, tree)
    shutil.rmtree(tree / 'kernel')
    clean_tree(kernel, tree / 'kernel')
    made = subprocess.run(['make', '-j4', 'kernel/kernel', 'fs.img'], cwd=tree, text=True,
                          capture_output=True, encoding='utf-8', errors='replace')
    if made.returncode:
        raise GuestError('编译失败\n' + '\n'.join(made.stderr.strip().splitlines()[:12]))
    boot(tree / 'kernel/kernel', tree / 'fs.img', None)   # the first boot creates /console
    return tree / 'kernel/kernel', tree / 'fs.img'


def record(kernel, base_path, work, script, cpus=1, overlay=None):
    """Events of one run on a private copy of the image, boot writes included."""
    image, log = Path(work) / 'run.img', Path(work) / 'run.log'
    data = base_path.read_bytes()
    image.write_bytes(Layout(data).materialize(overlay) if overlay else data)
    boot(kernel, image, f'wlrun {script}', cpus=cpus, log=log)
    return parse(log.read_bytes())


def interrupted(base, trace):
    """Event count just after the last commit record, and the disk there."""
    layout, overlay, found = Layout(base), {}, None
    for count, event in enumerate(trace.ev, 1):
        if event[0] == 'W':
            overlay = {**overlay, event[1]: event[2]}
            if event[1] == layout.logstart and layout.header(event[2])[0] > 0:
                found = count, overlay
    if not found:
        raise GuestError('没有看到提交记录')
    return found


def splice(base, first, second):
    """First boot up to its last commit record, then the second boot's recovery.

    The disk cannot tell a reboot from a pause, so both form one sequence.  The
    first boot counts as fully durable and the second stops at the first reuse
    of the log, which leaves only the flushes of the recovery path to judge.
    """
    layout = Layout(base)
    events = [item for event in first if event[0] == 'W' for item in (event, ('F',))]
    erased = False
    for event in second:
        events.append(event)
        if erased and event[0] == 'W':
            return events
        erased = erased or (event[0] == 'W' and event[1] == layout.logstart
                            and layout.header(event[2])[0] == 0)
    raise GuestError('重启后没有清除日志头，或没有写下一个事务')


def capture(kernel, lab, work):
    """Everything that needs QEMU.  Returns the base image and the traces."""
    kernel, image = build(kernel, lab, work)
    base, traces = image.read_bytes(), {'run': [], 'recovery': []}
    for cpus, script in WORKLOADS:
        events = workload_events(base, record(kernel, image, work, script, cpus))
        traces['run'].append(to_trace(base, script, events))
    for script in INTERRUPTED:
        first = next(t for t in traces['run'] if t.script == script)
        count, overlay = interrupted(base, first)
        second = record(kernel, image, work, AFTER, overlay=overlay)
        traces['recovery'].append(to_trace(base, f'{script} | {AFTER}', splice(base, first.ev[:count], second)))
    return base, traces


def explore(base, traces):
    """Check every power-failure state.  Returns totals and the shortest failure."""
    states, worst = 0, None
    for trace in traces:
        explorer = Explorer(base, trace)
        broken = explorer.control_errors()
        if broken:
            raise GuestError(f'没有断电，磁盘已经不一致\n{trace.script}\n{broken[0][1]}')
        for model, options in (('prefix', {}), ('vcache', MODEL)):
            result = explorer.run(model, **options)
            states += result['states']
            for verdict in FAILURES:
                first = result['first'].get(verdict)
                if first and (worst is None or first['p'] < worst['p']):
                    worst = dict(first, verdict=verdict, script=trace.script,
                                 cut=write_number(trace, first['p']),
                                 lost=[(write_number(trace, i), explorer.layout.role(trace.ev[i - 1][1]),
                                        trace.ev[i - 1][1]) for i in first.get('lost', [])])
    return states, worst


def describe(worst):
    lost = '、'.join(f'W{n}（{ROLES.get(role, role)}，块 {block}）' for n, role, block in worst['lost'])
    return [f'反例　{worst["script"]}',
            f'第 {worst["txn"]} 个事务写完 W{worst["cut"]} 时断电' + (f'，{lost}没有落盘' if lost else ''),
            f'重启恢复后{VERDICTS[worst["verdict"]]}　{worst["detail"]}']


def judge(base, traces, expected):
    """Score recorded traces.  Pure host code, repeatable from an archive."""
    runs, points, notes = traces['run'], dict.fromkeys(POINTS, 0), {}
    rows = [dict(script=t.script, transactions=len(t.quiet) - 1, writes=t.writes, flushes=flushes(t))
            for t in runs]
    total = {key: sum(row[key] for row in rows) for key in ('transactions', 'writes', 'flushes')}
    wrong = [t.script for t in runs if namespace(base, t) != expected[t.script]]
    if wrong:
        notes['driver'] = [f'正常运行后的文件内容不对　{wrong[0]}']
    elif not total['flushes']:
        notes['driver'] = ['设备没有收到任何刷盘请求']
    elif any(write_through(t) for t in runs):
        notes['driver'] = ['每写一块就刷一次盘，写缓存没有起作用']
    else:
        points['driver'] = POINTS['driver']
        notes['driver'] = [f'{total["writes"]} 次写，{total["flushes"]} 次刷盘']
    states, worst = explore(base, runs)
    notes['crash'] = describe(worst) if worst else [f'{len(runs)} 组负载，{states:,} 个断电状态全部合规']
    again, relapse = explore(base, traces['recovery'])
    notes['recovery'] = describe(relapse) if relapse else [f'{len(traces["recovery"])} 组中断，{again:,} 个断电状态全部合规']
    most = max(rows, key=lambda row: row['flushes'] / row['transactions'])
    rate = most['flushes'] / most['transactions']
    notes['cost'] = [f'最多的一组平均每个事务 {rate:.1f} 次，要求不超过 {PER_TRANSACTION} 次']
    if points['driver']:       # a write-through kernel is safe without any barrier
        points['crash'] = 0 if worst else POINTS['crash']
        points['recovery'] = 0 if relapse else POINTS['recovery']
        points['cost'] = POINTS['cost'] if rate <= PER_TRANSACTION and not worst else 0
        if worst and rate <= PER_TRANSACTION:
            notes['cost'].append('掉电安全通过后才计分')
    else:
        for key in ('crash', 'recovery', 'cost'):
            notes[key].append('第一项通过后才计分')
    return dict(score=sum(points.values()), points=points, notes=notes, rows=rows, total=total,
                states=dict(run=states, recovery=again), counterexample=worst, relapse=relapse)


def grade(kernel, lab, expected):
    """Build, run and score one kernel/ directory."""
    with tempfile.TemporaryDirectory(prefix='kernlab-') as work:
        base, traces = capture(kernel, lab, work)
    return judge(base, traces, expected)


def save(path, traces):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=False)
    for kind, items in traces.items():
        for number, trace in enumerate(items):
            trace.dump(path / f'{kind}-{number}.json.gz')


def load(path):
    return {kind: [Trace.load(p) for p in sorted(Path(path).glob(f'{kind}-*.json.gz'))]
            for kind in ('run', 'recovery')}


def report(result):
    lines = []
    for key, title in TITLES.items():
        lines.append(f'{title}　{result["points"][key]} / {POINTS[key]}')
        lines += ['  ' + note for note in result['notes'][key]]
    return '\n'.join(lines + [f'合计　{result["score"]} / 100'])
