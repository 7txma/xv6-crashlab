import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from stage2 import ROOT
from stage5 import render, verify
from stage6 import check


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.source = base / 'evidence'
        shutil.copytree(ROOT / 'docs/validation/stage4-20261217', self.source)
        self.report = base / 'report.json'
        self.saved = verify(self.source)
        self.write_report()
        self.report.with_suffix('.md').write_text(render(self.saved), encoding='utf-8')

    def write_report(self):
        self.report.write_text(json.dumps(self.saved), encoding='utf-8')

    def test_complete_archive(self):
        result = check(self.source, self.report)
        self.assertEqual((result['total_cuts'], result['controls']), (211, 14))

    def test_modified_deleted_added_files(self):
        target = self.source / 'suite.json'
        original = target.read_bytes()
        target.write_bytes(original + b'\n')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            check(self.source, self.report)
        target.unlink()
        with self.assertRaisesRegex(ValueError, 'file set'):
            check(self.source, self.report)
        target.write_bytes(original)
        (self.source / 'unexpected.txt').write_text('extra')
        with self.assertRaisesRegex(ValueError, 'file set'):
            check(self.source, self.report)

    def test_unsafe_manifest_paths(self):
        for name in ('../outside', '/absolute', 'C:/outside', 'a\\b', 'a/./b'):
            with self.subTest(name=name):
                self.saved['evidence_sha256'] = {name: '0' * 64}
                self.write_report()
                with self.assertRaisesRegex(ValueError, 'unsafe'):
                    check(self.source, self.report)

    def test_report_and_markdown_changes(self):
        self.saved['total_cuts'] = 0
        self.write_report()
        with self.assertRaisesRegex(ValueError, 'recomputed'):
            check(self.source, self.report)
        self.saved['total_cuts'] = 211
        self.write_report()
        self.report.with_suffix('.md').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Markdown'):
            check(self.source, self.report)

    def test_rehashed_invalid_evidence(self):
        from stage2 import sha
        path = self.source / 'ops-0/normal/control-recovery.log'
        path.write_text('CL_FAIL absent')
        self.saved['evidence_sha256'][path.relative_to(self.source).as_posix()] = sha(path)
        self.write_report()
        with self.assertRaisesRegex(ValueError, 'control'):
            check(self.source, self.report)

    def test_duplicate_keys(self):
        self.report.write_text('{"evidence_sha256": {}, "evidence_sha256": {}}')
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            check(self.source, self.report)

    def test_cli_failure(self):
        self.report.write_text('{}')
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/stage6.py'),
                                 '--source', str(self.source), '--report', str(self.report)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('FAIL:', result.stderr)


if __name__ == '__main__':
    unittest.main()
