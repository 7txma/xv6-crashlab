import copy
import json
from pathlib import Path
import tempfile
import unittest

from reduce_case import select_minima
from stage3 import diagnose

ARCHIVE = Path(__file__).resolve().parents[1] / 'docs/validation/stage2-20261210'


class DiagnosisTests(unittest.TestCase):
    def test_archived_failures(self):
        result = diagnose(ARCHIVE)
        self.assertEqual(result['failures'], 3)
        self.assertEqual({f['signature']: f['shortest_prefix'] for f in result['findings']},
                         {'bitmap-mismatch': 15, 'unreachable-inode': 6})

    def test_missing_prefix_rejected(self):
        import shutil
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / 'campaign'
            shutil.copytree(ARCHIVE, dest)
            report = json.loads((dest / 'report.json').read_text())
            report['cases'].pop(0)
            (dest / 'report.json').write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                diagnose(dest)

    def test_minimum_keeps_same_failure_class(self):
        row = dict(variant='early-clear', status='FAIL', cut=6,
                   detail='unreachable allocated inode', crash_image='x', crash_sha256='x')
        full = dict(cases=[row])
        short = copy.deepcopy(full)
        short['cases'][0]['cut'] = 7
        result = select_minima({0: dict(cases=[]), 1: short, 3: full})
        self.assertEqual((result[0]['operations'], result[0]['cut']), (1, 7))

    def test_infrastructure_error_not_a_counterexample(self):
        with self.assertRaisesRegex(ValueError, 'unclassified'):
            select_minima({3: dict(cases=[dict(variant='early-clear', status='FAIL', detail='guest timeout')])})


if __name__ == '__main__':
    unittest.main()
