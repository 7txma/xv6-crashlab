"""Campaign building blocks: parallel record+explore, minimization, fidelity."""
from collections import Counter
import hashlib
from multiprocessing import Pool
import os
from pathlib import Path
import time

from . import trace as tracing
from .explore import FAILURES, explore
from .fsmodel import Layout
from .sanitizer import sanitize

MODELS = {
    'prefix': ('prefix', {}),
    'torn': ('torn', {}),
    'vcache1': ('vcache', dict(drops=1, window=8, nested=True)),
    'vcache2': ('vcache', dict(drops=2, window=8, nested=True)),
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def analyse(base, trace, models):
    """Explore + sanitize one trace; returns a compact JSON-ready record."""
    started = time.perf_counter()
    result = explore(base, trace, [MODELS[m] for m in models], recovery_barrier=trace.barrier)
    elapsed = time.perf_counter() - started
    record = dict(script=trace.script, bug=trace.bug, barrier=trace.barrier,
                  events=result['events'], writes=result['writes'],
                  transactions=result['transactions'], rets=trace.rets,
                  control_errors=result['control_errors'], explore_seconds=round(elapsed, 4),
                  models={}, sanitizer=sanitize(base, trace))
    for name, item in zip(models, result['results']):
        record['models'][name] = dict(states=item['states'], classes=item['classes'],
                                      failed=item['failed'], first=item['first'])
    return record


_context = {}


def _init(kernel, base_path, workdir):
    _context.update(kernel=kernel, base_path=base_path, workdir=workdir,
                    base=Path(base_path).read_bytes())


def _job(job):
    script, bug, barrier, models, keep = job
    started = time.perf_counter()
    try:
        trace = tracing.record(_context['kernel'], _context['base_path'], script, bug, barrier,
                               _context['workdir'])
    except Exception as error:  # infrastructure failure: surface, never hide
        return dict(script=script, bug=bug, barrier=barrier, error=f'{type(error).__name__}: {error}')
    recorded = time.perf_counter() - started
    record = analyse(_context['base'], trace, models)
    record['record_seconds'] = round(recorded, 4)
    if keep:
        Path(keep).parent.mkdir(parents=True, exist_ok=True)
        trace.dump(keep)
    return record


def run_jobs(kernel, base_path, workdir, jobs, workers, progress=None):
    """jobs: list of (script, bug, barrier, [model names], trace path or None)."""
    out = []
    with Pool(workers, _init, (str(kernel), str(base_path), str(workdir))) as pool:
        for index, record in enumerate(pool.imap(_job, jobs, chunksize=4), 1):
            out.append(record)
            if progress and index % 100 == 0:
                print(f'  {progress}: {index}/{len(jobs)}', flush=True)
    return out


def summarise(records, models):
    """Aggregate per-model totals over a list of records."""
    errors = [r for r in records if 'error' in r]
    good = [r for r in records if 'error' not in r]
    summary = dict(workloads=len(good), infrastructure_errors=len(errors),
                   writes=sum(r['writes'] for r in good),
                   transactions=sum(r['transactions'] for r in good),
                   control_errors=sum(bool(r['control_errors']) for r in good),
                   record_seconds=round(sum(r['record_seconds'] for r in good), 2),
                   explore_seconds=round(sum(r['explore_seconds'] for r in good), 2),
                   models={})
    for name in models:
        classes = Counter()
        for r in good:
            classes.update(r['models'][name]['classes'])
        failing = [r for r in good if r['models'][name]['failed']]
        entry = dict(states=sum(r['models'][name]['states'] for r in good),
                     classes=dict(classes), failing_workloads=len(failing))
        if failing:
            smallest = min(failing, key=lambda r: (r['script'].count(',') + 1, r['events'], r['script']))
            first = smallest['models'][name]['first']
            cls = next(c for c in FAILURES if c in first)
            entry['smallest_failing'] = dict(script=smallest['script'], verdict=cls, **first[cls])
        summary['models'][name] = entry
    return summary


def minimise(kernel, base_path, workdir, script, bug, barrier, models, target):
    """Greedy one-operation deletion to a 1-minimal failing script.

    *target* is the verdict class that must be preserved.  Each candidate is
    re-recorded on the real kernel, so the result is a true reproduction.
    """
    base = Path(base_path).read_bytes()
    cache = {}

    def fails(ops):
        key = ','.join(ops)
        if key not in cache:
            trace = tracing.record(kernel, base_path, key, bug, barrier, workdir)
            record = analyse(base, trace, models)
            cache[key] = any(record['models'][m]['classes'].get(target) for m in models)
        return cache[key]

    ops = script.split(',')
    if not fails(ops):
        raise ValueError('script does not reproduce the target verdict')
    changed = True
    while changed and len(ops) > 1:
        changed = False
        for index in range(len(ops)):
            candidate = ops[:index] + ops[index + 1:]
            if fails(candidate):
                ops, changed = candidate, True
                break
    return dict(original=script, minimal=','.join(ops), operations=len(ops),
                candidates_tried=len(cache), target=target)


def _fidelity_job(job):
    script, limit = job
    kernel, base_path, workdir = _context['kernel'], _context['base_path'], Path(_context['workdir'])
    base = _context['base']
    layout = Layout(base)
    trace = tracing.record(kernel, base_path, script, 0, 0, workdir)
    overlay, points = {}, [({}, 0)]
    for index, event in enumerate(trace.ev, 1):
        if event[0] != 'W':
            continue
        overlay = dict(overlay)
        overlay[event[1]] = event[2]
        points.append((overlay, index))
    if limit and len(points) > limit:
        step = len(points) / limit
        points = [points[int(i * step)] for i in range(limit)]
    agree, disagreements, seconds = 0, [], 0.0
    image = workdir / f'fid-{os.getpid()}.img'
    for overlay, index in points:
        image.write_bytes(layout.materialize(overlay))
        started = time.perf_counter()
        console = tracing.qemu(kernel, image, None)
        seconds += time.perf_counter() - started
        writes = [(e[1], e[2]) for e in tracing.parse_events(console) if e[0] == 'W']
        expected_writes = layout.recovery_writes(overlay)
        expected_image = bytes(layout.materialize(layout.recover(overlay)))
        if writes == expected_writes and image.read_bytes() == expected_image:
            agree += 1
        else:
            disagreements.append(dict(script=script, crash_point=index,
                                      writes_match=writes == expected_writes))
    image.unlink(missing_ok=True)
    return dict(script=script, states=len(points), agree=agree,
                disagreements=disagreements, kernel_seconds=round(seconds, 3))


def fidelity(kernel, base_path, workdir, scripts, workers, limit=0):
    """Differential check: Python recovery model vs. the real kernel.

    Every ordered-prefix crash image of each script is booted on the real
    kernel.  The kernel's recovery writes and the resulting disk must be
    byte-identical to the model's prediction.
    """
    with Pool(workers, _init, (str(kernel), str(base_path), str(workdir))) as pool:
        rows = pool.map(_fidelity_job, [(s, limit) for s in scripts], chunksize=1)
    states = sum(r['states'] for r in rows)
    seconds = sum(r['kernel_seconds'] for r in rows)
    return dict(scripts=len(rows), states=states, agree=sum(r['agree'] for r in rows),
                disagreements=[d for r in rows for d in r['disagreements']],
                kernel_seconds=round(seconds, 2),
                kernel_seconds_per_state=round(seconds / max(states, 1), 4))
