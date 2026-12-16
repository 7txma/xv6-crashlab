import struct
import unittest

import test_stage2
from stage4 import WORKLOADS, summarize
from stage3 import signature


def directory_fixture():
    image = test_stage2.fixture()
    struct.pack_into('<h', image, 5*1024+64+6, 2)  # root nlink
    struct.pack_into('<I', image, 5*1024+64+8, 64)
    struct.pack_into('<H14s', image, 8*1024+48, 3, b'dir')
    struct.pack_into('<4h14I', image, 5*1024+192, 1, 0, 0, 1, 32, 10, *([0]*12))
    struct.pack_into('<H14sH14s', image, 10*1024, 3, b'.', 1, b'..')
    image[6*1024+1] |= 4
    return image


class DirectoryChecks(unittest.TestCase):
    check = test_stage2.Checks.check

    def test_valid_directory(self):
        self.assertEqual(self.check(directory_fixture())['inodes'], 3)

    def test_wrong_parent(self):
        image = directory_fixture()
        struct.pack_into('<H', image, 10*1024+16, 2)
        with self.assertRaisesRegex(ValueError, 'wrong parent'):
            self.check(image)

    def test_wrong_directory_links(self):
        image = directory_fixture()
        struct.pack_into('<h', image, 5*1024+64+6, 1)
        with self.assertRaisesRegex(ValueError, 'wrong link count'):
            self.check(image)

    def test_directory_alias(self):
        image = directory_fixture()
        struct.pack_into('<H', image, 8*1024+32, 3)
        struct.pack_into('<h', image, 5*1024+64+6, 3)
        # Remove old file inode and its allocated block.
        image[5*1024+128:5*1024+192] = bytes(64)
        image[6*1024+1] &= ~2
        with self.assertRaisesRegex(ValueError, 'wrong parent'):
            self.check(image)

    def test_root_parent(self):
        image = directory_fixture()
        struct.pack_into('<H', image, 8*1024+16, 3)
        with self.assertRaisesRegex(ValueError, 'invalid root parent'):
            self.check(image)


class SuiteChecks(unittest.TestCase):
    def reports(self):
        return {mask: dict(operations=mask, cases=[] if not mask else [
            dict(variant='normal', status='PASS', cut=1),
            dict(variant='early-clear', status='FAIL', cut=6,
                 detail='unreachable allocated inode', crash_image='cut.img', crash_sha256='abc')])
                for mask in WORKLOADS}

    def test_finite_suite_minimum(self):
        result = summarize(self.reports())
        self.assertEqual(result['controls'], 14)
        self.assertEqual(result['minima'][0]['operation_count'], 1)

    def test_normal_regression_aborts(self):
        reports = self.reports()
        reports[7]['cases'][0]['status'] = 'FAIL'
        with self.assertRaisesRegex(ValueError, 'normal-version'):
            summarize(reports)

    def test_timeout_not_a_bug(self):
        reports = self.reports()
        reports[24]['cases'][1]['detail'] = 'guest timeout'
        with self.assertRaisesRegex(ValueError, 'unclassified'):
            summarize(reports)

    def test_missing_workload(self):
        reports = self.reports()
        del reports[8]
        with self.assertRaisesRegex(ValueError, 'coverage'):
            summarize(reports)

    def test_new_error_categories(self):
        self.assertEqual(signature('directory 3: wrong parent'), 'directory-parent')
        self.assertEqual(signature('directory 1: wrong link count'), 'directory-links')


if __name__ == '__main__':
    unittest.main()
