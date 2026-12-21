"""Finite protocol checks, including independent witnesses and a nonvacuous service test."""
from collections import Counter
from itertools import combinations, product
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from crashlab.reuse.campaign import WIDTHS, cost  # noqa: E402
from crashlab.reuse.comparison import ablation, admission, controls, diagnose  # noqa: E402
from crashlab.reuse.diagnose import synthesis  # noqa: E402
from crashlab.reuse.domain import coverage, evaluate, stage9_scopes  # noqa: E402
from crashlab.reuse.exhaust import World, dispatch, explore  # noqa: E402
from crashlab.reuse.faults import fault_sweep, mutant, witness_table  # noqa: E402
from crashlab.reuse.protocol import MATCHERS, POLICIES, Port, Wire, matches, step  # noqa: E402
from crashlab.reuse.scenarios import catalogue, run, survey  # noqa: E402
from crashlab.reuse.storage import ALL_PATHS  # noqa: E402


def feed(rule, tags, events):
    world, history = World(), []
    for event in events:
        move = dispatch(world, event, rule, tags)
        history.append(move)
        world = move.after
    return history


class Admission(unittest.TestCase):
    def test_legacy_on_identical_pre_event_snapshots(self):
        original = ablation()
        self.assertEqual((original['cases'], original['notifications']), (566, 2162))
        self.assertEqual([original['matches'][p] for p in MATCHERS], [1269, 1268, 0, 0])

    def test_four_implementations_match_the_old_reference(self):
        for pair, incoming in product(product(range(2), range(4)), repeat=2):
            actual = {p: matches(p, pair, incoming) for p in MATCHERS}
            self.assertEqual(actual, admission(pair, incoming))
            self.assertEqual(matches('guard', pair, incoming), actual['both'])

    def test_original_minimum_pair(self):
        cases = controls([])
        self.assertEqual(diagnose(cases), [dict(probes=['older_request', 'previous_queue'],
                         codes={'slot': '11', 'generation': '10', 'request': '01', 'both': '00'})])
        with self.assertRaises(ValueError):
            diagnose(cases[:2])

    def test_observational_indistinguishability(self):
        world = feed('both', 1, ['submit', 'cancel', 'submit'])[-1].after
        old = dispatch(world, 'old:0:0', 'both', 1)
        timely = dispatch(world, 'good', 'both', 1)
        self.assertEqual(old.wire, timely.wire)
        self.assertEqual(old.decision, timely.decision)
        self.assertNotEqual(old.wrong, timely.wrong)
        self.assertEqual(Wire._fields, ('op', 'token'))
        self.assertEqual(Port._fields, ('generation', 'cursor', 'active', 'retired', 'draining', 'timeout'))

    def test_cancel_exhaust_late_timeout_drain_retry(self):
        seq = 'submit cancel submit cancel submit old:0:0 tick drained good'.split()
        steps = feed('guard', 2, seq)
        self.assertEqual([r.decision.action for r in steps],
                         'issue cancel issue cancel wait ignore timeout resume complete'.split())
        self.assertFalse(any(r.wrong for r in steps))
        self.assertEqual(sum(r.decision.accepted for r in steps), 1)
        self.assertEqual(steps[-2].after.late, frozenset())
        self.assertIsNone(steps[-1].after.port.active)

    def test_retire_even_success_and_reject_post_success_duplicate(self):
        seq = 'submit good old:0:0 submit old:0:0 drained good old:0:0'.split()
        steps = feed('guard', 1, seq)
        self.assertEqual([i for i, s in enumerate(steps) if s.decision.accepted], [1, 6])
        self.assertTrue(steps[3].after.port.draining)
        self.assertTrue(steps[1].after.port.retired)

    def test_no_spontaneous_drain(self):
        seq = 'submit cancel drained submit tick tick old:0:0 reset cancel submit'.split()
        port = feed('guard', 1, seq)[-1].after.port
        self.assertEqual(port, Port(0, 0, None, frozenset({(0, 0)}), True, True))
        self.assertTrue(step(port, Wire('tick'), 'guard', 1).state.timeout)

    def test_valid_drain_really_excludes_stale(self):
        w = feed('guard', 1, 'submit cancel submit drained'.split())[-1].after
        with self.assertRaisesRegex(ValueError, 'not enabled'):
            dispatch(w, 'old:0:0', 'guard', 1)
        self.assertTrue(dispatch(w, 'old:0:0', 'guard', 1, broken=True).wrong)

    def test_distinct_generations_and_wrap(self):
        a = feed('guard', 1, 'submit reset submit'.split())[-1]
        b = feed('coarse', 1, 'submit reset submit'.split())[-1]
        self.assertEqual(a.after.port.active, (1, 0))
        self.assertTrue(b.after.port.draining)
        c = feed('guard', 1, 'submit reset reset submit'.split())[-1]
        self.assertTrue(c.after.port.draining)

    def test_invalid_stimuli(self):
        for event in (Wire('submit', (0, 0)), Wire('old'), Wire('reply'),
                      Wire('reply', (2, 0)), Wire('reply', (0, 2)), Wire('reply', (0,)),
                      Wire('reply', (True, 1)), Wire('reply', (0, 0.0)), Wire('reply', [0, 1])):
            with self.assertRaises(ValueError):
                step(Port(), event, 'guard', 2)
        for number in (0, 5, True):
            with self.assertRaises(ValueError):
                explore('guard', number)


