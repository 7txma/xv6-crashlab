"""Optional SPIN + GCC runner. No generated C or executables leave the temp tree."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .checks import digest, json_text, require, write
from .formal import FORMAL, FORMAT, TESTS, check_spin, flags, source


def execute(cwd, *args):
    result = subprocess.run(args, cwd=cwd, capture_output=True, encoding='utf-8',
                            errors='replace', timeout=90)
    if result.returncode:
        raise RuntimeError(f"{' '.join(args)} failed: {result.stderr[-1500:]} {result.stdout[-500:]}")
    return result.stdout


def collect_spin(out, progress=print):
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix='xv6-spin-') as temp:
        root = Path(temp)
        runs = []
        data = dict(format=FORMAT, model_sha256=digest(source()),
                    version=execute(root, 'spin', '-V').strip(),
                    compiler=execute(root, 'gcc', '--version').splitlines()[0], runs=runs)
        for n, mode in TESTS:
            progress(f'SPIN N={n} {mode}')
            cwd = root / f'{mode}-{n}'
            cwd.mkdir()
            (cwd / 'reuse.pml').write_bytes(source())
            row = flags(n, mode)
            execute(cwd, 'spin', *row['spin'], '-a', 'reuse.pml')
            execute(cwd, 'gcc', *row['gcc'], '-o', 'pan', 'pan.c')
            output = execute(cwd, './pan', *row['pan'])
            trail = ''
            if (cwd / 'reuse.pml.trail').is_file():
                trail = execute(cwd, './pan', '-r')
            require(output, 'SPIN verifier did not produce a transcript')
            runs.append(dict(**row, log=output, trail=trail))
    summary = check_spin(data)
    write(out / FORMAL, json_text(data, pretty=True))
    return summary
