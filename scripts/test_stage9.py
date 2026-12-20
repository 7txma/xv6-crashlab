"""Tests for the virtual accelerator, DCMI model, guest evidence and replay."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from crashlab.hotplug import Pool, TransitionError, reference  # noqa: E402
from crashlab.hotplug_checks import (audit, connect, dcmi, done, event,  # noqa: E402
                                     scenarios, simulate)
from stage9 import experiment, replay, write_report  # noqa: E402
from stage9_qemu import validate  # noqa: E402

ARCHIVE = ROOT / 'docs/validation/stage9-hotplug'


def online(n, **options):
    pool = Pool(n, **options)
    for i in range(n):
        for e in connect(i, ascend=pool.profile != 'gpu'):
            pool.apply(**e)
    return pool


class Lifecycle(unittest.TestCase):
    def test_uneven_groups_match_serial_batches(self):
        for n in range(1, 13):
            pool = online(n)
            for step in range(1, 6):
                pool.apply(op='start')
                for i in reversed(range(n)):
                    self.assertEqual(pool.saved, reference(step - 1))
                    pool.apply(**done(i, step))
                    audit(pool)
                self.assertEqual(pool.saved, reference(step))

    def test_ready_during_step_and_drain(self):
        rows = simulate(scenarios()['elastic-drain'])
        groups = [r['members'] for r in rows if r['result'] == 'requested']
        self.assertEqual(groups, [[0], [0, 1], [1, 2]])
        self.assertEqual(rows[9]['devices'][0]['state'], 'DRAINING')
        self.assertEqual(rows[11]['devices'][0]['state'], 'OFFLINE')
        self.assertEqual(rows[-1]['rollbacks'], 0)

    def test_timeout_and_late_response(self):
        pool = online(3, timeout=2)
        pool.apply(op='start')
        pool.apply(**done(2, 1))
        self.assertEqual(pool.apply(**done(2, 1)), 'duplicate')
        self.assertEqual(pool.apply(op='tick'), 'tick')
        self.assertEqual(pool.apply(op='tick'), 'timeout')
        self.assertEqual(pool.active.members, {2: 1})
        self.assertEqual(pool.active.deadline, 4)
        self.assertEqual(pool.apply(**done(2, 1)), 'stale-attempt')
        self.assertEqual(pool.apply(**done(2, 2)), 'commit')

    def test_idle_and_wait_for_first_device(self):
        pool = Pool(1)
        pool.apply(op='start')
        for _ in range(5):
            pool.apply(op='tick')
        self.assertTrue(pool.waiting)
        self.assertEqual(pool.attempts, 0)
        with self.assertRaises(TransitionError):
            pool.apply(op='start')
        for e in connect(0):
            pool.apply(**e)
        self.assertEqual(pool.active.deadline, 8)
        pool.apply(**event('drain', 0))
        pool.apply(**event('loss', 0))
        self.assertTrue(pool.waiting)
        self.assertEqual(pool.saved, reference(0))

    def test_illegal_actions_keep_state(self):
        pool = online(1)
        original = pool.snapshot()
        for e in [event('detach', 0), event('ready', 0), dcmi(0, 0), done(0, 0),
                  dict(op='attach', slot=0), event('loss', -1), event('drop', 0),
                  dict(op='loss', slot=0), dict(op='start', typo=1),
                  dict(op='reset', slot=True, generation=1)]:
            with self.assertRaises(ValueError):
                pool.apply(**e)
            self.assertEqual(pool.snapshot(), original)
        for params in [dict(size=13), dict(timeout=0), dict(profile='wrong'),
                       dict(addresses=[[0, 0], [0, 0]])]:
            with self.assertRaises(ValueError):
                Pool(**params)

    def test_bad_event_identifies_position(self):
        with self.assertRaisesRegex(ValueError, 'event 3'):
            simulate(dict(events=[*connect(0), event('detach', 0)]))


class Ascend(unittest.TestCase):
    def test_sample_order_and_query_failure(self):
        pool = online(1, profile='ascend')
        self.assertEqual(pool.apply(**dcmi(0, 0xffffffff, 2, rc=-1)), 'unknown-health')
        self.assertEqual(pool.apply(**dcmi(0, 3, 1)), 'stale-sample')
        self.assertEqual(pool.apply(**dcmi(0, 12, 3)), 'unknown-health')
        self.assertEqual(pool.devices[0].state, 'ONLINE')
        self.assertEqual(pool.apply(**dcmi(0, 0xffffffff, 4)), 'missing')
        self.assertEqual(pool.devices[0].state, 'LOST')

    def test_reset_requires_fresh_health(self):
        pool = online(1, profile='ascend')
        self.assertEqual(pool.apply(**dcmi(0, 3, 2)), 'isolated')
        pool.apply(**event('reset', 0))
        self.assertEqual(pool.apply(**dcmi(0, 0, 3)), 'stale-generation')
        with self.assertRaises(TransitionError):
            pool.apply(**event('ready', 0, 2))
        self.assertEqual(pool.apply(**dcmi(0, 1, 1, 2)), 'warning')
        with self.assertRaises(TransitionError):
            pool.apply(**event('ready', 0, 2))
        pool.apply(**dcmi(0, 0, 2, 2))
        self.assertEqual(pool.apply(**event('ready', 0, 2)), 'online')

    def test_severity_and_mapping(self):
        pool = Pool(1, profile='ascend', addresses=[(5, 2)])
        pool.apply(op='attach', slot=0)
        with self.assertRaises(ValueError):
            pool.apply(**dcmi(5, 0))
        sample = dict(dcmi(5, 0), device_id=2)
        pool.apply(**sample)
        pool.apply(**event('ready', 0))
        pool.apply(op='start')
        self.assertEqual(pool.apply(**dict(sample, seq=2, health=2)), 'draining')
        pool.apply(**done(0, 1))
        self.assertEqual(pool.devices[0].state, 'OFFLINE')

    def test_reset_scope_is_atomic(self):
        for profile, expected in [('ascend', [0]), ('ascend-shared', [])]:
            rows = simulate(scenarios()[profile + '-reset'])
            after = next(r for r in rows if r['result'] == 'reset')
            self.assertEqual(after['members'], expected)
            self.assertEqual(after['waiting'], not expected)
            self.assertEqual(after['rollbacks'], 1)
            self.assertEqual(after['attempts'], 3 if expected else 2)
            self.assertEqual(rows[-1]['checkpoint']['step'], 3)


class Evidence(unittest.TestCase):
    def test_archive(self):
        report = replay(ARCHIVE)
        self.assertEqual(len(report['traces']), 7)
        self.assertEqual(sum(r['accepted'] for r in report['sweep']), 0)

    def test_custom_round_trip_and_mismatch(self):
        sample = json.loads((ROOT / 'workloads/stage9-ascend.json').read_text(encoding='utf-8'))
        report = experiment(sample)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'out'
            write_report(path, report)
            with self.assertRaises(FileExistsError):
                write_report(path, report)
            self.assertEqual(replay(path), report)
            self.assertNotIn('/*REPORT*/', (path / 'report.html').read_text(encoding='utf-8'))
            report['traces']['custom'][9]['result'] = 'commit'
            (path / 'report.json').write_text(json.dumps(report), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                replay(path)

    def test_guest_evidence_requires_both_acknowledgements(self):
        record = json.loads((ARCHIVE / 'qemu.json').read_text(encoding='utf-8'))
        self.assertEqual(validate(record), '0000:01:00.0')
        with self.assertRaises(ValueError):
            validate(dict(record, qmp=[s for s in record['qmp'] if not s.startswith('DEVICE_')]))
        for wrong in ('absent', 'online 0000:01:00.0 card0', 'online 0000:02:00.0 card0 bochs-drm'):
            with self.assertRaises(ValueError):
                validate(dict(record, guest=[*record['guest'][:3], wrong, 'absent']))


if __name__ == '__main__':
    unittest.main()
