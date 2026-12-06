#!/usr/bin/env python3
"""Build upstream xv6 and run full usertests in a private disposable disk."""
import argparse
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
XV6 = ROOT / 'xv6'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cpus', type=int, choices=range(1, 9), default=1)
    parser.add_argument('--timeout', type=int, default=900)
    args = parser.parse_args()
    results = ROOT / 'results'
    results.mkdir(exist_ok=True)
    label = f'baseline-{time.strftime("%Y%m%d-%H%M%S")}-{time.time_ns() % 1000000:06d}'
    log_path = results / f'{label}.log'
    metadata = {'cpus': args.cpus, 'memory_mib': 128, 'command': 'usertests',
                'upstream_commit': (ROOT / 'UPSTREAM_COMMIT').read_text().strip(),
                'qemu': subprocess.check_output(['qemu-system-riscv64', '--version'], text=True).splitlines()[0],
                'gcc': subprocess.check_output(['riscv64-linux-gnu-gcc', '--version'], text=True).splitlines()[0],
                'status': 'FAIL', 'log': log_path.name}
    started = time.monotonic()
    try:
        with log_path.open('wb') as log:
            subprocess.run(['make', '-j4', 'kernel/kernel', 'fs.img'], cwd=XV6,
                           stdout=log, stderr=subprocess.STDOUT, check=True)
            with tempfile.TemporaryDirectory(prefix='xv6-baseline-') as tmp:
                image = Path(tmp) / 'fs.img'
                shutil.copyfile(XV6 / 'fs.img', image)
                cmd = ['qemu-system-riscv64', '-machine', 'virt', '-bios', 'none',
                       '-kernel', str(XV6 / 'kernel/kernel'), '-m', '128M', '-smp', str(args.cpus),
                       '-nographic', '-monitor', 'none', '-global', 'virtio-mmio.force-legacy=false',
                       '-drive', f'file={image},if=none,format=raw,id=x0',
                       '-device', 'virtio-blk-device,drive=x0,bus=virtio-mmio-bus.0']
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(proc.stdout, selectors.EVENT_READ)
                        output = bytearray()
                        sent = False
                        deadline = time.monotonic() + args.timeout
                        while time.monotonic() < deadline:
                            for key, _ in selector.select(timeout=1):
                                chunk = os.read(key.fileobj.fileno(), 65536)
                                if not chunk:
                                    raise RuntimeError('QEMU exited before successful completion')
                                log.write(chunk)
                                log.flush()
                                print(chunk.decode(errors='replace'), end='', flush=True)
                                output.extend(chunk)
                                if not sent and b'$ ' in output:
                                    proc.stdin.write(b'usertests\n')
                                    proc.stdin.flush()
                                    sent = True
                                if b'panic:' in output or b'SOME TESTS FAILED' in output:
                                    raise RuntimeError('xv6 reported a failure')
                                if sent and b'ALL TESTS PASSED' in output:
                                    metadata['status'] = 'PASS'
                                    return
                            if proc.poll() is not None:
                                raise RuntimeError('QEMU exited unexpectedly')
                        raise TimeoutError('usertests exceeded the time limit')
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
    except Exception as error:
        metadata['error'] = str(error)
        raise
    finally:
        metadata['elapsed_seconds'] = round(time.monotonic() - started, 2)
        (results / f'{label}.json').write_text(json.dumps(metadata, indent=2) + '\n')
        print(f'\n{metadata["status"]}: {log_path}')


if __name__ == '__main__':
    main()
