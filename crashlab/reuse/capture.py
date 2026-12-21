"""Opt-in QEMU collection. Source, images and build products live in a private tree."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .. import kpatch, trace
from .checks import digest, json_text, require, write
from .serial import CAPTURE, END, FORMAT, MARKER, READ, check_capture, encode, groups, interpret


def prepare(tree):
    kpatch.prepare(tree)
    for suffix in ('*.S', '*.pl', '*.ld'):
        for path in tree.rglob(suffix):
            path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n'))


def build(tree):
    log = tree.parent / (tree.name + '.log')
    try:
        return kpatch.build(tree, log)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(log.read_text(errors='replace')[-3000:]) from exc


def kernel(work, mode):
    tree = work / mode
    prepare(tree)
    if mode == 'recovery':
        kpatch.replace(tree / 'kernel/log.c', '  recover_from_log();\n',
                       '  recover_from_log();\n'
                       '  printk("CL_RECOVERY_DONE\\n");\n'
                       '  for (;;) asm volatile("wfi");\n')
    return build(tree)[0]


def version():
    return subprocess.check_output(['qemu-system-riscv64', '--version'], text=True).splitlines()[0]


def observe(work, layout, compiled, mode, disk):
    label = f'{mode} {disk.source} W{disk.clear} {disk.path}'
    stem = f'{mode}-{disk.trial}-{disk.path}'
    image = work / (stem + '.img')
    log = work / (stem + '.log')
    image.write_bytes(layout.materialize(disk.overlay))
    require(digest(image.read_bytes()) == disk.input_sha256, f'{label}: wrong input disk')
    command = READ if mode == 'reads' else None
    try:
        console = trace.qemu(compiled, image, command, timeout=25, log=log, until=END,
                             prompt=MARKER if mode == 'recovery' else b'$ ', panic_line=True)
    except (RuntimeError, TimeoutError) as exc:
        if mode != 'boot' or not str(exc).startswith('guest panic:'):
            raise RuntimeError(f'{label}: {exc}') from exc
        console = log.read_bytes()
    outcome = interpret(disk, mode, console, label)
    actual = image.read_bytes()
    require(actual == layout.materialize(layout.recover(disk.overlay)),
            f'{label}: measured disk differs from recovery model')
    image.unlink()
    return dict(**disk.identity(), serial=encode(console), outcome=outcome,
                actual_sha256=digest(actual))


def collect(experiment, prior, out, jobs=3, progress=print):
    require(1 <= jobs <= 8, 'jobs must be in 1..8')
    out.mkdir(parents=True, exist_ok=False)
    data = dict(format=FORMAT, qemu=version(), kernels={})
    with TemporaryDirectory(prefix='xv6-reuse-') as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            for mode, cases in groups(experiment).items():
                progress(f'QEMU {mode} / {len(cases)}')
                if mode != 'reads':
                    compiled = kernel(work, mode)
                    data['kernels'][mode] = digest(compiled.read_bytes())

                def run(disk):
                    return observe(work, experiment.layout, compiled, mode, disk)

                # map preserves input order. reads uses the same kernel as boot.
                data[mode] = list(pool.map(run, cases))
    summary, _ = check_capture(experiment, data, prior)
    write(out / CAPTURE, json_text(data, pretty=True))
    return summary
