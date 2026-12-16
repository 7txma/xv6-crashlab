#!/usr/bin/env python3
"""Deterministic single-CPU completed-block-write crash campaign (Linux/WSL)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import time
from check_image import check_image

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise RuntimeError(f'patch anchor changed: {path}: {before!r}')
    path.write_text(text.replace(before, after))


def prepare(tree):
    # Always patch a private source copy, keeping the official baseline intact.
    shutil.copytree(ROOT / 'xv6', tree)
    subprocess.run(['make', 'clean'], cwd=tree, check=True, stdout=subprocess.DEVNULL)
    replace(tree / 'kernel/syscall.h', '#define SYS_sync   22',
            '#define SYS_sync   22\n#define SYS_crashctl 23')
    replace(tree / 'kernel/syscall.c', 'extern uint64 sys_sync(void);',
            'extern uint64 sys_sync(void);\nextern uint64 sys_crashctl(void);')
    replace(tree / 'kernel/syscall.c', '[SYS_sync]    = sys_sync,',
            '[SYS_sync]    = sys_sync,\n  [SYS_crashctl] = sys_crashctl,')
    with (tree / 'user/usys.pl').open('a') as f:
        f.write('\nentry("crashctl");\n')
    with (tree / 'user/user.h').open('a') as f:
        f.write('\nint crashctl(int, int);\n')
    replace(tree / 'Makefile', '\t$U/_sync\\', '\t$U/_crashcase\\\n\t$U/_sync\\')
    driver = tree / 'kernel/virtio_disk.c'
    replace(driver, 'static struct disk {', '''// Lab-only controls. Supported only with one CPU and a serial workload.
int crashlab_armed, crashlab_bug;
static int crashlab_target, crashlab_count;
uint64
sys_crashctl(void)
{
  argint(0, &crashlab_target);
  argint(1, &crashlab_bug);
  if(crashlab_target < 0 || crashlab_bug < 0 || crashlab_bug > 1)
    return -1;
  crashlab_count = 0;
  crashlab_armed = 1;
  return 0;
}

static struct disk {''')
    replace(driver, '    b->disk = 0; // disk is done with buf', '''    if(crashlab_armed && disk.ops[id].type == VIRTIO_BLK_T_OUT){
      crashlab_count++;
      printk("CL_WRITE %d %d\\n", crashlab_count, b->blockno);
      if(crashlab_count == crashlab_target){
        // Already inside the interrupt handler with vdisk_lock held.
        // Never wake the issuer or allow the next write to be submitted.
        printk("CL_STOP %d\\n", crashlab_count);
        intr_off();
        for(;;) asm volatile("wfi");
      }
    }
    b->disk = 0; // disk is done with buf''')
    # Controlled defect: erase the committed header before home installation.
    # Activate only after the workload arms, so startup/recovery stay normal.
    replace(tree / 'kernel/log.c', '    install_trans(0); // Now install writes to home locations', '''    extern int crashlab_armed, crashlab_bug;
    if(crashlab_armed && crashlab_bug){
      int saved = log.lh.n;
      log.lh.n = 0;
      write_head(); // DELIBERATE BUG: loses recovery information too early.
      log.lh.n = saved;
    }
    install_trans(0); // Now install writes to home locations''')
    (tree / 'user/crashcase.c').write_text((ROOT / 'workloads/crashcase.c').read_text())


def boot(kernel, image, command, log, timeout):
    cmd = ['qemu-system-riscv64', '-machine', 'virt', '-bios', 'none',
           '-kernel', str(kernel), '-m', '128M', '-smp', '1', '-nographic',
           '-monitor', 'none', '-global', 'virtio-mmio.force-legacy=false',
           '-drive', f'file={image},if=none,format=raw,id=x0,cache=directsync',
           '-device', 'virtio-blk-device,drive=x0,bus=virtio-mmio-bus.0']
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    output = bytearray()
    try:
        with log.open('wb') as f, selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            sent = False
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                for key, _ in sel.select(0.2):
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        raise RuntimeError(f'QEMU exited: {log}')
                    f.write(chunk)
                    f.flush()
                    output.extend(chunk)
                    if not sent and b'$ ' in output:
                        proc.stdin.write((command + '\n').encode())
                        proc.stdin.flush()
                        sent = True
                    if re.search(rb'CL_(STOP \d+|DONE|PASS \w+|FAIL[^\r\n]*)\r?\n', output):
                        return output.decode(errors='replace')
                    if b'panic:' in output:
                        raise RuntimeError(f'guest panic: {log}')
                if proc.poll() is not None:
                    raise RuntimeError(f'QEMU exited: {log}')
            raise TimeoutError(f'guest timeout: {log}')
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def campaign(out, timeout, operations=3):
    if operations not in (0, 1, 3, 5, 7, 8, 24):
        raise ValueError('invalid dependency-valid workload mask')
    tree = out / 'build'
    prepare(tree)
    with (out / 'build.log').open('wb') as f:
        subprocess.run(['make', '-j4', 'kernel/kernel', 'fs.img'], cwd=tree,
                       stdout=f, stderr=subprocess.STDOUT, check=True)
    kernel = tree / 'kernel/kernel'
    base = tree / 'fs.img'
    report = {'model': 'atomic 1024-byte completed writes, ordered, single CPU',
              'qemu_cache': 'directsync', 'base_sha256': sha(base),
              'kernel_sha256': sha(kernel), 'operations': operations, 'cases': []}
    for variant, bug in [('normal', 0), ('early-clear', 1)]:
        directory = out / variant
        directory.mkdir()
        control = directory / 'control.img'
        shutil.copyfile(base, control)
        trace = boot(kernel, control, f'crashcase run 0 {bug} {operations}', directory / 'control.log', timeout)
        if 'CL_DONE' not in trace:
            raise RuntimeError('control workload did not complete')
        writes = re.findall(r'CL_WRITE (\d+) (\d+)', trace)
        if (not writes and operations != 0) or [int(n) for n, _ in writes] != list(range(1, len(writes) + 1)):
            raise RuntimeError('invalid control write sequence')
        expected = {0: 'absent', 1: 'empty', 3: 'full', 5: 'absent', 7: 'absent', 8: 'directory', 24: 'absent'}[operations]
        checked = boot(kernel, control, f'crashcase check {expected} {operations}', directory / 'control-recovery.log', timeout)
        if f'CL_PASS {expected}' not in checked:
            raise RuntimeError('uncut control failed')
        check_image(control)
        for cut in range(1, len(writes) + 1):
            crash = directory / f'cut-{cut:03d}.img'
            shutil.copyfile(base, crash)
            trace = boot(kernel, crash, f'crashcase run {cut} {bug} {operations}',
                         crash.with_suffix('.log'), timeout)
            prefix = re.findall(r'CL_WRITE (\d+) (\d+)', trace)
            if f'CL_STOP {cut}' not in trace or prefix != writes[:cut]:
                raise RuntimeError(f'non-deterministic cut {variant}/{cut}')
            # Preserve the actual crash image; recovery always uses another copy.
            digest = sha(crash)
            recovered = directory / f'cut-{cut:03d}-recovered.img'
            shutil.copyfile(crash, recovered)
            try:
                result = boot(kernel, recovered, f'crashcase check any {operations}',
                              directory / f'cut-{cut:03d}-recovery.log', timeout)
                status = 'PASS' if 'CL_PASS ' in result else 'FAIL'
                detail = re.search(r'CL_(?:PASS|FAIL)[^\r\n]*', result).group(0)
                try:
                    check_image(recovered)
                except ValueError as error:
                    status, detail = 'FAIL', str(error)
            except (RuntimeError, TimeoutError) as error:
                status, detail = 'FAIL', str(error)
            row = dict(variant=variant, cut=cut, block=int(writes[cut-1][1]),
                       status=status, detail=detail, crash_sha256=digest,
                       crash_image=str(crash.relative_to(out)))
            report['cases'].append(row)
            (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
            print(f'{variant} cut {cut}/{len(writes)}: {status} {detail}', flush=True)
    normal = [c for c in report['cases'] if c['variant'] == 'normal']
    buggy = [c for c in report['cases'] if c['variant'] == 'early-clear']
    report['status'] = 'PASS' if all(c['status'] == 'PASS' for c in normal) and any(c['status'] == 'FAIL' for c in buggy) else 'FAIL'
    (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    return report['status'] == 'PASS'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--timeout', type=int, default=45, help='seconds per boot')
    args = parser.parse_args()
    if os.name != 'posix':
        parser.error('Run with Linux/WSL Python, not Windows Python')
    for tool in ['make', 'gcc', 'riscv64-linux-gnu-gcc', 'qemu-system-riscv64']:
        if not shutil.which(tool):
            parser.error(f'missing tool: {tool}')
    out = ROOT / 'results' / f'stage2-{time.strftime("%Y%m%d-%H%M%S")}-{time.time_ns() % 1000000:06d}'
    out.mkdir(parents=True)
    print(f'Artifacts: {out}', flush=True)
    try:
        passed = campaign(out, args.timeout)
    except Exception as error:
        (out / 'error.json').write_text(json.dumps({'status': 'ERROR', 'error': str(error)}, indent=2))
        raise
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    main()
