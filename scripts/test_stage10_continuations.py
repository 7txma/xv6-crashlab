"""Audit every teaching-page transition and every shortest-distance certificate."""
from collections import deque
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from crashlab.reuse.continuations import (STALE, build, offer, plan, shortest,  # noqa: E402
                                          state, steady_distance)
from crashlab.reuse.exhaust import World, actions, dispatch  # noqa: E402
from crashlab.reuse.protocol import POLICIES  # noqa: E402


class FreeInput(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = {(p, n): build(p, n) for p in POLICIES for n in range(1, 5)}

    def test_every_arc_replays_on_the_controller(self):
        states = edges = 0
        for (rule, tags), graph in self.tables.items():
            nodes = graph['nodes']
            worlds = {0: World()}
            pending = deque([0])
            while pending:
                i = pending.popleft()
                w, row = worlds[i], nodes[i]
                self.assertEqual(state(w), {k: v for k, v in row.items() if k != 'arcs'})
                self.assertEqual(list(actions(w)), list(row['arcs']))
                for event, (result, j) in row['arcs'].items():
                    edges += 1
                    move = dispatch(w, event, rule, tags)
                    self.assertEqual(move.wrong, j == STALE)
                    self.assertEqual(result, move.decision.action)
                    if j == STALE:
                        self.assertTrue(event.startswith('old:') and move.decision.accepted)
                    elif j in worlds:
                        self.assertEqual(worlds[j], move.after)
                    else:
                        worlds[j] = move.after
                        pending.append(j)
            self.assertEqual(len(set(worlds.values())), len(nodes))
            self.assertEqual(set(worlds), set(range(len(nodes))))
            states += len(nodes)
        self.assertEqual((states, edges), (4484, 41664))

    def test_shortest_distances_at_every_node_for_both_alphabets(self):
        checked = reached = 0
        for graph in self.tables.values():
            for steady in (True, False):
                dist = graph['steady' if steady else 'unrestricted']
                for i, node in enumerate(graph['nodes']):
                    checked += 1
                    # Local lower bound. Also ensures absence of an outgoing
                    # edge to a finite-distance state if this one says None.
                    candidates = []
                    for event, (_, j) in node['arcs'].items():
                        if steady and event in ('reset', 'cancel'):
                            continue
                        if j == STALE:
                            candidates.append(1)
                        elif dist[j] is not None:
                            candidates.append(1 + dist[j])
                    self.assertEqual(dist[i], min(candidates, default=None))
                    witness = shortest(graph, i, steady)
                    if not candidates:
                        self.assertIsNone(witness)
                        continue
                    # Matching upper bound. The printed witness actually ends
                    # at its first erroneous acceptance.
                    reached += 1
                    self.assertEqual(len(witness), dist[i])
                    j = i
                    for event in witness:
                        self.assertNotEqual(j, STALE)
                        if steady:
                            self.assertNotIn(event, ('cancel', 'reset'))
                        _, j = graph['nodes'][j]['arcs'][event]
                    self.assertEqual(j, STALE)
        self.assertEqual((checked, reached), (8968, 6000))

    def test_closed_form_even_with_partial_histories(self):
        for n in range(1, 5):
            graph = self.tables['both', n]
            self.assertEqual(graph['unrestricted'][0], min(2*n+2, 5))
            self.assertEqual(graph['steady'][0], 2*n+2)
            self.assertEqual(shortest(graph, steady=True),
                             ['submit', 'good'] * n + ['submit', 'old:0:0'])
            changed = 0
            for i, node in enumerate(graph['nodes']):
                fields = {k: node[k] for k in ('generation', 'cursor', 'late', 'active')}
                self.assertEqual(steady_distance(fields, n), graph['steady'][i])
                self.assertLessEqual(graph['unrestricted'][i], graph['steady'][i])
                changed += graph['unrestricted'][i] != graph['steady'][i]
            self.assertEqual(changed, [2, 22, 54, 98][n-1])

    def test_legal_service_at_every_node_exposes_reject_all(self):
        total = failures = 0
        for (rule, _), graph in self.tables.items():
            for i, node in enumerate(graph['nodes']):
                result = offer(graph, i)
                total += 1
                failures += int(not result['completed'])
                self.assertEqual(result['completed'], rule != 'reject')
                self.assertEqual(result['events'][-1], 'good')
                if node['active'] is not None:
                    self.assertEqual(result['events'], ['good'])
                if node['waiting']:
                    self.assertEqual(result['events'], ['drained', 'good'])
                j = i
                for event in result['events']:
                    j = graph['nodes'][j]['arcs'][event][1]
                    self.assertNotEqual(j, STALE)
                end = graph['nodes'][j]
                self.assertFalse(end['waiting'])
                self.assertEqual(end['active'] is None, rule != 'reject')
        self.assertEqual((total, failures), (4484, 750))

    def test_same_prefix_different_service_and_prefix_is_not_rewritten(self):
        seq = ['submit', 'cancel', 'submit', 'good', 'submit', 'old:0:0']
        broken = plan(self.tables['both', 2], iter(seq), True)
        safe = plan(self.tables['guard', 2], seq, True)
        self.assertEqual(broken['prefix'], safe['prefix'])
        self.assertEqual(broken['shortest_suffix'], [])
        self.assertTrue(broken['stale'])
        self.assertIsNone(broken['service'])
        self.assertIsNone(safe['shortest_suffix'])
        self.assertEqual(safe['actions'][-2:], ['wait', 'ignore'])
        self.assertEqual(safe['service'], dict(events=['drained', 'good'], completed=True))
        self.assertEqual(plan(self.tables['both', 2], ['submit', 'reset'], True)['prefix'],
                         ['submit', 'reset'])

    def test_no_imaginary_completions_or_post_failure_events(self):
        for seq, step in [(['good'], 1), (['submit', 'old:0:0'], 2),
                          (['submit', 'good', 'submit', 'old:0:0', 'tick'], 5)]:
            with self.assertRaisesRegex(ValueError, f'step {step}'):
                plan(self.tables['both', 1], seq)
        with self.assertRaisesRegex(ValueError, 'step 5'):
            plan(self.tables['guard', 1], ['submit', 'good', 'submit', 'drained', 'old:0:0'])
        for n in (0, 5, True):
            with self.assertRaises(ValueError):
                build('both', n)


if __name__ == '__main__':
    unittest.main()
