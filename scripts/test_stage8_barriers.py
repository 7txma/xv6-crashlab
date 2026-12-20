"""Regression tests for counterfactual commit policies. No QEMU required."""
from dataclasses import replace
import gzip
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from crashlab.barriers import (POLICIES, check_probe, compare, find_probe,  # noqa: E402
                               minimal_policies, project, sites, study)
from crashlab.trace import Trace  # noqa: E402
from scripts.barriers import render  # noqa: E402

ARCHIVE = ROOT / 'docs/validation/stage8-20261218'
TRACES = ARCHIVE / 'traces'
BASE = gzip.decompress((TRACES / 'base.img.gz').read_bytes())
SAVED = json.loads((ROOT / 'docs/validation/barrier-study/report.json').read_bytes())


def load(i, level=2):
    return Trace.load(TRACES / f'b0-r{level}-{i:02d}.json.gz')


class BarrierTests(unittest.TestCase):
    def test_projection_preserves_bytes_returns_and_markers(self):
        # Includes a multi-transaction write and the marker just past the last event.
        t = load(6)
        self.assertGreater(len(t.quiet), len(t.op_at))
        for keep, level in [('0000', 0), ('1110', 1), ('1111', 2)]:
            self.assertEqual(project(t, keep), load(6, level))
        self.assertEqual(t, load(6))

    def test_reject_misplaced_flush_even_with_four_per_transaction(self):
        t = load(0)
        t.ev[2], t.ev[3] = t.ev[3], t.ev[2]
        with self.assertRaisesRegex(ValueError, 'commit phases'):
            sites(BASE, t)
        with self.assertRaises(ValueError):
            sites(BASE, replace(load(0), bug=1))

    def test_bounds_and_narrow_window(self):
        t = load(1)
        with self.assertRaises(ValueError):
            compare(BASE, t, window=0)
        counts, witnesses, _, adjacent = compare(BASE, t, 1, 1, verify=True)
        self.assertTrue(all(sum(c.values()) == t.writes for c in counts.values()))
        self.assertEqual(witnesses, {})
        self.assertIsNone(find_probe(adjacent))

    def test_complete_comparison_matches_direct_enumeration(self):
        counts, witnesses, calls, _ = compare(BASE, load(1), verify=True)
        self.assertEqual(set(counts), set(POLICIES))
        self.assertEqual(set(witnesses), set(POLICIES) - {'1111'})
        self.assertLess(calls, sum(sum(c.values()) for c in counts.values()))
        # The first log reuse can see the previous header if the erase is lost.
        w = witnesses['1110']
        self.assertEqual((w['cut'], w['lost'], w['floor'], w['txn']), (9, [8], 0, 2))

    def test_probe_separates_and_replays_every_policy(self):
        t = load(1)
        _, _, _, adjacent = compare(BASE, t, 1, 2)
        probe = find_probe(adjacent)
        self.assertEqual(probe['cuts'], [5, 9, 12, 16])
        self.assertEqual(probe['signatures'], SAVED['probe']['signatures'])
        check_probe(BASE, t, probe)
        codes = probe['signatures']
        codes['0000'], codes['1111'] = codes['1111'], codes['0000']
        with self.assertRaisesRegex(ValueError, 'direct exploration'):
            check_probe(BASE, t, probe)

    def test_incomparable_minimal_policies(self):
        self.assertEqual(minimal_policies(['1100', '1111', '0010']), ['0010', '1100'])
        self.assertEqual(minimal_policies([]), [])

    def test_reproduce_archived_study(self):
        actual = study(ARCHIVE)
        self.assertEqual(actual, SAVED)
        self.assertEqual(actual['minimal'], ['1111'])
        self.assertEqual(actual['projections'], 26)

    def test_offline_report_escapes_script_end(self):
        document = render({'detail': '</script><script>alert(1)</script>'})
        self.assertNotIn('</script><script>alert', document)
        self.assertNotIn('__REPORT_JSON__', document)
        self.assertIn(r'\u003c/script>', document)


if __name__ == '__main__':
    unittest.main()
