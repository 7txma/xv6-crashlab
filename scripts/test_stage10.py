"""Storage, paired QEMU records, individual byte lineage, and negative replay tests."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from crashlab.reuse.archive import (FILES, MANIFEST, PIN, inputs, release_manifest,  # noqa: E402
                                     replay, sha_files)
from crashlab.reuse.checks import (ARCHIVE, compare, decode, digest, json_text,  # noqa: E402
                                    read_bytes, write)
from crashlab.reuse.gate import GATE, check_gate, raw_serial  # noqa: E402
from crashlab.reuse.powercut import POWERCUT, check_powercut, cut_plans  # noqa: E402
from crashlab.reuse.records import check_legacy, reference  # noqa: E402
from crashlab.reuse.serial import CAPTURE, check_capture, encode, unbase64  # noqa: E402
from crashlab.reuse.witness import export_witness  # noqa: E402


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = replay()
        cls.manifest = decode(read_bytes(ARCHIVE / MANIFEST), MANIFEST)
        cls.meta = cls.manifest['metadata']

    def test_pinned_original_inputs_and_release(self):
        self.assertEqual(digest(read_bytes(ARCHIVE / MANIFEST)), PIN)
        self.assertEqual(self.manifest, release_manifest(ARCHIVE))
        for file, expected in {
                'results.json': '4264bc5add0b18e17a7dbb028b0337d83bb705089dfd6473dbfb062ec6b257d7',
                'reads.json': 'ef8364df3481e6d3b0975001d53f48037de3eff1278278b3609042710101777c',
                'recovery.json': '1b1fa83a31da57af3c0bf50011f73c4d9326cd53ecf94b8545d14786e222f8e3',
                'boot.json': '7b0a632967963b4aa710e98bd1722cc6aebba8314d56334dca4861e1fb6e0f9c'
        }.items():
            self.assertEqual(self.e.hashes[file], expected)

    def test_old_sample_sizes_dedup_and_losses(self):
        old = self.e.model.legacy
        self.assertEqual([old[k] for k in ('seeds', 'transactions', 'boundaries')], [13, 59, 46])
        self.assertEqual(old['stats']['early'], {'structural': 44, 'atomicity': 2})
        self.assertEqual(old['stats']['early'], old['stats']['relaxed'])
        h = self.e.history
        self.assertEqual((h['observations'], h['distinct_images'], h['early_images']), (138, 104, 37))
        self.assertEqual(h['early_boot'], dict(panic=16, structural=28, atomicity=2))
        self.assertEqual(h['recovery'], {'recovered': 138})
        self.assertEqual(h['boot'], {'shell': 122, 'panic': 16})

    def test_controlled_four_way_intervention(self):
        model = self.e.model
        self.assertEqual(len(model.stopped), 46)
        self.assertEqual(len({d.input_sha256 for d in model.stopped + model.disks}), 134)
        for i, stop in enumerate(model.stopped):
            normal, held, early = model.disks[3*i:3*i+3]
            self.assertTrue(all(x.trial == i for x in (stop, normal, held, early)))
            self.assertEqual((normal.kind, stop.kind, held.kind), ('ok', 'ok', 'ok'))
            self.assertIn(early.kind, ('structural', 'atomicity'))
            layout = model.layout
            for a, b, role in [(held, early, 'log-data'), (stop, normal, 'log-data'),
                               (early, normal, 'log-header'), (held, stop, 'log-header')]:
                blocks = a.overlay.keys() | b.overlay.keys()
                delta = [k for k in blocks if layout.get(a.overlay, k) != layout.get(b.overlay, k)]
                self.assertEqual([layout.role(k) for k in delta], [role])

    def test_guest_observations_include_cleared_but_unreleased(self):
        s = self.e.serial
        self.assertEqual(s['counts'], dict(recovery={'recovered': 184}, boot={'shell': 168, 'panic': 16},
                                           reads={'read': 6}))
        self.assertEqual(s['durable_stop'], dict(recovery={'recovered': 46}, boot={'shell': 46}))
        self.assertEqual(sum(s['panic_reasons'].values()), 16)
        self.assertEqual(s['guest_bytes'], 54216)

    def test_full_read_conservation_and_external_reference(self):
        self.assertEqual(len(self.e.files), 6)
        for j, (d, blob) in enumerate(zip(self.e.model.read_cases, self.e.files)):
            source = self.e.model.legacy['trials'][d.trial]['workload']
            want = reference(source)[:len(blob)]
            changes = [i for i, (a, b) in enumerate(zip(blob, want)) if a != b]
            self.assertEqual(blob, d.content)
            self.assertEqual(self.e.history['reads'][j]['file_sha256'], digest(blob))
            if d.path != 'early':
                self.assertFalse(changes)
            else:
                known = {64: (8072, 4096, 1024), 76: (10000, 7168, 1019)}
                self.assertEqual((len(blob), changes[0], len(changes)), known[d.clear])
                self.assertIn(len(blob), {c['size'] for c in self.e.model.explanations[d.trial]['legal_files']})

    def test_follow_the_reused_block_and_five_coincidences(self):
        a, b = self.e.lineage.values()
        self.assertEqual((a['old_commit'], a['future_commit'], a['slot'], a['old_home'], a['next_home']),
                         (57, 70, 3, 1007, 1010))
        self.assertEqual((a['intended']['offset'], a['victim']['offset']), (7168, 4096))
        self.assertEqual(a['new_slot_sha256'], b['old_slot_sha256'])
        self.assertEqual(b['intended'], dict(offset=0, name='d', kind='dir'))
        self.assertEqual(b['unchanged_offsets'], [7247, 7456, 7665, 7874, 8083])

    def test_projection_denominators_do_not_count_reboots(self):
        for v in self.e.protocol['variants']:
            for totals in v['totals'].values():
                self.assertEqual(totals['projections'], len(v['cases'])*46)
                self.assertEqual(sum(totals['paths'].values()), totals['marked'])
                self.assertEqual(totals['projected']['atomicity'], totals['stale_accepted']*2)
                self.assertEqual(totals['projected']['structural'], totals['stale_accepted']*44)

    def test_standalone_witness_checks_both_real_reads_without_package(self):
        with TemporaryDirectory() as temp:
            for cut, position in [(64, 4096), (76, 7168)]:
                folder = Path(temp) / str(cut)
                export_witness(self.e, cut, folder)
                self.assertFalse((folder/'crashlab').exists())
                args = [sys.executable, '-I', '-B', str(folder / 'verify_witness.py')]
                result = subprocess.run(args, cwd=temp, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f'd/a offset {position}', result.stdout)
                altered = bytearray((folder/'early.bin').read_bytes())
                altered[-1] ^= 1
                (folder/'early.bin').write_bytes(altered)
                result = subprocess.run(args, cwd=temp, capture_output=True, text=True, timeout=30)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('early: cat and recovered file differ', result.stderr)

    def test_real_gate_checkpoints_and_matching_paths(self):
        g = self.e.gate
        self.assertEqual((g['observations'], g['steps']), (180, 1178))
        self.assertEqual((sum(g['compliant_inputs'].values()), sum(g['broken_contract'].values())),
                         (166, 14))
        rows = self.e.records[GATE]['runs']
        for r in rows:
            tail = raw_serial(r['zlib_serial'], 'gate').split(b'CL_GATE_BEGIN ')[1]
            self.assertEqual(tail.count(b'CL_F\n'), int(r['path'] in ('durable_stop', 'normal')))
            self.assertEqual(tail.count(b'CL_W '), int(r['path'] in ('early', 'normal')))
        self.assertEqual(Counter(r['tags'] for r in rows), {1: 4, 2: 168, 3: 4, 4: 4})

    def test_powercut_pairs_cover_every_disk_and_cat_from_stock(self):
        data = self.e.powercut
        self.assertEqual((data['pairs'], data['steps'], data['unique_inputs']), (184, 1426, 134))
        self.assertEqual(data['restart'], dict(shell=168, panic=16))
        self.assertEqual(data['paths'], dict(normal=46, early=46, held=46, durable_stop=46))
        self.assertEqual((len(data['reads']), data['guest_bytes']), (8, 72288))
        self.assertEqual([r for r in data['reads'] if r['path'] != 'durable_stop'],
                         self.e.history['reads'])
        for r in data['reads']:
            if r['path'] == 'durable_stop':
                self.assertEqual(r['differing_bytes'], 0)
                self.assertEqual(r['file_sha256'], r['prefix_sha256'])

    def test_powercut_is_the_same_stimulus_or_its_prefix(self):
        plans = cut_plans(self.e.model)
        for i in range(0, len(plans), 4):
            normal, held, early, refused = plans[i:i+4]
            self.assertEqual({p.trial for p in plans[i:i+4]}, {i//4})
            self.assertEqual(normal.script, early.script)
            self.assertEqual(normal.script, refused.script)
            self.assertEqual(held.script.events, normal.script.events[:-2])
            self.assertEqual(normal.script.events[-2:], ('drained', 'good'))
            self.assertEqual(held.rule, normal.rule)

    def test_powercut_reassemble_from_actual_device_interrupts_only(self):
        # Independent dense replay, no policy code and no CL_BUF writes.
        import re
        for row in self.e.records[POWERCUT]['runs']:
            raw = raw_serial(row['cut_serial'], 'cut')
            self.assertEqual(raw.count(b'CL_BUF '), 1)
            second = unbase64(row['restart_serial'], 'stock').partition(b'$ ')[0]
            self.assertNotIn(b'CL_', second)
            disk = bytearray(self.e.model.layout.base)
            for block, payload in re.findall(rb'^CL_W (\d+) ([0-9a-f]*)\.\n', raw, re.M):
                at = int(block) * 1024
                disk[at:at+1024] = bytes.fromhex(payload.decode()).ljust(1024, b'\0')
            self.assertEqual(digest(disk), row['interrupted_sha256'])
            tail = raw.split(b'CL_BUF ')[1]
            flush = row['path'] in ('normal', 'durable_stop')
            self.assertEqual(tail.count(b'CL_W 2 '), int(flush))
            self.assertEqual(tail.count(b'CL_F\n'), int(flush))
            self.assertEqual(tail.count(b'CL_W 3 '), int(row['path'] in ('early', 'normal')))

    def test_equal_decisions_different_media_are_identifiable(self):
        controls = self.e.powercut['controls']
        self.assertEqual(len(controls), 6)
        self.assertEqual(sum(r['disk_changed'] for r in controls), 2)
        for item in controls:
            a = self.e.records[POWERCUT]['runs'][item['cut']-1]
            b = self.e.records[GATE]['runs'][item['direct']-1]
            self.assertEqual((a['source'], a['clear'], a['scenario'], a['rule']),
                             (b['source'], b['clear'], b['scenario'], b['rule']))
            self.assertEqual(a['interrupted_sha256'] != b['actual_sha256'], a['path'] == 'early')
            if item['disk_changed']:
                self.assertEqual(b['actual_sha256'], self.e.model.disks[3*a['trial']].input_sha256)

    def test_powercut_rejects_a_buffer_instead_of_real_write_and_reordered_flush(self):
        data = deepcopy(self.e.records[POWERCUT])
        r = data['runs'][0]
        raw = raw_serial(r['cut_serial'], 'cut')
        r['cut_serial'] = encode(zlib.compress(raw.replace(b'CL_BUF ', b'CL_W ')))
        with self.assertRaisesRegex(ValueError, r'powercut-v1.json.runs\[0\].buffered'):
            check_powercut(self.e.model, data, self.e.records)
        prefix, token, tail = raw.partition(b'CL_GATE_BEGIN ')
        self.assertIn(b'CL_F\n', tail)
        tail = tail.replace(b'CL_F\n', b'').replace(b'CL_W 2 ', b'CL_F\nCL_W 2 ')
        r['cut_serial'] = encode(zlib.compress(prefix + token + tail))
        with self.assertRaisesRegex(ValueError, r'runs\[0\].gate'):
            check_powercut(self.e.model, data, self.e.records)

    def test_powercut_rejects_a_different_stock_file_and_wrong_destinations(self):
        data = deepcopy(self.e.records[POWERCUT])
        r = data['runs'][-2]
        raw = unbase64(r['restart_serial'], 'stock')
        self.assertIn(b'recovering tail 0 dst 1010', raw)
        r['restart_serial'] = encode(raw.replace(b'dst 1010', b'dst 1007'))
        with self.assertRaisesRegex(ValueError, r'runs\[182\].restart.destinations'):
            check_powercut(self.e.model, data, self.e.records)
        prefix, token, payload = raw.partition(b'echo CL_READ_DONE\n')
        changed = bytearray(payload)
        changed[8000] ^= 1
        r['restart_serial'] = encode(prefix+token+changed)
        with self.assertRaisesRegex(ValueError, r'runs\[182\].restart.cat: mismatch at byte 8000'):
            check_powercut(self.e.model, data, self.e.records)

    def test_reject_legacy_identity_position_verdict_and_digest_edits(self):
        for file, path, new in [
                ('boot.json', ('observations', 2, 'error'), 'panic: altered'),
                ('boot.json', ('observations', 0, 'matches'), 1),
                ('boot.json', ('outcomes', 'shell'), 121),
                ('boot.json', ('observations', 0, 'input_sha256'), 'a'*64),
                ('recovery.json', ('observations', 3, 'source'), 'other'),
                ('recovery.json', ('observations', 2, 'recovery_blocks', 0), 9),
                ('recovery.json', ('observations', 0, 'actual_sha256'), '1'*64),
                ('results.json', ('trials', 45, 'early', 'kind'), 'ok'),
                ('results.json', ('ablation', 'matches', 'generation'), 0),
                ('reads.json', (2, 'differing_bytes'), 0),
                ('reads.json', (2, 'actual_sample', 4), 999),
                ('reads.json', (5, 'first_offset'), 0),
                ('reads.json', (1, 'file_sha256'), 'b'*64),
                ('reads.json', (0, 'per_block', 0), False)]:
            with self.subTest(file=file, path=path):
                changed = dict(self.e.records)
                cursor = changed[file] = deepcopy(self.e.records[file])
                for key in path[:-1]:
                    cursor = cursor[key]
                cursor[path[-1]] = new
                with self.assertRaises(ValueError) as failure:
                    check_legacy(self.e.model, changed, self.meta)
                self.assertIn(file, str(failure.exception))
                if path[0] == 'observations':
                    self.assertIn(f'[{path[1]}]', str(failure.exception))

    def test_reject_reordered_duplicated_or_missing(self):
        for f in ('reads.json', 'boot.json', 'recovery.json'):
            for edit in ('duplicate', 'missing', 'swap'):
                docs = dict(self.e.records)
                arr = docs[f] = deepcopy(docs[f])
                if isinstance(arr, dict):
                    arr = arr['observations']
                if edit == 'duplicate':
                    arr[1] = arr[0]
                elif edit == 'missing':
                    arr.pop()
                else:
                    arr[0], arr[1] = arr[1], arr[0]
                with self.assertRaisesRegex(ValueError, f):
                    check_legacy(self.e.model, docs, self.meta)

    def test_reject_change_outside_legacy_sample_in_raw_guest_bytes(self):
        capture = deepcopy(self.e.records[CAPTURE])
        r = capture['reads'][5]
        raw = bytearray(unbase64(r['serial'], CAPTURE))
        start = raw.index(b'echo CL_READ_DONE\n') + len(b'echo CL_READ_DONE\n')
        raw[start+9000] ^= 1
        r['serial'] = encode(raw)
        with self.assertRaisesRegex(ValueError, r'capture-v1.json.reads\[5\].payload: mismatch at byte 9000'):
            check_capture(self.e.model, capture, self.e.records)

    def test_reject_altered_recovery_bytes_and_missing_boot(self):
        capture = deepcopy(self.e.records[CAPTURE])
        r = capture['recovery'][0]
        raw = unbase64(r['serial'], CAPTURE)
        self.assertIn(b'CL_W 2 00', raw)
        r['serial'] = encode(raw.replace(b'CL_W 2 00', b'CL_W 2 01', 1))
        with self.assertRaisesRegex(ValueError, r'recovery\[0\].writes\[0\].data'):
            check_capture(self.e.model, capture, self.e.records)
        capture = dict(self.e.records[CAPTURE], boot=[])
        with self.assertRaisesRegex(ValueError, 'boot.length'):
            check_capture(self.e.model, capture, self.e.records)

    def test_reject_changed_kernel_decision_and_trailing_stream(self):
        data = deepcopy(self.e.records[GATE])
        r = data['runs'][0]
        raw = raw_serial(r['zlib_serial'], 'gate')
        r['zlib_serial'] = encode(zlib.compress(raw.replace(b'CL_STEP 0 ', b'CL_STEP 9 ', 1)))
        with self.assertRaisesRegex(ValueError, r'gate-v1.json.runs\[0\].gate\[1\]'):
            check_gate(self.e.model, data)
        for bad in (zlib.compress(raw) + b'tail', zlib.compress(raw)[:-2],
                    zlib.compress(bytes((256 << 10) + 1))):
            with self.assertRaisesRegex(ValueError, 'stream'):
                raw_serial(encode(bad), 'gate')

    def test_in_place_tamper_cli_exits_nonzero_and_is_read_only(self):
        with TemporaryDirectory() as temp:
            path = copytree(ARCHIVE, Path(temp) / 'changed')
            reads = deepcopy(self.e.records['reads.json'])
            reads[2]['actual_sample'][8] ^= 1
            write(path / 'reads.json', json_text(reads, pretty=True))
            before = sha_files(path, [*FILES, MANIFEST])
            result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(ROOT/'scripts/stage10.py'),
                                     'replay', str(path)], cwd=temp, text=True, encoding='utf-8',
                                    capture_output=True, timeout=90)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('reads.json[2].actual_sample[8]', result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            self.assertEqual(before, sha_files(path, [*FILES, MANIFEST]))
            self.assertEqual(set(p.name for p in path.iterdir()), set(before))

    def test_strict_json_and_release_pin(self):
        for blob in (b'{"a":0,"a":0}', b'{"a":NaN}', b'{"a":Infinity}', b'{"a":1e999}', b'\xff'):
            with self.assertRaisesRegex(ValueError, 'probe'):
                decode(blob, 'probe')
        with self.assertRaisesRegex(ValueError, 'expected int'):
            compare(0, False, 'counter')
        with TemporaryDirectory() as temp:
            path = copytree(ARCHIVE, Path(temp) / 'tamper')
            write(path / MANIFEST, '{}')
            with self.assertRaisesRegex(ValueError, 'manifest.json.sha256'):
                inputs(path)
            write(path / 'extra.json', '[]')
            (path/'boot.json').unlink()
            with self.assertRaisesRegex(ValueError, 'members: missing.*boot.json.*unexpected.*extra.json'):
                inputs(path)


if __name__ == '__main__':
    unittest.main()
