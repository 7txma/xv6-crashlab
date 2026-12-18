import io
import json
import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import test_stage2  # noqa: E402
from crashlab import gen, kpatch  # noqa: E402
from crashlab.explore import Explorer, explore  # noqa: E402
from crashlab.fsmodel import BSIZE, Layout, RecoveryFault, fsck  # noqa: E402
from crashlab.sanitizer import sanitize  # noqa: E402
from crashlab.trace import Trace, parse_events  # noqa: E402

# Fixture layout: 64 blocks, log header 2, log slots 3-4, inodes 5, bitmap 6,
# data from 8.  Root (inode 1, block 8) holds one file (inode 2, block 9).
BASE = bytes(test_stage2.fixture())


def block(image, number):
    return bytes(image[number * BSIZE:(number + 1) * BSIZE])


def header(*blocks):
    return struct.pack(f'<i{len(blocks)}i', len(blocks), *blocks).ljust(BSIZE, b'\0')


def create_blocks():
    """Home blocks after 'create empty file new' on the fixture."""
    image = bytearray(BASE)
    struct.pack_into('<4h14I', image, 5 * BSIZE + 192, 2, 0, 0, 1, 0, *([0] * 13))
    struct.pack_into('<I', image, 5 * BSIZE + 64 + 8, 64)
    struct.pack_into('<H14s', image, 8 * BSIZE + 48, 3, b'new')
    return block(image, 5), block(image, 8)


def trace_of(steps, script='c:new'):
    """steps: 'F', ('W', block, data) or 'TE'."""
    trace = Trace(script, 0, 0, op_at=[0])
    for step in steps:
        if step == 'TE':
            trace.quiet.append(len(trace.ev))
        else:
            trace.ev.append(('F',) if step == 'F' else step)
    if trace.quiet[-1] != len(trace.ev):
        trace.quiet.append(len(trace.ev))
    return trace


def good(flushes=0):
    inode, directory = create_blocks()
    flush = ['F'] if flushes else []
    return trace_of([('W', 3, inode), ('W', 4, directory)] + flush + [('W', 2, header(5, 8))] + flush
                    + [('W', 5, inode), ('W', 8, directory)] + flush + [('W', 2, header())]
                    + (flush if flushes > 1 else []) + ['TE'])


def classes(trace, model, **options):
    return Explorer(BASE, trace, options.pop('recovery_barrier', 0)).run(model, **options)['classes']


class ModelChecks(unittest.TestCase):
    def test_fsck_matches_legacy_fixture(self):
        state = fsck(Layout(BASE), BASE)
        self.assertEqual(set(state), {'file'})
        self.assertEqual(state['file'][:3], ('file', 3, 1))

    def test_fsck_reports_leak_direction(self):
        image = bytearray(BASE)
        image[6 * BSIZE + 1] |= 4
        with self.assertRaisesRegex(ValueError, r'block 10 \(leaked\)'):
            fsck(Layout(BASE), image)

    def test_recovery_replays_and_keeps_stale_list(self):
        layout = Layout(BASE)
        inode, directory = create_blocks()
        overlay = {3: inode, 4: directory, 2: header(5, 8)}
        writes = layout.recovery_writes(overlay)
        self.assertEqual([w[0] for w in writes], [5, 8, 2])
        self.assertEqual(writes[-1][1][:12], struct.pack('<3i', 0, 5, 8))
        self.assertIn('new', fsck(layout, layout.materialize(layout.recover(overlay))))

    def test_recovery_fault_on_wild_header(self):
        layout = Layout(BASE)
        with self.assertRaises(RecoveryFault):
            layout.recovery_writes({2: struct.pack('<i', 99).ljust(BSIZE, b'\0')})
        with self.assertRaises(RecoveryFault):
            layout.recovery_writes({2: header(4000)})


