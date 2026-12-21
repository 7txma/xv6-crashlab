"""公共测试。题目版只有标注练习编号的六项应在开始时失败。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import exercises  # noqa: E402
import lab  # noqa: E402
from crashlab.reuse import policy  # noqa: E402
from crashlab.reuse.exhaust import World, dispatch  # noqa: E402
from crashlab.reuse.protocol import Port, Wire, step  # noqa: E402


class Inputs(unittest.TestCase):
    def test_read_evidence(self):
        for key in 'AB':
            record, layout, trace = lab.load(key)
            self.assertEqual(len(record['streams']), 3)
            self.assertEqual(len({r['input_sha256'] for r in record['streams']}), 3)
            self.assertEqual(len({r['size'] for r in record['streams']}), 1)
            self.assertGreater(layout.size, layout.logstart)
            self.assertLess(record['clear'], trace.writes)

    def test_controls(self):
        empty = Port()
        p = step(empty, Wire('submit'), 'both', 2).state
        success = step(p, Wire('reply', p.active), 'both', 2)
        self.assertTrue(success.accepted)
        self.assertFalse(step(success.state, Wire('reply', p.active), 'both', 2).accepted)

    def test_transport(self):
        with self.assertRaises(ValueError):
            dispatch(World(), 'old:0:0', 'slot', 1)

    def test_request_fields(self):
        self.assertEqual(Wire._fields, ('op', 'token'))
        self.assertFalse(hasattr(Wire('reply', (0, 0)), 'old'))


class Exercises(unittest.TestCase):
    def test_01_disk(self):
        writes = [(4, b'a'), (4, b'b'), (6, b'c'), (4, b'd')]
        self.assertEqual(exercises.overlay(writes, 3, {2}), {4: b'a', 6: b'c'}, '练习 1')
        self.assertEqual(exercises.overlay(writes, 4, {1, 3}), {4: b'd'})
        self.assertEqual(exercises.overlay(writes, 0, set()), {})
        self.assertEqual(len(lab.compare_disks('A')), 3)

    def test_02_bytes(self):
        self.assertEqual(exercises.difference(b'abcdefg', b'abc_ef_', 3),
                         (3, [0, 1, 1]), '练习 2')
        self.assertEqual(exercises.difference(b'ab', b'ab', 1), (None, [0, 0]))
        self.assertEqual(exercises.difference(b'', b'', 2), (None, []))
        with self.assertRaises(ValueError):
            exercises.difference(b'xy', b'x', 1)

    def test_03_probes(self):
        tests = exercises.probes()
        self.assertEqual(len(tests), 2, '练习 3')
        try:
            signatures = lab.signatures(tests)
        except ValueError as exc:
            self.fail('练习 3　' + str(exc))
        self.assertEqual(len(set(signatures.values())), 4, '仍有规则无法区分')

    def test_04_allocate(self):
        retired = frozenset({(0, 2), (1, 0)})
        self.assertEqual(policy.allocate(0, 2, 3, retired), 0, '练习 4')
        self.assertIsNone(policy.allocate(1, 0, 1, frozenset({(1, 0)})))
        self.assertEqual(policy.allocate(1, 1, 3, retired), 1)

    def test_05_admit(self):
        self.assertFalse(policy.admit((1, 0), (0, 0)), '练习 5')
        self.assertFalse(policy.admit((1, 0), (1, 1)))
        self.assertFalse(policy.admit(None, (1, 0)))
        self.assertTrue(policy.admit((0, 0), (0, 0)))

    def test_06_retire(self):
        old = frozenset({(1, 0)})
        both = policy.retire(old, (0, 1))
        self.assertEqual(both, frozenset({(1, 0), (0, 1)}), '练习 6')
        self.assertIsInstance(both, frozenset)
        self.assertEqual(old, frozenset({(1, 0)}))


if __name__ == '__main__':
    unittest.main()
