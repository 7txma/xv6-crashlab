"""One physical backing file per pair. No host-side writes between the boots."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import zlib

from .. import kpatch, trace
from .capture import build, version
from .checks import ROOT, compare, digest, json_text, require, write
from .gate import END as CUT, check_serial
from .gate_capture import instrument
from .powercut import (POWERCUT, cache_bytes, check_powercut, check_restart,
                       cut_plans, metadata, read_trials)
from .serial import END, READ, encode


def instrument_cut(tree, entries):
    instrument(tree, entries)
    (tree / 'kernel/cl_cache.c').write_bytes(cache_bytes())
    driver = tree / 'kernel/virtio_disk.c'
    kpatch.replace(driver, 'cl_dump(struct buf *b)', 'cl_dump(struct buf *b, char *kind)')
    kpatch.replace(driver, 'printk("CL_W %d %s.\\n", b->blockno, hex);',
                   'printk("CL_%s %d %s.\\n", kind, b->blockno, hex);')
    kpatch.replace(driver, '      cl_dump(b);', '      cl_dump(b, "W");')
    kpatch.replace(driver, 'static struct disk {',
                   '#include "cl_cache.c"\n\nstatic struct disk {')
    kpatch.replace(driver, '  uint64 sector = b->blockno * (BSIZE / 512);',
                   '  if(cl_defer(b, write)) return;\n'
                   '  uint64 sector = b->blockno * (BSIZE / 512);')
    kpatch.replace(driver, '  static struct buf fb;',
                   '  cl_writeback();\n  static struct buf fb;')
    log = tree / 'kernel/log.c'
    kpatch.replace(log, '    if(bug != 7) write_head();',
                   '    extern void cl_buffer_next(int);\n'
                   '    if(crashlab_armed && cl_boundary+1 == cl_spec->boundary)\n'
                   '      cl_buffer_next(log.start);\n'
                   '    if(bug != 7) write_head();')


def stock_kernel(tree):
    """Build upstream sources without syscall changes, hooks or instrumentation."""
    shutil.copytree(ROOT / 'xv6', tree)
    for pattern in ('*.S', '*.pl', '*.ld', 'Makefile'):
        for path in tree.rglob(pattern):
            path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n'))
    log = tree.parent / 'stock.log'
    with log.open('wb') as f:
        for targets in (['clean'], ['-j4', 'kernel/kernel']):
            p = subprocess.run(['make', *targets], cwd=tree, stdout=f, stderr=subprocess.STDOUT)
            if p.returncode:
                raise RuntimeError(log.read_text(errors='replace')[-3000:])
    return tree / 'kernel/kernel'


def boot_pair(experiment, work, kernels, plan):
    """The first VM loses its volatile buffer on exit. Reuse the same inode."""
    image = work / f'pair-{plan.number}.img'
    log = work / f'pair-{plan.number}.log'
    label = f'pair {plan.number} {plan.source} W{plan.clear} {plan.rule}'
    image.write_bytes(experiment.layout.base)
    file_id = image.stat().st_ino
    require(len(plan.command()) <= 98, 'workload too long')
    first = trace.qemu(kernels['cut'], image, plan.command(), timeout=40, until=CUT)
    interrupted = image.read_bytes()
    # The decision is observed, not sent to the second VM. The same input
    # program runs for every protocol at a given boundary.
    read = plan.trial in read_trials(experiment)
    try:
        second = trace.qemu(kernels['stock'], image, READ if read else None, timeout=25,
                            log=log, until=END, panic_line=True)
    except RuntimeError as error:
        if not str(error).startswith('guest panic:'):
            raise
        second = log.read_bytes()
    require(image.stat().st_ino == file_id, label + ': backing file changed')
    recovered = image.read_bytes()
    # Evaluate both observations only after the stock kernel has run.
    path, _ = check_serial(plan, first, label, buffered=True)
    disk = next(d for d in experiment.disks + experiment.stopped
                if d.trial == plan.trial and d.path == path)
    compare(bytes(experiment.layout.materialize(disk.overlay)), interrupted, label + '.interrupted')
    compare(bytes(experiment.layout.materialize(experiment.layout.recover(disk.overlay))),
            recovered, label + '.recovered')
    outcome, _ = check_restart(experiment, disk, second, label)
    image.unlink()
    return dict(**plan.identity(), path=path, interrupted_sha256=digest(interrupted),
                recovered_sha256=digest(recovered), outcome=outcome,
                cut_serial=encode(zlib.compress(first, level=9)), restart_serial=encode(second))


def collect_powercut(experiment, prior, out, jobs=3, progress=print):
    require(1 <= jobs <= 8, 'jobs must be in 1..8')
    out.mkdir(parents=True, exist_ok=False)
    entries = cut_plans(experiment)
    data = dict(**metadata(experiment, entries), qemu=version())
    with TemporaryDirectory(prefix='xv6-restart-') as tmp:
        work = Path(tmp)
        instrument_cut(work / 'cut', entries)
        kernels = dict(cut=build(work / 'cut')[0], stock=stock_kernel(work / 'stock'))
        data['kernels'] = {name: digest(path.read_bytes()) for name, path in kernels.items()}
        progress(f'QEMU paired boots / {len(entries)}')

        def invoke(plan):
            try:
                return boot_pair(experiment, work, kernels, plan)
            except (ValueError, RuntimeError, TimeoutError) as exc:
                raise RuntimeError(f'QEMU pair {plan.number}: {exc}') from exc

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            data['runs'] = list(pool.map(invoke, entries))
    summary = check_powercut(experiment, data, prior)
    write(out / POWERCUT, json_text(data, pretty=True))
    return summary