class ResetDomain(unittest.TestCase):
    def test_stage9_has_different_impact_for_same_event(self):
        scopes = stage9_scopes()
        local, shared = scopes['ascend-reset'], scopes['ascend-shared-reset']
        self.assertEqual((local['requested'], local['event']), (shared['requested'], shared['event']))
        self.assertEqual(local['affected'], [1])
        self.assertEqual(shared['affected'], [0, 1])
        self.assertEqual((local['retry_members'], shared['retry_members']), ([0], []))

    def test_coverage_against_closed_form(self):
        for group in coverage()['domains']:
            k, counts = group['size'], group['totals']
            self.assertEqual(group['trials'], 4**k)
            self.assertEqual(counts['union'], dict(complete=3**k, wait=4**k-3**k))
            self.assertEqual(counts['any'].get('unsafe', 0), 4**k-3**k-1)
            self.assertEqual(counts['single'].get('stalled', 0), 3**k-2**(k+1)+1)

    def test_duplicate_and_split_receipts(self):
        self.assertEqual(evaluate(2, 1, 1)['outcomes'],
                         dict(any='unsafe', single='wait', union='wait'))
        self.assertEqual(evaluate(2, 1, 2)['outcomes'],
                         dict(any='complete', single='stalled', union='complete'))
        for masks in [(0, 1, 0), (2, 4, 0), (2, -1, 2), (1, True, 0)]:
            with self.assertRaises(ValueError):
                evaluate(*masks)


