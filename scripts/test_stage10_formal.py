"""Verify independent Promela edges, service obligations and negative controls."""
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from crashlab.reuse.checks import ARCHIVE, decode, read_bytes  # noqa: E402
from crashlab.reuse.formal import (FORMAL, check_spin, rank, transitions)  # noqa: E402


class TemporalModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = decode(read_bytes(ARCHIVE / FORMAL), FORMAL)
        cls.summary = check_spin(cls.data)

    def test_reachable_graphs_and_nonvacuous_obligations(self):
        graphs = self.summary['graphs']
        self.assertEqual([g['tags'] for g in graphs], [1, 2, 3, 4])
        self.assertEqual([sum(g[key] for g in graphs) for key in ('states', 'edges', 'obligations')],
                         [376, 3240, 216])
        self.assertEqual([g['tags'] for g in self.summary['fair']], [1, 2, 3, 4])
        self.assertEqual({r['mode']: r['outcome'] for r in self.summary['controls']},
                         dict(lost='cycle', unfair='cycle', reject='cycle',
                              unsafe='stale', cover='reachable'))

    def test_continuously_enabled_service_step_even_under_duplicate_delivery(self):
        for n in (1, 2, 3, 4):
            outgoing = defaultdict(dict)
            for edge in transitions(n):
                a, code, b = edge[:7], edge[7], edge[8:]
                self.assertNotIn(code, outgoing[a])
                outgoing[a][code] = b
            for state, options in outgoing.items():
                self.assertLessEqual(set(options.values()), set(outgoing))
                r = rank(state, n)
                if r:
                    progress = 4 if r == 2 else 5
                    self.assertEqual(rank(options[progress], n), r-1)
                    for code, successor in options.items():
                        if code not in (1, 2, progress):
                            self.assertEqual(rank(successor, n), r)
                            self.assertIn(progress, outgoing[successor])

    def test_same_count_but_different_event_is_rejected(self):
        changed = deepcopy(self.data)
        row = changed['runs'][0]
        lines = row['log'].splitlines()
        i = next(j for j, line in enumerate(lines) if line.startswith('EDGE '))
        edge = lines[i].split()
        edge[8] = '17'
        lines[i] = ' '.join(edge)
        row['log'] = '\n'.join(lines)
        with self.assertRaisesRegex(ValueError, r'runs\[0\].edges\['):
            check_spin(changed)

    def test_partial_search_cannot_claim_a_proof(self):
        for old, new, expected in [
                ('fairness enabled', 'fairness disabled', 'fairness'),
                ('Full statespace search', 'Bitstate search', 'full search'),
                ('errors: 0', 'errors: 1', 'errors')]:
            changed = deepcopy(self.data)
            row = changed['runs'][1]
            row['log'] = row['log'].replace(old, new)
            with self.assertRaisesRegex(ValueError, expected):
                check_spin(changed)
        changed = deepcopy(self.data)
        changed['runs'][1]['log'] += '\nWarning: Search not completed\n'
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            check_spin(changed)

    def test_cycle_witness_and_run_flags_are_required(self):
        changed = deepcopy(self.data)
        unfair = next(r for r in changed['runs'] if r['mode'] == 'unfair')
        unfair['trail'] = unfair['trail'].replace('START OF CYCLE', 'no cycle')
        with self.assertRaisesRegex(ValueError, 'missing nonprogress'):
            check_spin(changed)
        altered = deepcopy(self.data)
        altered['runs'][1]['pan'].remove('-f')
        with self.assertRaisesRegex(ValueError, r'runs\[1\].pan'):
            check_spin(altered)


if __name__ == '__main__':
    unittest.main()
