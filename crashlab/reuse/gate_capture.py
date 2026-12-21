"""Run the opt-in in-kernel gate experiment on private QEMU disks."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import zlib

from .. import kpatch, trace
from .capture import build, prepare, version
from .checks import digest, json_text, require, write
from .gate import END, FORMAT, GATE, check_gate, check_serial, header, plans, probe_bytes
from .serial import encode


def instrument(tree, entries):
    prepare(tree)
    (tree / 'kernel/cl_gate.c').write_bytes(probe_bytes())
    write(tree / 'kernel/cl_plan.h', header(entries))
    kpatch.replace(tree / 'kernel/virtio_disk.c', '    crashlab_armed = 1;\n',
                   '    extern void cl_arm_gate(int);\n'
                   '    cl_arm_gate(arg >> 16);\n'
                   '    crashlab_armed = 1;\n')
    log = tree / 'kernel/log.c'
    before = '// Copy modified blocks from cache to log.\n'
    kpatch.replace(log, before, '#include "cl_gate.c"\n\n' + before)
    kpatch.replace(log, '    bwrite(to); // write the log\n',
                   '    bwrite(to); // write the log\n    cl_after_slot();\n')
    kpatch.replace(log, '    CL_FLUSH(2);', '    cl_at_b4();')


def collect_gate(experiment, out, jobs=3, progress=print):
    require(1 <= jobs <= 8, 'jobs must be in 1..8')
    out.mkdir(parents=True, exist_ok=False)
    entries = plans(experiment)
    data = dict(format=FORMAT, qemu=version(), probe_sha256=digest(probe_bytes()),
                plan_sha256=digest(header(entries).encode()), base_sha256=digest(experiment.layout.base))
    with TemporaryDirectory(prefix='xv6-gate-') as tmp:
        work = Path(tmp)
        instrument(work / 'build', entries)
        kernel, _ = build(work / 'build')
        data['kernel_sha256'] = digest(kernel.read_bytes())
        progress(f'QEMU B4 / {len(entries)}')

        def invoke(plan):
            image = work / f'case-{plan.number}.img'
            image.write_bytes(experiment.layout.base)
            require(len(plan.command()) <= 98, 'gate workload too long')
            try:
                raw = trace.qemu(kernel, image, plan.command(), timeout=40, until=END)
                path, _ = check_serial(plan, raw, f'QEMU case {plan.number}')
            except (ValueError, RuntimeError, TimeoutError) as exc:
                raise RuntimeError(f'QEMU case {plan.number}: {exc}') from exc
            actual = digest(image.read_bytes())
            image.unlink()
            return dict(**plan.identity(), path=path, actual_sha256=actual,
                        zlib_serial=encode(zlib.compress(raw, level=9)))

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            data['runs'] = list(pool.map(invoke, entries))
    summary = check_gate(experiment, data)
    write(out / GATE, json_text(data, pretty=True))
    return summary