class Exhaustive(unittest.TestCase):
    def test_closure_and_witnesses(self):
        graphs = [explore(rule, n) for n in WIDTHS for rule in POLICIES]
        self.assertEqual((sum(g['states'] for g in graphs), sum(g['edges'] for g in graphs)),
                         (4484, 41664))
        for g in graphs:
            p, n = g['rule'], g['tags']
            self.assertGreater(g['service_states'], 0)
            if p in MATCHERS:
                self.assertGreater(g['bad_edges'], 0)
                history = feed(p, n, g['shortest'])
                self.assertEqual([s.wrong for s in history], [False]*(len(history)-1) + [True])
            elif p == 'reject':
                self.assertEqual(g['bad_edges'], 0)
                self.assertEqual(g['failed_service'], g['service_states'])
                self.assertEqual(g['service_witness'], ['submit', 'good'])
            else:
                self.assertEqual((g['bad_edges'], g['failed_service'], g['overlaps']), (0, 0, 0))
                self.assertGreater(g['drain_edges'], 0)
                self.assertEqual(g['max_service_steps'], 2)
                self.assertIsNone(g['shortest'])

    def test_no_shorter_trace_for_wrap_witness(self):
        # Enumerate event *words*, without graph merging, to challenge BFS.
        graph = explore('both', 2)
        self.assertEqual(len(graph['shortest']), 5)
        worlds = [World()]
        for _ in range(4):
            out = []
            for world in worlds:
                tests = 'submit reset cancel tick drained good'.split()
                tests += [f'old:{g}:{t}' for g, t in world.late]
                for e in tests:
                    m = dispatch(world, e, 'both', 2)
                    self.assertFalse(m.wrong)
                    out.append(m.after)
            worlds = out

    def test_same_schedule_four_physical_branches(self):
        scripts = {s.name: s for s in catalogue(2)}
        for rule, name, expected in [('guard', 'wrap', 'normal'), ('guard', 'lost', 'held'),
                                     ('both', 'wrap', 'early'), ('reject', 'clean', 'durable_stop')]:
            self.assertEqual(run(scripts[name], rule, 2)['path'], expected)
        # A refused *successful* flush must never become a lost clear.
        self.assertTrue(run(scripts['clean'], 'reject', 2)['steps'][-1]['durable'])
        self.assertFalse(run(scripts['lost'], 'guard', 2)['steps'][-1]['durable'])

    def test_bad_contract_never_enters_denominator(self):
        for tags in WIDTHS:
            result = survey(tags, {k: {'ok': 1} for k in ALL_PATHS})
            self.assertNotIn('broken_fence', result['cases'])
            for p in ('guard', 'coarse'):
                loss = result['cases']['lost'][p]
                self.assertTrue(loss['blocked'] and loss['timed_out'])
                self.assertEqual(result['totals'][p]['stale_accepted'], 0)
                self.assertEqual(result['excluded']['broken_fence'][p]['path'], 'early')

    def test_adaptive_tree_routes_each_rule_and_fixed_lower_bound(self):
        for n in WIDTHS:
            cases = survey(n, {k: {} for k in ALL_PATHS})['cases']
            d = synthesis(cases)
            self.assertEqual(len(d['groups']), 5 if n == 1 else 7)
            self.assertEqual(len(d['fixed']), 4 if n == 1 else 5)
            self.assertEqual(d['lower_bound'], d['depth'])
            longest = 0
            for idx, name in enumerate(POLICIES):
                node, depth = d['tree'], 0
                while 'leaf' not in node:
                    t = d['tests'][node['test']]
                    state = cases[t['case']][name]['steps'][t['step']-1]
                    released = bool(state['released'])
                    self.assertEqual(released, bool(int(t['bits'][idx])))
                    node, depth = node['yes' if released else 'no'], depth+1
                longest = max(depth, longest)
                self.assertIn(name, node['leaf'])
            self.assertEqual(longest, 3)
            for subset in combinations(d['tests'], len(d['fixed'])-1):
                self.assertLess(len(set(zip(*(item['bits'] for item in subset)))), len(d['groups']))

    def test_cost_counter_against_explicit_reset_words(self):
        for n in WIDTHS:
            counts = Counter()
            for word in product((0, 1), repeat=6):
                def drains(p):
                    state, num = Port(), 0
                    for reset in (0, *word):
                        if reset:
                            state = step(state, Wire('reset'), p, n).state
                        state = step(state, Wire('submit'), p, n).state
                        if state.draining:
                            num += 1
                            state = step(state, Wire('drained'), p, n).state
                        state = step(state, Wire('reply', state.active), p, n).state
                    return num
                counts[drains('guard'), drains('coarse')] += 1
            hist = cost(n, length=7)['histogram']
            self.assertEqual({(r['guard'], r['coarse']): r['words'] for r in hist}, counts)

    def test_mutants_change_decisions_only_and_are_exposed(self):
        tests = fault_sweep()
        self.assertEqual(len(tests), 8)
        self.assertEqual(sum(bool(f['result']['bad_edges']) for f in tests), 6)
        self.assertEqual(sum(bool(f['result']['failed_service']) for f in tests), 2)
        for item in tests:
            r = item['result']
            events = r['shortest'] or r['service_witness']
            self.assertTrue(events)
            self.assertEqual(len(witness_table(item['id'])), len(events))
            self.assertFalse(any(m.wrong for m in feed('guard', 2, events)))
        # Checking an always-zero tag is indistinguishable from omitting it.
        self.assertFalse(explore('guard', 1, controller=mutant('generation_only'))['bad_edges'])


if __name__ == '__main__':
    unittest.main()
