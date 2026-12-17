import json
from pathlib import Path
import shutil
import tempfile
import unittest

from stage2 import ROOT
from stage5 import verify


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / 'evidence'
        shutil.copytree(ROOT / 'docs/validation/stage4-20261217', self.source)

    def test_complete_archive(self):
        result = verify(self.source)
        self.assertEqual(result['total_cuts'], 211)
        self.assertEqual(sum(r['failures'] for r in result['rows']), 24)

    def test_changed_trace_rejected(self):
        path = self.source / 'ops-1/normal/cut-001.log'
        path.write_text(path.read_text().replace('CL_WRITE 1 ', 'CL_WRITE 2 '))
        with self.assertRaisesRegex(ValueError, 'trace'):
            verify(self.source)

    def test_changed_report_rejected(self):
        path = self.source / 'ops-1/report.json'
        report = json.loads(path.read_text())
        report['cases'][0]['status'] = 'FAIL'
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, 'diagnosis'):
            verify(self.source)

    def test_failed_control_rejected(self):
        (self.source / 'ops-0/normal/control-recovery.log').write_text('CL_FAIL absent')
        with self.assertRaisesRegex(ValueError, 'control'):
            verify(self.source)

    def test_stale_summary_rejected(self):
        path = self.source / 'suite.json'
        suite = json.loads(path.read_text())
        suite['total_cuts'] -= 1
        path.write_text(json.dumps(suite))
        with self.assertRaisesRegex(ValueError, 'summary'):
            verify(self.source)


if __name__ == '__main__':
    unittest.main()
