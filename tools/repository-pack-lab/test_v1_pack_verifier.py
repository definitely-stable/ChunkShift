"""Conformance tests for the independent Fixed24 oracle."""

from compression import zstd
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import random
import struct
import tempfile
import unittest

import p0_pack_verifier as p0
from test_p0_pack_verifier import build_raw_p0_pack
import v1_differential as diff
import v1_pack_verifier as v
from v1_matrix import distance_cases, fse_frames
from v1_vectors import VECTORS, crc, encode, reseal, vectors
from v1_zstd_window import SequenceError, SequenceTables


class Source(io.BytesIO):
    def __init__(self, data, step=65536):
        super().__init__(data)
        self.step = step
        self.reads = []

    def read(self, size):
        self.reads.append((self.tell(), size))
        return super().read(min(size, self.step))


class PackOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = diff.load_examples(VECTORS)
        cls.images = {case["name"]: bytes.fromhex(case["packHex"]) for case in cls.cases}

    def test_exact_images_and_frame_maps(self):
        self.assertEqual(self.cases, vectors())
        for case in self.cases:
            with self.subTest(case=case["name"]):
                result = diff.check_case(self.images[case["name"]], case["fullVerify"], case)
                self.assertEqual(result["fullVerify"], case["fullVerify"])

    def test_abc_checkpoint_and_crc_domains(self):
        self.assertEqual(v.crc32c(b"123", b"456", b"789"), 0xe3069283)
        self.assertEqual(v.crc32c(b""), 0)
        data = self.images["raw-abc"]
        self.assertEqual(len(data), 231)
        self.assertEqual(v.crc32c(data[64:67]), 0x364b3fb7)
        self.assertEqual(v.crc32c(data[:64], data[67:91], data[91:127]), 0x158c5a49)
        self.assertEqual(v.crc32c(data[127:223]), 0x559c051f)
        self.assertEqual(v.crc32c(data), crc(data))
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         "9096cf1f6c69181097e166de956cd54a70b92e9cdc6294a040b59d081e2c6506")

    def test_all_prefixes_and_trailing_byte(self):
        for case in self.cases:
            if case["fullVerify"] == "ACCEPT":
                image = self.images[case["name"]]
                for cut in range(len(image)):
                    with self.assertRaises(v.InvalidPack, msg=f"{case['name']} at {cut}"):
                        v.verify(io.BytesIO(image[:cut]))
                with self.assertRaises(v.InvalidPack):
                    v.verify(io.BytesIO(image + b"\x00"))

    def test_p0_and_v1_reject_each_other(self):
        provisional = build_raw_p0_pack([b"abc", b"def"])
        canonical = self.images["mixed-2"]
        old_limits = p0.ReadLimits(4096, 32, 4096, 4096)
        p0.verify_pack_stream(io.BytesIO(provisional), old_limits)
        with self.assertRaises(v.InvalidPack):
            v.verify(io.BytesIO(provisional))
        with self.assertRaises(p0.PackFormatError):
            p0.verify_pack_stream(io.BytesIO(canonical), old_limits)

    def test_tail_and_bounded_reads(self):
        data = self.images["raw-abc"]
        source = Source(data)
        source.seek(45)
        full = v.verify(source)
        self.assertEqual(source.reads, [(127, 104), (0, 64), (67, 60), (64, 3)])
        source = Source(data, 1)
        self.assertEqual(v.verify(source), full)
        self.assertEqual(len(source.reads), len(data))

    def test_malformed_streams(self):
        class OverRead(Source):
            def read(self, size):
                return bytes(size + 1)

        class GrowOnPayload(Source):
            def read(self, size):
                if self.tell() == 64:
                    self.seek(0, 2)
                    self.write(b"more")
                    self.seek(64)
                return super().read(size)

        data = self.images["raw-abc"]
        for source in (OverRead(data), GrowOnPayload(data), Source(data, 0)):
            with self.assertRaises(v.InvalidPack):
                v.verify(source)

    def test_limits_before_read_or_decode(self):
        data = self.images["raw-abc"]
        exact = v.Limits(physical=231, index=60, count=1, raw=3, stored=3, decoded=3, scratch=3)
        v.verify(io.BytesIO(data), exact)
        for key, last in (("physical", 0), ("count", 1), ("index", 1),
                          ("raw", 3), ("stored", 1), ("decoded", 3), ("scratch", 3)):
            source = Source(data)
            with self.subTest(limit=key), self.assertRaises(v.LimitExceeded):
                v.verify(source, replace(exact, **{key: getattr(exact, key) - 1}))
            self.assertEqual(len(source.reads), last)
        with self.assertRaises(ValueError):
            v.Limits(index=-1)
        with self.assertRaises(ValueError):
            v.RebuildLimits(locations=-1)
        for count in (0, 2, 65536, 65537, 2**32 - 1):
            image = bytearray(data)
            struct.pack_into("<I", image, len(image) - 96, count)
            reseal(image, 1)
            source = Source(image)
            with self.assertRaises(v.InvalidPack):
                v.verify(source)
            self.assertEqual(source.reads, [(127, 104)])

    def test_large_offset_geometry_before_payload(self):
        # A sparse image with two UInt32.MaxValue raw lengths and a final
        # empty object. Reach the index at its full 64-bit offset and stop
        # on the explicit scratch cap without allocating the giant frames.
        maximum = (1 << 32) - 1
        tail = bytearray(104)
        for count in (1, 65535, 65536, 65537, maximum):
            for physical in ((1 << 32) + 1, (1 << 63) - 1, (1 << 64) - 1):
                payload = physical - 168 - count * 60
                if payload < 0:
                    continue
                start = 64 + payload
                struct.pack_into("<8sIIQQQQQII", tail, 0, b"CSHPKFT1", count, 0,
                                 payload, start, 24 * count, start + 24 * count, 36 * count, 0, 0)
                struct.pack_into("<8sQIHHQ", tail, 64, b"CSHPKTR1", physical - 104,
                                 64, 1, 0, physical)
                struct.pack_into("<I", tail, 96, crc(tail[:96]))
                limits = v.Limits(physical=physical, count=count, index=count * 60, stored=maximum)
                if payload > maximum * count:
                    with self.assertRaisesRegex(v.InvalidPack, "representable"):
                        v._geometry(tail, physical, limits)
                else:
                    self.assertEqual(v._geometry(tail, physical, limits), (count, start, 0, 0))

        data = bytearray.fromhex(encode("sparse", 2, bytes(32),
                                       [(b"a", None), (b"b", None), (b"", None)])["packHex"])
        for i, size in enumerate((maximum, maximum, 0)):
            struct.pack_into("<QII", data, 66 + 24 * i, 64 + maximum * i, size, size)
        start = 64 + 2 * maximum
        length = start + 180 + 104
        struct.pack_into("<QQQQQ", data, len(data) - 88, 2 * maximum, start, 72, start + 72, 108)
        struct.pack_into("<Q", data, len(data) - 32, length - 104)
        struct.pack_into("<Q", data, len(data) - 16, length)
        reseal(data, 3)
        # No dependence on host filesystem sparse-file support.
        class VirtualSource:
            position = 0

            def seek(self, offset, whence=0):
                self.position = length + offset if whence == 2 else offset
                return self.position

            def read(self, size):
                pos = self.position
                self.position += size
                if pos + size <= 64:
                    return data[pos:pos + size]
                if pos >= start:
                    return data[66 + pos - start:66 + pos - start + size]
                raise AssertionError("Unexpected giant payload read")

        limits = v.Limits(physical=length, raw=maximum, stored=maximum, decoded=2 * maximum)
        with self.assertRaisesRegex(v.LimitExceeded, "scratch"):
            v.verify(VirtualSource(), limits)

    def test_no_dictionary_or_prior_frame_history(self):
        image = self.images["zstd-history"]
        history = bytes(range(128))
        first = image[64:201]
        dependent = image[201:-224]
        self.assertEqual(zstd.decompress(first), history)
        self.assertEqual(dependent[4] & 3, 0)
        dictionary = zstd.ZstdDict(history, is_raw=True)
        self.assertEqual(zstd.decompress(dependent, zstd_dict=dictionary), history[5:64])
        sink = io.BytesIO()
        with self.assertRaisesRegex(v.InvalidPack, "Zstandard decode failed"):
            v.export(io.BytesIO(image), sink)
        self.assertEqual(sink.getvalue(), b"")

    def test_declared_window_bounds_actual_matches(self):
        for label, image, verdict in distance_cases():
            with self.subTest(case=label):
                self.assertEqual(diff.check_case(image, verdict)["fullVerify"], verdict)

    def test_sequence_mode_fields_even_when_window_covers_whole_frame(self):
        for descriptor in (0, 8):
            for flag in (1, 2, 3):
                with self.subTest(descriptor=descriptor, flag=flag):
                    stored = bytearray.fromhex("28b52ffd4000400302200041ea010041450000000154000a000304")
                    stored[5] = descriptor
                    raw = b"A" * 1088
                    v._zstd(memoryview(stored), memoryview(bytearray(len(raw))), v.MIB)
                    stored[21] |= flag
                    with self.assertRaises(v.InvalidPack):
                        v._zstd(memoryview(stored), memoryview(bytearray(len(raw))), v.MIB)

    def test_sequence_metadata_rejects_bad_extents_and_tables(self):
        # Empty literal section. Test both encodings of zero sequences
        # directly because the library may reject them before inspection.
        for zero in (b"\x00\x00", b"\x00\x80\x00"):
            self.assertEqual(0, SequenceTables().max_distance(memoryview(zero), 0))
            with self.assertRaisesRegex(SequenceError, "Trailing bytes"):
                SequenceTables().max_distance(memoryview(zero + b"\x01"), 0)
        for block, reason in (
            ("00 ff 01", "Missing sequence count"),
            ("00 01 01 01", "Reserved sequence mode bits"),
            ("00 01 02 01", "Reserved sequence mode bits"),
            ("00 01 c0 01", "Missing prior sequence table"),
            ("00 01 40 24 01", "Invalid repeated symbol"),
            ("00 01 80 f0 03 01", "two or more symbols"),  # LL table, precision 5, one weight 32
            ("00 01 00 00", "Missing sequence end marker"),
        ):
            with self.subTest(block=block), self.assertRaisesRegex(SequenceError, reason):
                SequenceTables().max_distance(memoryview(bytes.fromhex(block)), 3)

    def test_dynamic_sequence_tables_on_long_frames(self):
        rng = random.Random(144)
        for log in (10, 12, 16):
            raw = bytes(byte & 3 for byte in rng.randbytes(150000))
            stored = zstd.compress(raw, options={zstd.CompressionParameter.window_log: log})
            output = bytearray(len(raw))
            v._zstd(memoryview(stored), memoryview(output), v.MIB)
            self.assertEqual(raw, output)

    def test_fse_pack_verdicts_and_private_export(self):
        labels = set()
        accepted = 0
        for label, raw, stored, verdict in fse_frames():
            with self.subTest(case=label):
                self.assertNotIn(label, labels)
                labels.add(label)
                # The physical CRCs and logical digest match the intended
                # output, even for streams that permissive codecs decode.
                image = bytes.fromhex(encode(label, 2, bytes(32), [(raw, stored)])["packHex"])
                sink = io.BytesIO()
                if verdict == "ACCEPT":
                    v.export(io.BytesIO(image), sink)
                    self.assertEqual(raw, sink.getvalue())
                    accepted += 1
                else:
                    self.assertEqual(verdict, "REJECT")
                    with self.assertRaises(v.InvalidPack):
                        v.export(io.BytesIO(image), sink)
                    self.assertEqual(b"", sink.getvalue())
        self.assertEqual((len(labels), accepted), (36, 18))

    def test_fse_sequence_alphabet_and_precision_limits(self):
        # A nonzero probability at the last legal code and one past it,
        # then maximum precision and one past it. Only code 0 is used.
        for valid, invalid, reason in (
            ("94e0f7ffff33000020", "94e0f7ffff37000020", "symbols"),  # LL 35/36
            ("6400e0f7ffbf030020", "6400e0f7ffff0c0020", "symbols"),  # OF 31/32
            ("580000e0f7ffffffef20", "580000e0f7ffffff3f0320", "symbols"),  # ML 52/53
            ("94e4ff00000002", "94e5ff0100000004", "precision"),  # LL 9/10
            ("6400e37f000001", "6400e4ff000002", "precision"),  # OF 8/9
            ("580000e4ff0002", "580000e5ff010004", "precision"),  # ML 9/10
        ):
            with self.subTest(valid=valid):
                block = memoryview(bytes.fromhex("0001" + valid))
                self.assertEqual(0, SequenceTables().max_distance(block, 3))
                with self.assertRaisesRegex(SequenceError, reason):
                    SequenceTables().max_distance(memoryview(bytes.fromhex("0001" + invalid)), 3)

        # All 32 probabilities can be -1. Every slot is then reserved
        # before the normal spread starts. State 31 gives symbol 0.
        for codes in ("94{}0000", "6400{}00", "580000{}"):
            block = bytes.fromhex("0001" + codes.format("00" * 15) + "3f")
            with self.subTest(codes=codes):
                self.assertEqual(0, SequenceTables().max_distance(memoryview(block), 3))

    def test_exact_sequence_bit_extent_independent_of_decoder(self):
        for codes, reason in (
            ("94e00f020000", "Missing sequence end marker"),
            ("94e00f020010", "Short sequence bitstream"),  # initial state
            ("94e00f020040", "Short sequence bitstream"),  # extra offset bits
            ("5400002001", "Short sequence bitstream"),  # extra length bit
            ("94e00f02000001", "Incorrect sequence extent"),
        ):
            with self.subTest(codes=codes), self.assertRaisesRegex(SequenceError, reason):
                SequenceTables().max_distance(memoryview(bytes.fromhex("0001" + codes)), 35)

    def test_huffman_weight_tables_independent_of_decoder(self):
        # The eight fixed Huffman cases have one block, a 1-byte FCS,
        # and a 3-byte literals header. Inspect even codec-rejected cases.
        blocks = {name: memoryview(stored)[9:] for name, _, stored, _ in fse_frames()
                  if name.startswith("huffman-")}
        for name, reason in (("log7", "precision"), ("single", "two or more symbols"),
                             ("weight12", "symbols"), ("short-states", "weight states")):
            with self.subTest(name=name), self.assertRaisesRegex(SequenceError, reason):
                SequenceTables().max_distance(blocks["huffman-" + name], 32)
        # Shortening just the tree must not let the FSE description or
        # initial states borrow bytes from the following literal stream.
        for size in (0, 1, 2, 3, 127):
            block = bytearray(blocks["huffman-log5"])
            block[3] = size
            with self.subTest(size=size), self.assertRaises(SequenceError):
                SequenceTables().max_distance(memoryview(block), 32)

    def test_large_multisegment_zstd_and_window_budget(self):
        raw = b"abc" * 400000
        encoded = zstd.compress(raw, options={zstd.CompressionParameter.window_log: 20,
                                             zstd.CompressionParameter.checksum_flag: 1})
        image = bytes.fromhex(encode("multi", 2, bytes(32), [(raw, encoded)])["packHex"])
        sink = io.BytesIO()
        v.export(io.BytesIO(image), sink)
        self.assertEqual(sink.getvalue(), raw)
        with self.assertRaises(v.LimitExceeded):
            v.verify(io.BytesIO(self.images["zstd-window-limit"]), v.Limits(window=v.MIB - 1))

    def test_no_export_until_all_frames_and_descriptor_verified(self):
        image = self.images["mixed-1"]
        verified = v.verify(io.BytesIO(image))
        expected = verified.descriptor
        for changes in (dict(pack_id=bytes(32)), dict(suite=2), dict(physical=231),
                        dict(count=1), dict(digest=bytes(32))):
            sink = io.BytesIO()
            with self.assertRaises(v.Mismatch):
                v.export(io.BytesIO(image), sink, expected=replace(expected, **changes))
            self.assertEqual(sink.getvalue(), b"")
        damaged = bytearray(image)
        damaged[verified.frames[-1].offset] ^= 1
        sink = io.BytesIO()
        with self.assertRaises(v.InvalidPack):
            v.export(io.BytesIO(damaged), sink)
        self.assertEqual(sink.getvalue(), b"")
        self.assertFalse(verified.matched_expected_descriptor)
        self.assertEqual(v.export(io.BytesIO(image), sink, expected=expected),
                         replace(verified, matched_expected_descriptor=True))
        self.assertEqual(sink.getvalue(), b"xabc" + b"case 144\x00" * 32 + b"A" * 10)

    def test_destructive_rebuild_alternatives_and_aggregate_budgets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = [root / name for name in ("raw-abc", "mixed-2", "mixed-1")]
            for path in paths:
                path.write_bytes(self.images[path.name])
            index = root / "derived"
            index.write_bytes(b"throw away")
            index.unlink()
            orphan = root / "orphan"
            orphan.write_bytes(b"incomplete")
            result = v.rebuild(paths)
            self.assertEqual(result, v.rebuild(reversed(paths)))
            self.assertEqual(v.rebuild([]), ())
            expected = []
            for case in self.cases:
                if case["name"] in {p.name for p in paths}:
                    for f in case["frames"]:
                        expected.append((case["packId"], case["suiteCode"], f["chunkId"],
                                         f["ordinal"], f["offset"], len(bytes.fromhex(f["rawHex"])),
                                         len(bytes.fromhex(f["storedHex"])), f["encoding"], f["crc32c"]))
            observed = [(p.descriptor.pack_id.hex(), p.descriptor.suite, f.chunk_id.hex(),
                         f.ordinal, f.offset, f.raw, f.stored, f.encoding, f"{f.crc:08x}")
                        for p in result for f in p.frames]
            self.assertCountEqual(observed, expected)
            self.assertEqual({row[-2] for row in observed if row[2] == hashlib.sha256(b"abc").hexdigest()},
                             {0, 1})
            limits = v.RebuildLimits(packs=3, physical=sum(p.stat().st_size for p in paths),
                                     locations=len(expected), index=60 * len(expected),
                                     decoded=sum(row[5] for row in expected))
            self.assertEqual(v.rebuild(paths, total=limits), result)
            for key in ("packs", "physical", "locations", "index", "decoded"):
                with self.subTest(limit=key), self.assertRaises(v.LimitExceeded):
                    v.rebuild(paths, total=replace(limits, **{key: getattr(limits, key) - 1}))
            with self.assertRaises(v.InvalidPack):
                v.rebuild(paths + [orphan])
            copy = root / "copy"
            copy.write_bytes(paths[0].read_bytes())
            with self.assertRaisesRegex(v.InvalidPack, "Duplicate PackId"):
                v.rebuild(paths + [copy])

    def test_error_on_short_export_write(self):
        class ShortSink(io.BytesIO):
            def write(self, data):
                return len(data) - 1

        with self.assertRaises(OSError):
            v.export(io.BytesIO(self.images["raw-abc"]), ShortSink())

    def test_fixture_identity_is_distinct_from_acceptance(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cases.json"
            bad = next(c.copy() for c in self.cases if c["name"] == "wrong-key")
            path.write_text(json.dumps({"cases": [bad]}), encoding="utf-8")
            self.assertEqual(diff.load_examples(path), [bad])
            with self.assertRaisesRegex(v.InvalidPack, "ChunkId"):
                diff.check_case(bytes.fromhex(bad["packHex"]), "ACCEPT")
            bad["sha256OfSuppliedImage"] = "0" * 64
            path.write_text(json.dumps({"cases": [bad]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                diff.load_examples(path)

    def test_seeded_mutation_schedule(self):
        for number, family in enumerate(diff.MUTATIONS):
            kind, image, verdict = diff.generated(144, number)
            self.assertEqual(kind, family)
            self.assertEqual((kind, image, verdict), diff.generated(144, number))
            with self.subTest(category=kind):
                diff.check_case(image, verdict)

    def test_noncanonical_reproduction_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "copy.json"
            cases = [c.copy() for c in self.cases if c["fullVerify"] == "ACCEPT" and not c["optionalBits"]]
            path.write_text(json.dumps({"cases": cases}), encoding="utf-8")
            diff.check_reproduction(path, self.cases)
            cases[0].update(encode("raw-abc", 2, bytes(32), [(b"abc", None)]))
            path.write_text(json.dumps({"cases": cases}), encoding="utf-8")
            with self.assertRaises(ValueError):
                diff.check_reproduction(path, self.cases)


if __name__ == "__main__":
    unittest.main()
