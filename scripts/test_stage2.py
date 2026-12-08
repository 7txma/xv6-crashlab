import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_image import check_image
from stage2 import prepare


def fixture():
    image = bytearray(64*1024)
    struct.pack_into('<8I', image, 1024, 0x10203040, 64, 56, 16, 3, 2, 5, 6)
    # Root directory and one file; inode 0 stays unused.
    struct.pack_into('<4h14I', image, 5*1024+64, 1, 0, 0, 1, 48, 8, *([0]*12))
    struct.pack_into('<4h14I', image, 5*1024+128, 2, 0, 0, 1, 3, 9, *([0]*12))
    for off, ino, name in [(0, 1, b'.'), (16, 1, b'..'), (32, 2, b'file')]:
        struct.pack_into('<H14s', image, 8*1024+off, ino, name)
    image[9*1024:9*1024+3] = b'abc'
    image[6*1024] = 255
    image[6*1024+1] = 3
    return image


class Checks(unittest.TestCase):
    def check(self, image):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'disk.img'
            path.write_bytes(image)
            return check_image(path)

    def test_valid(self):
        self.assertEqual(self.check(fixture())['inodes'], 2)

    def test_bitmap_leak(self):
        image = fixture()
        image[6*1024+1] |= 4
        with self.assertRaisesRegex(ValueError, 'bitmap mismatch'):
            self.check(image)

    def test_duplicate_block(self):
        image = fixture()
        struct.pack_into('<I', image, 5*1024+128+12, 8)
        with self.assertRaisesRegex(ValueError, 'duplicate block'):
            self.check(image)

    def test_dangling_entry(self):
        image = fixture()
        struct.pack_into('<H', image, 8*1024+32, 3)
        with self.assertRaisesRegex(ValueError, 'dangling entry'):
            self.check(image)

    def test_truncated(self):
        with self.assertRaisesRegex(ValueError, 'superblock'):
            self.check(b'bad')

    def test_private_source_patches(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory) / 'xv6'
            with patch('stage2.subprocess.run'):
                prepare(tree)
            self.assertIn('CL_STOP', (tree / 'kernel/virtio_disk.c').read_text())
            self.assertIn('_crashcase', (tree / 'Makefile').read_text())


if __name__ == '__main__':
    unittest.main()
