#!/usr/bin/env python3
"""Exercise PCI hotplug with a Linux guest and QEMU secondary-vga (TCG)."""
import argparse
import json
from pathlib import Path
import platform
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time


# The guest reports ONLINE only when a DRM device is bound. A missing DRM
# node during probe/teardown alone is not evidence of PCI removal.
INIT = """#!/bin/busybox sh
set -e
bb=/bin/busybox
$bb mount -t devtmpfs devtmpfs /dev
exec >/dev/ttyS0 2>&1
$bb mount -t sysfs sysfs /sys
$bb mount -t proc proc /proc
for m in /modules/*.ko; do
    [ ! -f "$m" ] || $bb insmod "$m"
done
prev=boot
while :; do
    state=absent
    for dev in /sys/bus/pci/devices/*; do
        read -r vendor < "$dev/vendor" || continue
        [ "$vendor" = 0x1234 ] || continue
        read -r product < "$dev/device" || continue
        [ "$product" = 0x1111 ] || continue
        state=transition
        for card in "$dev"/drm/card[0-9]*; do
            [ -f "$card/dev" ] || continue
            driver=$($bb readlink "$dev/driver" || true)
            [ -n "$driver" ] || continue
            state="online ${dev##*/} ${card##*/} ${driver##*/}"
        done
    done
    if [ "$state" != transition ] && [ "$state" != "$prev" ]; then
        echo "CL9 $state"
        prev=$state
    fi
    $bb sleep 0.1
done
"""


def make_initrd(root, release, work):
    """Build an unprivileged, diskless guest from a matching kernel/module tree."""
    tree = work / 'guest'
    for d in ('bin', 'sys', 'dev', 'proc', 'modules'):
        (tree / d).mkdir(parents=True)
    busybox = shutil.which('busybox')
    if not busybox:
        raise RuntimeError('busybox-static is required')
    shutil.copy(busybox, tree / 'bin/busybox')
    (tree / 'init').write_text(INIT, encoding='ascii')
    (tree / 'init').chmod(0o755)
    deps = subprocess.check_output(['modprobe', '-d', str(root), '-S', release,
                                    '--show-depends', 'bochs'], text=True)
    for number, line in enumerate(deps.splitlines()):
        if not line.startswith('insmod '):
            continue
        path = Path(line.split()[1])
        name = path.name.split('.ko')[0] + '.ko'
        dest = tree / 'modules' / f'{number:03}-{name}'
        if path.suffix == '.ko':
            shutil.copyfile(path, dest)
        else:
            with dest.open('wb') as out:
                subprocess.run(['zstd', '-dc', str(path)], check=True, stdout=out)
    archive = work / 'initramfs'
    paths = ''.join(str(p.relative_to(tree)) + '\n' for p in sorted(tree.rglob('*')))
    with archive.open('wb') as out:
        subprocess.run(['cpio', '--quiet', '-o', '-H', 'newc'], cwd=tree, check=True,
                       input=paths.encode(), stdout=out)
    return archive


def validate(record):
    """Check the observable lifecycle, without asserting a compute workload ran."""
    cycle = ['device_add', 'device_del', 'DEVICE_DELETED gpu0']
    if (record['device'] != 'secondary-vga'
            or record['qmp'] != ['qmp_capabilities', *cycle, *cycle, 'quit']):
        raise ValueError('missing QMP plug/unplug acknowledgement')
    guest = record['guest']
    if len(guest) != 5 or guest[::2] != ['absent'] * 3:
        raise ValueError('expected a PCI removal after each plug')
    for row in guest[1::2]:
        if not re.fullmatch(r'online [0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7] card[0-9]+ bochs-drm', row):
            raise ValueError(f'missing guest driver binding: {row}')
    address = guest[1].split()[1]
    if address != guest[3].split()[1]:
        raise ValueError('PCI address changed between cycles')
    return address


def observe(proc, serial, timeout):
    """Require guest acknowledgments as well as QMP completion, in either order."""
    messages = queue.Queue()
    events = []

    def reader():
        for line in proc.stdout:
            messages.put(line)
        messages.put(None)

    threading.Thread(target=reader, daemon=True).start()

    def receive(deadline):
        try:
            line = messages.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError('QMP reply timed out') from None
        if line is None:
            raise RuntimeError('QEMU exited before completing the experiment')
        msg = json.loads(line)
        if 'error' in msg or msg.get('event') == 'DEVICE_UNPLUG_GUEST_ERROR':
            raise RuntimeError(str(msg))
        return msg

    def command(name, **args):
        deadline = time.monotonic() + timeout
        request = dict(execute=name, arguments=args, id=name)
        proc.stdin.write(json.dumps(request) + '\n')
        proc.stdin.flush()
        replied = False
        deleted = name != 'device_del'
        while not (replied and deleted):
            msg = receive(deadline)
            if msg.get('id') == name and 'return' in msg:
                replied = True
            if msg.get('event') == 'DEVICE_DELETED' and msg['data'].get('device') == 'gpu0':
                deleted = True
        events.append(name)
        if name == 'device_del':
            events.append('DEVICE_DELETED gpu0')

    def guest(expected):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and proc.poll() is None:
            data = serial.read_text(errors='replace')
            seen = [s[4:] for s in data.split('\n')[:-1] if s.startswith('CL9 ')]
            if len(seen) > len(observations):
                value = seen[len(observations)]
                if value.split()[0] != expected:
                    raise RuntimeError(f'unexpected guest transition: {value}')
                observations.append(value)
                return
            time.sleep(0.05)
        raise TimeoutError(f'guest did not reach {expected}')

    version = receive(time.monotonic() + timeout)['QMP']['version']['qemu']
    command('qmp_capabilities')
    observations = []
    guest('absent')
    for _ in range(2):
        command('device_add', driver='secondary-vga', id='gpu0', bus='slot0', romfile='')
        guest('online')
        command('device_del', id='gpu0')
        guest('absent')
    command('quit')
    record = dict(qemu=version, device='secondary-vga', guest=observations, qmp=events)
    validate(record)
    return record


def run(root, release, timeout):
    kernel = root / 'boot' / ('vmlinuz-' + release)
    if not kernel.is_file():
        raise FileNotFoundError(kernel)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        initrd = make_initrd(root, release, work)
        serial = work / 'serial.log'
        serial.touch()
        cmd = ['qemu-system-x86_64', '-machine', 'q35,accel=tcg', '-m', '512M',
               '-nodefaults', '-no-user-config', '-no-reboot', '-display', 'none',
               '-nic', 'none', '-device',
               'pcie-root-port,id=slot0,chassis=1,slot=1,mem-reserve=64M,pref32-reserve=32M',
               '-qmp', 'stdio', '-serial', f'file:{serial}', '-kernel', str(kernel),
               '-initrd', str(initrd), '-append', 'console=ttyS0 quiet panic=-1']
        if root != Path('/'):
            cmd += ['-bios', str(root / 'usr/share/seabios/bios-256k.bin'),
                    '-L', str(root / 'usr/share/qemu')]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding='utf-8') as proc:
            try:
                return dict(kernel=release, **observe(proc, serial, timeout))
            except Exception as exc:
                raise RuntimeError(f'{exc}\n{serial.read_text(errors="replace")[-1600:]}') from exc
            finally:
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', default=platform.release())
    parser.add_argument('--root', type=Path, default=Path('/'))
    parser.add_argument('--timeout', type=int, default=60)
    args = parser.parse_args()
    print(json.dumps(run(args.root.resolve(), args.release, args.timeout), indent=2))
