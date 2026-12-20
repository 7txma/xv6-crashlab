"""Student-facing checks. The disk oracle enumerates projected stage-eight traces."""
import gzip
from itertools import combinations
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from crashlab.barriers import POLICIES, project, sites  # noqa: E402
from crashlab.explore import Explorer  # noqa: E402
from crashlab.hotplug import Attempt, Pool, reference  # noqa: E402
from crashlab.hotplug_checks import connect, done, event, scenarios, simulate, sweep  # noqa: E402
from crashlab.io_rules import can_lose, classify  # noqa: E402
from crashlab.trace import Trace  # noqa: E402


class StorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        traces = ROOT / 'docs/validation/stage8-20261218/traces'
        with gzip.open(traces / 'base.img.gz', 'rb') as file:
            cls.base = file.read()
        cls.trace = Trace.load(traces / 'b0-r2-01.json.gz')
        cls.sites = sites(cls.base, cls.trace)

    def test_boundary(self):
        self.assertTrue(can_lose(self.sites, '1111', 8, [8]))
        self.assertFalse(can_lose(self.sites, '1111', 9, [8]))
        self.assertTrue(can_lose(self.sites, '1110', 9, [8]))
        self.assertFalse(can_lose(self.sites, '1111', 9, [8, 9]))
        for invalid in ([], [0], [10]):
            self.assertFalse(can_lose(self.sites, '0000', 9, invalid))
        # Also observe the consequence of losing the old header clear at W9.
        trace = project(self.trace, '1110')
        writes = [i for i, e in enumerate(trace.ev, 1) if e[0] == 'W']
        model = Explorer(self.base, trace)
        matches = [model.judge(image, legal)
                   for where, image, legal in model.vcache(drops=1, window=2, nested=False)
                   if where['p'] == writes[8] and where['lost'] == [writes[7]]]
        self.assertEqual(matches, [('structural', 'inode 16: invalid type')])

    def test_compare_to_xv6_trace(self):
        # Convert event offsets (including FLUSH) to 1-based write ordinals.
        for keep in POLICIES:
            trace = project(self.trace, keep)
            positions = [i for i, e in enumerate(trace.ev, 1) if e[0] == 'W']
            ordinal = {p: w for w, p in enumerate(positions, 1)}
            expected = {(ordinal[where['p']], tuple(ordinal[i] for i in where['lost']))
                        for where, _, _ in Explorer(self.base, trace).vcache(
                            drops=2, window=8, nested=False)}
            for cut in range(1, self.trace.writes + 1):
                for count in (1, 2):
                    for lost in combinations(range(max(1, cut - 7), cut + 1), count):
                        self.assertEqual(can_lose(self.sites, keep, cut, lost),
                                         (cut, lost) in expected, (keep, cut, lost))


class CompletionTests(unittest.TestCase):
    def test_reused_slot(self):
        trace = simulate(scenarios()['slot-reuse'])
        self.assertEqual(trace[7]['result'], 'stale-generation')
        self.assertEqual(trace[7]['checkpoint']['step'], 0)
        self.assertEqual(trace[8]['result'], 'commit')

    def test_retry_on_surviving_device(self):
        pool = Pool()
        for e in connect(0) + connect(1) + [event('start'), done(0, 1), event('loss', 1)]:
            pool.apply(**e)
        unchanged = pool.snapshot()
        self.assertEqual(pool.apply(**done(0, 1)), 'stale-attempt')
        self.assertEqual(pool.snapshot(), unchanged)
        self.assertEqual(pool.apply(**done(0, 2)), 'commit')
        self.assertEqual(pool.saved, reference(1))

    def test_token_priority_and_duplicate(self):
        a = Attempt(4, {0: 2, 1: 1}, 10, {1: 13})
        for slot, gen, attempt, current, expected in [
                (0, 1, 4, 2, 'stale-generation'), (0, 1, 3, 2, 'stale-generation'),
                (0, 2, 3, 2, 'stale-attempt'), (2, 1, 4, 1, 'stale-attempt'),
                (1, 1, 4, 1, 'duplicate'), (0, 2, 4, 2, 'accept')]:
            self.assertEqual(classify(slot, gen, attempt, current, a), expected)
        self.assertEqual(a.results, {1: 13})
        self.assertEqual(classify(0, 2, 4, 2, None), 'stale-attempt')

    def test_all_one_loss_schedules(self):
        try:
            rows = sweep()
        except ValueError as exc:
            self.fail(f'掉卡重试时序未通过。{exc}')
        self.assertEqual([r['cases'] for r in rows], [2, 12, 72, 480])
        self.assertEqual(sum(r['rollbacks'] for r in rows), 447)
        self.assertEqual(sum(r['stale'] for r in rows), 2162)
        self.assertEqual(sum(r['slot_only'] for r in rows), 1269)


if __name__ == '__main__':
    unittest.main()
