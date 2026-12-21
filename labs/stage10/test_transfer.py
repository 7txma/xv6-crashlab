"""教师复测。先以未见输入测试算法，再看真实三组读取。"""
from pathlib import Path
from random import Random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import exercises  # noqa: E402
import lab  # noqa: E402
from crashlab.reuse.exhaust import World, dispatch, explore  # noqa: E402
from crashlab.reuse.protocol import Wire, step  # noqa: E402


class Transfer(unittest.TestCase):
    def test_generated_disks(self):
        rng = Random(23)
        for _ in range(100):
            writes = [(rng.randrange(5), rng.randbytes(8)) for _ in range(20)]
            cut = rng.randint(0, len(writes))
            lost = {i for i in range(1, cut+1) if rng.randrange(3) == 0}
            wanted = {}
            for number in range(cut, 0, -1):
                if number not in lost:
                    wanted.setdefault(*writes[number-1])
            self.assertEqual(exercises.overlay(writes, cut, lost), wanted)

    def test_generated_bytes(self):
        rng = Random(113)
        for size in range(137):
            a, b = rng.randbytes(size), bytearray(size)
            b[:] = a
            for j in range(3, size, 11):
                b[j] ^= 1
            for step_size in (1, 5, 16, 64):
                first, per = exercises.difference(a, b, step_size)
                self.assertEqual(first, 3 if size > 3 else None)
                indices = range(3, size, 11)
                self.assertEqual(per, [sum(i <= x < i+step_size for x in indices)
                                       for i in range(0, size, step_size)])

    def test_evidence_transfer(self):
        for case, size, index, count in [('A', 8072, 4096, 1024), ('B', 10000, 7168, 1019)]:
            rows = lab.compare_disks(case)
            for r in rows:
                self.assertEqual(r['size'], size)
                self.assertIn(size, r['legal_sizes'])
                fault = r['path'] == '提前'
                self.assertEqual(r['legal'], not fault)
                self.assertEqual(r['first'], index if fault else None)
                self.assertEqual(sum(r['per_block']), count if fault else 0)

    def test_fresh_schedules(self):
        for seed in range(100):
            tags, events = lab.challenge(seed)
            state = World()
            for event in events:
                result = dispatch(state, event, 'guard', tags)
                self.assertFalse(result.wrong)
                state = result.after
            self.assertTrue(result.decision.accepted)
            self.assertIsNone(state.port.active)
            self.assertFalse(step(state.port, Wire('reply', result.wire.token), 'guard', tags).accepted)

    def test_finite_graph(self):
        for n in range(1, 5):
            g = explore('guard', n)
            self.assertEqual((g['overlaps'], g['bad_edges'], g['failed_service']), (0, 0, 0))
            self.assertGreater(g['service_states'], 0)
            self.assertGreater(g['drain_edges'], 0)
            self.assertEqual(g['max_service_steps'], 2)


if __name__ == '__main__':
    unittest.main()