class ExplorationChecks(unittest.TestCase):
    def test_correct_log_is_atomic_under_prefix_and_torn(self):
        self.assertEqual(set(classes(good(), 'prefix')), {'ok'})
        # The fixture's updates sit in the first sector, so a sector tear of
        # a log or home block may produce no new state at all.
        self.assertLessEqual(set(classes(good(), 'torn')), {'ok'})

    def test_torn_states_are_generated_across_the_sector_boundary(self):
        inode, directory = create_blocks()
        directory = directory[:600] + b'z' + directory[601:]  # also touch the second sector
        trace = trace_of([('W', 3, inode), ('W', 4, directory), ('W', 2, header(5, 8)),
                          ('W', 5, inode), ('W', 8, directory), ('W', 2, header()), 'TE'])
        result = Explorer(BASE, trace).run('torn')
        self.assertEqual((result['states'], set(result['classes'])), (4, {'ok'}))

    def test_volatile_cache_breaks_unflushed_log(self):
        found = classes(good(), 'vcache', drops=1, window=8, nested=True)
        self.assertTrue(found.get('structural'))

    def test_full_barriers_close_the_gap(self):
        found = classes(good(flushes=2), 'vcache', drops=2, window=8, nested=True, recovery_barrier=2)
        self.assertEqual(set(found), {'ok'})

    def test_early_clear_is_structural(self):
        inode, directory = create_blocks()
        trace = trace_of([('W', 3, inode), ('W', 4, directory), ('W', 2, header(5, 8)),
                          ('W', 2, header()), ('W', 5, inode), ('W', 8, directory), 'TE'])
        result = Explorer(BASE, trace).run('prefix')
        self.assertTrue(result['failed'])
        self.assertEqual(result['first']['structural']['detail'], 'unreachable allocated inode')
        self.assertEqual(result['first']['structural']['last_write']['role'], 'inode')

    def test_lost_transaction_is_durability(self):
        # Second transaction's commit record names nothing new: recovery at
        # the final boundary would be fine, but a boundary crash that falls
        # back to the previous state must be reported.
        inode, directory = create_blocks()
        trace = good()
        explorer = Explorer(BASE, trace)
        verdict, _ = explorer.judge({}, {1})
        self.assertEqual(verdict, 'durability')

    def test_free_block_garbage_is_physical_only(self):
        explorer = Explorer(BASE, good())
        overlay = dict(explorer.pre[-1])
        overlay[20] = b'x' * BSIZE
        self.assertEqual(explorer.judge(overlay, {1})[0], 'physical-only')

    def test_explore_summary(self):
        result = explore(BASE, good(), [('prefix', {}), ('torn', {})])
        self.assertEqual((result['writes'], result['transactions'], result['control_errors']), (6, 1, []))


class SanitizerChecks(unittest.TestCase):
    def rules(self, steps):
        return [f['rule'] for f in sanitize(BASE, trace_of(steps))]

    def test_clean_protocol(self):
        self.assertEqual(sanitize(BASE, good()), [])
        self.assertEqual(sanitize(BASE, good(flushes=2)), [])

    def test_missing_final_barrier(self):
        inode, directory = create_blocks()
        twice = good(flushes=1)
        twice.ev += good(flushes=1).ev
        twice.quiet.append(len(twice.ev))
        self.assertEqual([f['rule'] for f in sanitize(BASE, twice)], ['B4'])

    def test_rules(self):
        inode, directory = create_blocks()
        self.assertEqual(self.rules([('W', 5, inode), 'TE']), ['W1'])
        self.assertEqual(self.rules([('W', 3, inode), ('W', 2, header(5, 8)), ('W', 4, directory)])[:2], ['W2', 'W5'])
        self.assertEqual(self.rules([('W', 3, inode), ('W', 4, directory), ('W', 2, header(5)),
                                     ('W', 5, inode), ('W', 8, directory), ('W', 2, header()), 'TE']), ['W3'])
        self.assertEqual(self.rules([('W', 3, inode), ('W', 4, directory), ('W', 2, header(5, 8)),
                                     ('W', 2, header())])[0], 'W4')
        self.assertEqual(self.rules([('W', 3, inode), ('W', 4, directory), ('W', 2, header(5, 8)),
                                     ('W', 5, inode), ('W', 8, directory), 'TE']), ['W6'])

    def test_hint_names_the_code_path(self):
        inode, _ = create_blocks()
        finding = sanitize(BASE, trace_of([('W', 6, block(BASE, 6)), 'TE']))[0]
        self.assertEqual((finding['rule'], finding['role']), ('W1', 'bitmap'))
        self.assertIn('balloc', finding['hint'])


