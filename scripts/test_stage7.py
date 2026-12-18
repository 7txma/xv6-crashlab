from pathlib import Path
import stat
import tempfile
import unittest
import zipfile

from stage2 import ROOT
from stage7 import MAX_FILE_BYTES, build, validate_entries, verify_bundle


class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.bundle = cls.root / 'good.zip'
        cls.source = ROOT / 'docs/validation/stage4-20261217'
        cls.report = ROOT / 'docs/validation/stage5-20261218/report.json'
        build(cls.source, cls.report, cls.bundle)

    def test_roundtrip_and_repeatable_bytes(self):
        result = verify_bundle(self.bundle)
        self.assertEqual((result['files'], result['bundle_files']), (471, 473))
        second = self.root / 'second.zip'
        build(self.source, self.report, second)
        self.assertEqual(self.bundle.read_bytes(), second.read_bytes())

    def test_output_never_overwritten(self):
        original = self.bundle.read_bytes()
        with self.assertRaisesRegex(ValueError, 'must not exist'):
            build(self.source, self.report, self.bundle)
        self.assertEqual(self.bundle.read_bytes(), original)

    def test_paths_aliases_and_links(self):
        base = [zipfile.ZipInfo('report/report.json'), zipfile.ZipInfo('report/report.md')]
        for name in ('../escape', '/absolute', 'evidence/../escape', 'evidence/C:drive',
                     'evidence/a\\b', 'evidence/NUL.txt', 'evidence/a.', 'other/file'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_entries(base + [zipfile.ZipInfo(name)])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            validate_entries(base + [zipfile.ZipInfo('evidence/A'), zipfile.ZipInfo('evidence/a')])
        link = zipfile.ZipInfo('evidence/link')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaisesRegex(ValueError, 'unsupported'):
            validate_entries(base + [link])
        with self.assertRaisesRegex(ValueError, 'collision'):
            validate_entries(base + [zipfile.ZipInfo('evidence/a'), zipfile.ZipInfo('evidence/a/b')])

    def test_size_limits_before_extraction(self):
        entry = zipfile.ZipInfo('evidence/large')
        entry.file_size = MAX_FILE_BYTES + 1
        with self.assertRaisesRegex(ValueError, 'size limit'):
            validate_entries([entry])

    def rewrite(self, path, change):
        with zipfile.ZipFile(self.bundle) as src, zipfile.ZipFile(path, 'w') as dest:
            for entry in src.infolist():
                data = src.read(entry)
                updated = change(entry.filename, data)
                if updated is not None:
                    dest.writestr(entry, updated)

    def test_tampered_and_missing_evidence(self):
        for changed in (b'changed', None):
            path = self.root / 'changed.zip'
            self.rewrite(path, lambda name, data: changed if name == 'evidence/suite.json' else data)
            with self.assertRaisesRegex(ValueError, 'checksum|file set'):
                verify_bundle(path)

    def test_missing_report_and_invalid_zip(self):
        path = self.root / 'missing.zip'
        self.rewrite(path, lambda name, data: None if name == 'report/report.md' else data)
        with self.assertRaisesRegex(ValueError, 'missing bundle reports'):
            verify_bundle(path)
        path.write_bytes(b'not a zip')
        with self.assertRaises(zipfile.BadZipFile):
            verify_bundle(path)


if __name__ == '__main__':
    unittest.main()
