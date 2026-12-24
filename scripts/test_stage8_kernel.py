"""写屏障内核实验：设备日志解析、补丁、评分规则和归档。不启动 QEMU。"""
import gzip
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]

import barrier_lab  # noqa: E402
from crashlab import kernlab  # noqa: E402
from crashlab.blklog import MAGIC, parse, to_trace, workload_events, write_number, write_through  # noqa: E402
from crashlab.fsmodel import BSIZE  # noqa: E402

ARCHIVE = ROOT / 'docs/validation/kernel-barrier'


def device_log(*entries):
    """(block, data, flags) -> bytes in the dm-log-writes format."""
    raw = struct.pack('<QQQL', MAGIC, 1, len(entries), 512).ljust(512, b'\0')
    for block, data, flags in entries:
        raw += struct.pack('<QQQQ', block * 2, len(data) // 512, flags, 0).ljust(512, b'\0') + data
    return raw


def header(n, *blocks):
    return struct.pack(f'<{1 + len(blocks)}i', n, *blocks).ljust(BSIZE, b'\0')


class DeviceLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = gzip.decompress((ARCHIVE / 'base.img.gz').read_bytes())

    def test_parse_writes_flushes_and_fua(self):
        body = b'x' * BSIZE
        events = parse(device_log((3, body, 0), (0, b'', 1), (4, body, 2), (9, b'', 4)))
        self.assertEqual([e[:2] for e in events], [('W', 3), ('F',), ('W', 4), ('F',)])
        self.assertEqual(events[0][2], body)

    def test_reject_foreign_or_misaligned_log(self):
        with self.assertRaises(ValueError):
            parse(b'\0' * 512)
        with self.assertRaisesRegex(ValueError, 'block aligned'):
            parse(device_log((3, b'x' * 512, 0)))

    def test_boot_writes_are_dropped(self):
        boot, first = ('W', 2, header(0)), ('W', 3, b'a' * BSIZE)
        self.assertEqual(workload_events(self.base, [boot, ('F',), first, ('F',)]), [first, ('F',)])
        self.assertEqual(workload_events(self.base, [boot, ('F',)]), [])

    def test_transactions_end_at_the_erase_and_its_flush(self):
        body, flush = b'a' * BSIZE, ('F',)
        events = [('W', 3, body), flush, ('W', 2, header(1, 900)), flush, ('W', 900, body), flush,
                  ('W', 2, header(0, 900)), flush, ('W', 3, body)]
        trace = to_trace(self.base, 's', events)
        self.assertEqual(trace.quiet, [0, 8, 9])
        self.assertEqual(write_number(trace, 7), 4)
        self.assertFalse(write_through(to_trace(self.base, 's', events)))
        self.assertTrue(write_through(to_trace(self.base, 's', events[:8])))


class LabTests(unittest.TestCase):
    def test_patches_apply_and_touch_only_the_exercise_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean = barrier_lab.xv6(Path(tmp) / 'clean')
            for edition in ('starter', 'answer'):
                tree = barrier_lab.xv6(Path(tmp) / edition, edition)
                changed = {p.relative_to(clean).as_posix() for p in clean.rglob('*')
                           if p.is_file() and p.read_bytes() != (tree / p.relative_to(clean)).read_bytes()}
                self.assertEqual(changed, {'kernel/defs.h', 'kernel/log.c', 'kernel/virtio.h', 'kernel/virtio_disk.c'})
                log = (tree / 'kernel/log.c').read_text()
                self.assertEqual(log.count(barrier_lab.FLUSH), 6 if edition == 'answer' else 0)
                self.assertEqual('TODO' in log, edition == 'starter')

    def test_patch_refuses_a_different_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = barrier_lab.xv6(Path(tmp) / 'xv6')
            barrier_lab.replace(tree / 'kernel/log.c', 'recover_from_log(void)\n{', 'recover_from_log(void) {')
            with self.assertRaises(ValueError):
                barrier_lab.patch(tree, barrier_lab.LESSON / 'answer.patch')

    def test_student_export_has_no_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            barrier_lab.export(Path(tmp) / 'lab')
            student, answer = Path(tmp) / 'lab/student', Path(tmp) / 'lab/answer'
            self.assertFalse((student / 'TEACHER.md').exists())
            self.assertTrue((answer / 'TEACHER.md').exists())
            self.assertNotIn('writeback', (student / 'xv6/kernel/virtio_disk.c').read_text())
            self.assertIn('writeback', (answer / 'xv6/kernel/virtio_disk.c').read_text())
            self.assertEqual((student / 'expected.json').read_text(encoding='utf-8'),
                             (barrier_lab.LESSON / 'expected.json').read_text(encoding='utf-8'))


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = json.loads((ARCHIVE / 'report.json').read_text(encoding='utf-8'))
        cls.base = gzip.decompress((ARCHIVE / 'base.img.gz').read_bytes())

    def test_every_variant_scored_as_intended(self):
        self.assertEqual({k: v['score'] for k, v in self.document['results'].items()}, barrier_lab.SCORES)
        self.assertEqual(self.document['expected'],
                         json.loads((barrier_lab.LESSON / 'expected.json').read_text(encoding='utf-8')))
        # the overview page opens offline and shows the archived numbers
        page = (barrier_lab.LESSON / 'overview.html').read_text(encoding='utf-8')
        self.assertNotRegex(page, r'(src|href)="https?://')
        total = self.document['results']['answer']['total']
        self.assertIn(f'<td class=n>{total["writes"]}</td><td class=n>{total["flushes"]}</td>', page)

    def test_recompute_answer_and_one_defect_of_each_kind(self):
        names = ['upstream', 'answer', 'without-B4', 'recovery-without-B3']
        self.assertEqual([name for name, _ in barrier_lab.replay(ARCHIVE, names)], names)

    def test_missing_erase_flush_needs_a_second_transaction(self):
        found = self.document['results']['without-B4']['counterexample']
        self.assertEqual((found['txn'], found['cut']), (2, 9))
        self.assertEqual(found['lost'], [[8, 'log-header', 2]])

    def test_concurrent_scripts_share_transactions(self):
        rows = self.document['results']['answer']['rows']
        merged = next(r for r in rows if r['script'] == 'c:a,w:a:3000:1+c:b,w:b:3000:2+m:d,c:d/x')
        self.assertLess(merged['transactions'], 6)

    def test_wrong_contents_score_nothing(self):
        traces = kernlab.load(ARCHIVE / 'answer')
        expected = dict(self.document['expected'], **{'c:a': '0' * 64})
        result = kernlab.judge(self.base, traces, expected)
        self.assertEqual(result['score'], 0)
        self.assertIn('内容不对', result['notes']['driver'][0])


if __name__ == '__main__':
    unittest.main()