class TraceChecks(unittest.TestCase):
    def test_parse_and_roundtrip(self):
        console = (b'CL_W 2 0000.\nboot\n$ clrun 0 c:a\r\nCL_ARM 0 0\nCL_OP 0\nCL_W 3 ab01.\nCL_F\n'
                   b'CL_TE\nCL_TE\nCL_RET 0\nCL_OP 1\nCL_DONE\nCL_TE\n')
        trace = Trace.from_events('c:a', parse_events(console))
        self.assertEqual((len(trace.ev), trace.quiet, trace.op_at, trace.rets), (2, [0, 2], [0, 2], [0]))
        self.assertEqual(trace.ev[0][2][:2], b'\xab\x01')
        self.assertEqual((trace.txn_of(1), trace.op_of(1)), (1, 0))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 't.json.gz'
            trace.dump(path)
            first = path.read_bytes()
            self.assertEqual(Trace.load(path), trace)
            trace.dump(path)
            self.assertEqual(path.read_bytes(), first)  # deterministic archive bytes

    def test_rejects_dirty_base(self):
        console = b'CL_W 2 0100.\nCL_ARM 0 0\nCL_DONE\n'
        with self.assertRaisesRegex(ValueError, 'not quiescent'):
            Trace.from_events('', parse_events(console))


class GeneratorChecks(unittest.TestCase):
    def test_exhaustive_counts_are_stable(self):
        self.assertEqual([sum(1 for _ in gen.exhaustive(n)) for n in (1, 2, 3)], [3, 23, 224])

    def test_scripts_fit_the_shell_line(self):
        scripts = gen.SEEDS + list(gen.exhaustive(3)) + gen.randomized(50, seed=1)
        self.assertTrue(all(len(f'clrun 512 {s}') <= 98 for s in scripts))
        self.assertEqual(gen.randomized(20, seed=7), gen.randomized(20, seed=7))

    def test_only_valid_operations(self):
        for script in gen.exhaustive(3):
            first = script.split(',')[0]
            self.assertIn(first[0], 'cm')


class PatchChecks(unittest.TestCase):
    def test_every_anchor_matches_the_pinned_tree(self):
        with tempfile.TemporaryDirectory() as directory, patch('crashlab.kpatch.subprocess.run'):
            tree = Path(directory) / 'xv6'
            kpatch.prepare(tree, barrier_default=2, quiet=True)
            log = (tree / 'kernel/log.c').read_text()
            self.assertEqual(log.count('CL_FLUSH('), 5)
            self.assertIn('-DCL_BARRIER_DEFAULT=2', (tree / 'Makefile').read_text())
            self.assertIn('VIRTIO_BLK_T_FLUSH', (tree / 'kernel/virtio_disk.c').read_text())
            for bug in range(1, 10):
                self.assertTrue(any(re.search(rf'bug [!=]= {bug}\b', (tree / f).read_text())
                                    for f in ('kernel/log.c', 'kernel/fs.c')), bug)
        self.assertEqual(sorted(kpatch.MUTANTS), list(range(10)))


class ArchiveChecks(unittest.TestCase):
    def test_archived_traces_replay(self):
        import stage8
        archives = sorted((ROOT / 'docs/validation').glob('stage8-*'))
        if not archives:
            self.skipTest('no stage-eight archive yet')

        class Args:
            archive = archives[-1]
        self.assertEqual(stage8.replay(Args), 0)

        with tempfile.TemporaryDirectory() as directory:
            Args.archive = Path(directory)
            traces = Args.archive / 'traces'
            traces.mkdir()
            for name in ('a.json.gz', 'b.json.gz'):
                (traces / name).touch()
            for names in ([], ['a.json.gz'], ['a.json.gz', 'a.json.gz'],
                          ['a.json.gz', 'missing.json.gz']):
                with self.subTest(names=names), patch('sys.stderr', new_callable=io.StringIO) as err:
                    (traces / 'index.json').write_text(json.dumps([{'file': n} for n in names]))
                    self.assertEqual(stage8.replay(Args), 1)
                    self.assertIn('Invalid trace index', err.getvalue())


if __name__ == '__main__':
    unittest.main()
