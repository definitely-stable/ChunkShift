#!/usr/bin/env python3
"""Unit tests for the independent Python P0 provisional pack verifier."""

from __future__ import annotations

import hashlib
import io
import os
import struct
import tempfile
import unittest

import p0_pack_verifier as v


def build_raw_p0_pack(chunks: list[bytes], pack_id: bytes = b"\x00" * 32, suite: int = 2) -> bytes:
    """Build a valid provisional P0 raw pack independently (SHA-256 suite=2)."""
    assert suite == 2, "Independent test builder only hashes SHA-256"
    header = struct.pack("<8sHHHH32sQQ", b"CSRAWPK0", 1, 64, suite, 0, pack_id, 0, 0)
    payload = bytearray()
    dir_entries = bytearray()
    hash_items = []
    offset = 64
    for ordinal, data in enumerate(chunks):
        digest = hashlib.sha256(data).digest()
        crc = v.crc32c(data)
        payload.extend(data)
        dir_entries.extend(struct.pack("<QQQIHH", offset, len(data), len(data), crc, 0, 0))
        hash_items.append((digest, ordinal))
        offset += len(data)
    hash_items.sort(key=lambda x: x[0])
    hash_entries = bytearray()
    for digest, ordinal in hash_items:
        hash_entries.extend(digest)
        hash_entries.extend(struct.pack("<I", ordinal))
    dir_off = 64 + len(payload)
    hash_off = dir_off + len(dir_entries)
    footer_off = hash_off + len(hash_entries)
    physical = footer_off + 64 + 40
    footer = struct.pack(
        "<8sIIQQQQQQ",
        b"CSRAWFT0",
        len(chunks),
        0,
        len(payload),
        dir_off,
        len(dir_entries),
        hash_off,
        len(hash_entries),
        0,
    )
    trailer_head = struct.pack("<8sQIHHQ", b"CSRAWTR0", footer_off, 64, 1, 0, physical)
    trailer_crc = v.crc32c(trailer_head)
    trailer = trailer_head + struct.pack("<II", trailer_crc, 0)
    return header + bytes(payload) + bytes(dir_entries) + bytes(hash_entries) + footer + trailer


class GuardStream(io.BytesIO):
    def __init__(self, data: bytes, allowed_fn) -> None:
        super().__init__(data)
        self.allowed_fn = allowed_fn
        self.read_bytes = 0

    def read(self, size: int = -1) -> bytes:
        start = self.tell()
        out = super().read(size)
        end = start + len(out)
        if out and not self.allowed_fn(start, end):
            raise AssertionError(f"Read forbidden range [{start}, {end})")
        self.read_bytes += len(out)
        return out


