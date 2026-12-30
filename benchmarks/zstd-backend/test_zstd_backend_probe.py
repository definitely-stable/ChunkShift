"""CSP envelope checks for the independent Python 3.14 backend probe."""

import tempfile
import unittest
from pathlib import Path

try:
    from compression import zstd
except ImportError:
    raise unittest.SkipTest("The backend probe requires Python 3.14 with compression.zstd")

import zstd_backend_probe as probe


MAGIC = b"\x28\xb5\x2f\xfd"
RAW_BLOCK = b"\x09\x00\x00X"  # Final raw block containing one byte.


class BackendProbeTests(unittest.TestCase):
    def test_explicit_window(self):
        for descriptor, allowed in ((0x4f, True), (0x50, True), (0x51, False)):
            frame = MAGIC + bytes([0x80, descriptor]) + (1).to_bytes(4, "little") + RAW_BLOCK
            self.assertEqual(zstd.decompress(frame), b"X")
            self.assertEqual(probe.check_header(frame, 1), allowed)

    def test_single_segment_window(self):
        for size in (1 << 20, (1 << 20) + 1):
            # Explicitly set the single-segment flag and four-byte size field.
            header = MAGIC + b"\xa0" + size.to_bytes(4, "little")
            self.assertEqual(probe.check_header(header, size), size == 1 << 20)

    def test_content_size_and_dictionary_id(self):
        valid = MAGIC + b"\x21\x00\x01" + RAW_BLOCK
        self.assertTrue(probe.check_header(valid, 1))
        self.assertFalse(probe.check_header(valid, 2))
        # Missing content size, nonzero dictionary ID, reserved bit, short header.
        for header in (b"\x00\x00", b"\x21\x01\x01", b"\x28\x01", b"\xc0\x00"):
            self.assertFalse(probe.check_header(MAGIC + header + RAW_BLOCK, 1))

    def test_one_complete_frame(self):
        frame = zstd.compress(b"X")
        self.assertEqual(probe.decode_one_frame(frame, None), (b"X", True))
        for data in (frame[:-1], frame + frame, frame + b"\x00"):
            self.assertFalse(probe.decode_one_frame(data, None)[1])

    def test_truncated_frame_file(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "frames.bin"
            for data in (b"\x01", b"\x02\x00\x00\x00X"):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    probe.read_frames(path)