class TestP0PackVerifier(unittest.TestCase):
    def setUp(self) -> None:
        self.limits = v.ReadLimits(1024 * 1024, 4096, 512 * 1024, 512 * 1024)
        self.fixture = build_raw_p0_pack([b"abc", b"", b"hello world!" * 20], pack_id=bytes(range(32)))

    def test_crc32c_standard_vector(self) -> None:
        self.assertEqual(v.crc32c(b"123456789"), 0xE3069283)

    def test_valid_pack_verifies_and_digest_matches(self) -> None:
        expected_digest = hashlib.sha256(self.fixture).hexdigest()
        vp = v.verify_pack_stream(
            io.BytesIO(self.fixture),
            self.limits,
            expected_pack_id_hex=bytes(range(32)).hex(),
            expected_pack_digest_hex=expected_digest,
        )
        self.assertEqual(vp.frame_count, 3)
        self.assertEqual(vp.physical_bytes, len(self.fixture))
        self.assertEqual(vp.pack_digest_hex, expected_digest)
        self.assertEqual(vp.blake3_verification_mode, "n/a-sha256")
        self.assertEqual(vp.locations[0].offset, 64)
        self.assertEqual(vp.locations[1].raw_length, 0)

    def test_single_byte_corruption_rejected_without_expected_digest(self) -> None:
        # Sample critical bytes across every section of the file.
        n = len(self.fixture)
        trailer_off = n - 40
        for pos in [0, 8, 10, 12, 14, 48, 56, 64, n - 104, n - 96, n - 92, n - 88, n - 48, trailer_off, trailer_off + 8, trailer_off + 16, trailer_off + 20, trailer_off + 22, trailer_off + 24, trailer_off + 32, trailer_off + 36]:
            mut = bytearray(self.fixture)
            mut[pos] ^= 0x80
            if trailer_off <= pos < trailer_off + 32:
                struct.pack_into("<I", mut, trailer_off + 32, v.crc32c(bytes(mut[trailer_off : trailer_off + 32])))
            with self.assertRaises(v.PackFormatError, msg=f"offset {pos} not rejected"):
                v.verify_pack_stream(io.BytesIO(bytes(mut)), self.limits)

    def test_all_truncations_and_trailing_byte_rejected(self) -> None:
        for cut in [0, 1, 40, 104, 200, len(self.fixture) - 1]:
            with self.assertRaises(v.PackFormatError):
                v.verify_pack_stream(io.BytesIO(self.fixture[:cut]), self.limits)
        with self.assertRaises(v.PackFormatError):
            v.verify_pack_stream(io.BytesIO(self.fixture + b"\x00"), self.limits)

    def test_hostile_count_and_length_rejected_before_payload_read(self) -> None:
        n = len(self.fixture)
        bad_count = bytearray(self.fixture)
        struct.pack_into("<I", bad_count, n - 96, 0xFFFFFFFF)
        gs = GuardStream(bytes(bad_count), lambda s, e: s >= n - 104 and e <= n)
        with self.assertRaises(v.PackFormatError):
            v.verify_pack_stream(gs, self.limits)
        self.assertEqual(gs.read_bytes, 104)

        bad_len = bytearray(self.fixture)
        dir_off = 64 + 3 + 0 + len(b"hello world!" * 20)
        struct.pack_into("<QQ", bad_len, dir_off + 8, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF)
        with self.assertRaises(v.PackFormatError):
            v.verify_pack_stream(io.BytesIO(bytes(bad_len)), self.limits)

    def test_duplicate_ordinal_and_unsorted_index_rejected(self) -> None:
        n = len(self.fixture)
        dir_off = 64 + 3 + 0 + 240
        hash_off = dir_off + 3 * 32
        dup_ord = bytearray(self.fixture)
        dup_ord[hash_off + 32 : hash_off + 36] = dup_ord[hash_off + 36 + 32 : hash_off + 36 + 36]
        with self.assertRaises(v.PackFormatError):
            v.verify_pack_stream(io.BytesIO(bytes(dup_ord)), self.limits)

        unsorted = bytearray(self.fixture)
        first = bytes(unsorted[hash_off : hash_off + 36])
        unsorted[hash_off : hash_off + 36] = unsorted[hash_off + 36 : hash_off + 72]
        unsorted[hash_off + 36 : hash_off + 72] = first
        with self.assertRaises(v.PackFormatError):
            v.verify_pack_stream(io.BytesIO(bytes(unsorted)), self.limits)

    def test_repaired_crc_still_fails_logical_sha256(self) -> None:
        mut = bytearray(self.fixture)
        mut[64] ^= 0x01
        dir_off = 64 + 3 + 240
        struct.pack_into("<I", mut, dir_off + 24, v.crc32c(bytes(mut[64:67])))
        with self.assertRaisesRegex(v.PackFormatError, "logical digest"):
            v.verify_pack_stream(io.BytesIO(bytes(mut)), self.limits)

    def test_rebuild_multiset_and_negative_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "a.pack")
            p2 = os.path.join(tmp, "b.pack")
            p_dup_id = os.path.join(tmp, "c.pack")
            p_bad = os.path.join(tmp, "bad.pack")
            with open(p1, "wb") as fh:
                fh.write(build_raw_p0_pack([b"one", b"two"], pack_id=b"\x01" * 32))
            with open(p2, "wb") as fh:
                fh.write(build_raw_p0_pack([b"one", b"three"], pack_id=b"\x02" * 32))
            res = v.rebuild_from_packs([p1, p2], self.limits, 8, 1024 * 1024, 100)
            self.assertEqual(len(res["packs"]), 2)
            self.assertEqual(len(res["locations"]), 4)

            with open(p_dup_id, "wb") as fh:
                fh.write(build_raw_p0_pack([b"four"], pack_id=b"\x01" * 32))
            with self.assertRaisesRegex(v.PackFormatError, "Repeated PackId"):
                v.rebuild_from_packs([p1, p_dup_id], self.limits, 8, 1024 * 1024, 100)

            with open(p_bad, "wb") as fh:
                fh.write(build_raw_p0_pack([b"five"], pack_id=b"\x03" * 32)[:-1])
            with self.assertRaises(v.PackFormatError):
                v.rebuild_from_packs([p1, p_bad], self.limits, 8, 1024 * 1024, 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
