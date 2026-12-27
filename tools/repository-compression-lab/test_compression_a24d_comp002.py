"""Independent Python 3.14 tests for CSCLAB03 independent oracle (A2.4d & REPO-COMP-002)."""
from compression import zstd
import hashlib
import struct
import unittest
from audit_a24d_comp002 import crc32c, parse_cslab3


def _build_minimal_cslab3(chunks: list[bytes], suite: str = "sha256", dict_bytes: bytes | None = None,
                          group_size: int = 1) -> bytes:
    assert suite == "sha256"
    has_dict = dict_bytes is not None
    dict_id = hashlib.sha256(dict_bytes).digest() if has_dict else bytes(32)
    zdict = zstd.ZstdDict(dict_bytes, is_raw=False) if has_dict else None
    comp = zstd.ZstdCompressor(level=3, zstd_dict=zdict)

    payload = bytearray()
    groups = []
    entries = []
    first = 0
    for g_idx in range(0, len(chunks), group_size):
        grp_chunks = chunks[g_idx : g_idx + group_size]
        raw_blob = b"".join(grp_chunks)
        encoded = comp.compress(raw_blob) + comp.flush()
        if len(encoded) < len(raw_blob):
            body = encoded
            enc = 2 if has_dict else 1
        else:
            body = raw_blob
            enc = 0
        offset = 96 + len(payload)
        payload.extend(body)
        groups.append((offset, len(body), len(raw_blob), first, len(grp_chunks), enc, crc32c(body)))
        within = 0
        for c in grp_chunks:
            entries.append((hashlib.sha256(c).digest(), len(groups) - 1, within, len(c)))
            within += len(c)
        first += len(grp_chunks)

    raw_total = sum(len(c) for c in chunks)
    gs = 96 + len(payload)
    group_table = b"".join(struct.pack("<q5iI", *g) for g in groups)
    chunk_table = b"".join(struct.pack("<3i20s", e[1], e[2], e[3], bytes(20)) for e in entries)
    sorted_hashes = sorted([(e[0], idx) for idx, e in enumerate(entries)], key=lambda x: x[0])
    hash_table = b"".join(struct.pack("<32si", k, ord_i) for k, ord_i in sorted_hashes)

    cs = gs + len(group_table)
    hs = cs + len(chunk_table)
    physical = hs + len(hash_table) + 104
    group_bound = 1048576 if group_size > 1 else 262144

    header = struct.pack(
        "<8s8i2q32s8s",
        b"CSCLAB03",
        2,
        group_bound,
        group_size,
        3,
        len(groups),
        len(entries),
        raw_total,
        1 if has_dict else 0,
        len(payload),
        gs,
        dict_id,
        bytes(8),
    )
    footer = struct.pack(
        "<8s4q4i16s",
        b"CSCLEND3",
        physical,
        gs,
        cs,
        hs,
        len(groups),
        len(entries),
        raw_total,
        group_bound,
        bytes(16),
    )
    body_all = header + bytes(payload) + group_table + chunk_table + hash_table + footer
    return body_all + hashlib.sha256(body_all).digest()


def _reseal(buf: bytearray) -> bytes:
    buf[-32:] = hashlib.sha256(buf[:-32]).digest()
    return bytes(buf)


class Cslab3OracleTests(unittest.TestCase):
    def setUp(self):
        self.chunks = [
            (f"chunk_header_{i:03d}_" + ("ABCDEFGHIJKLMNOP" * 200)).encode("utf-8")
            for i in range(6)
        ]
        self.dict_a = zstd.train_dict([c[:512] for c in self.chunks] * 4, 8192).dict_content
        self.dict_b = zstd.train_dict([bytes([(j * 37 + k) & 0xFF for k in range(512)]) for j in range(16)], 8192).dict_content

    def test_crc32c_published_vector(self):
        self.assertEqual(crc32c(b"123456789"), 0xE3069283)

    def test_single_chunk_and_grouped_roundtrip(self):
        img1 = _build_minimal_cslab3(self.chunks, group_size=1)
        r1 = parse_cslab3(img1, "sha256")
        self.assertEqual(r1["chunks"], 6)
        self.assertEqual(r1["groups"], 6)

        img2 = _build_minimal_cslab3(self.chunks, group_size=3)
        r2 = parse_cslab3(img2, "sha256")
        self.assertEqual(r2["chunks"], 6)
        self.assertEqual(r2["groups"], 2)
        self.assertEqual(r1["logical_sha256"], r2["logical_sha256"])

    def test_dictionary_roundtrip_and_rejections(self):
        img = _build_minimal_cslab3(self.chunks, dict_bytes=self.dict_a, group_size=1)
        res = parse_cslab3(img, "sha256", dict_bytes=self.dict_a)
        self.assertEqual(res["dict_id"], hashlib.sha256(self.dict_a).hexdigest())

        with self.assertRaises(ValueError):
            parse_cslab3(img, "sha256", dict_bytes=None)

        with self.assertRaises(ValueError):
            parse_cslab3(img, "sha256", dict_bytes=self.dict_b)

    def test_corrupt_crc_and_truncated_rejected(self):
        img = _build_minimal_cslab3(self.chunks, group_size=1)
        with self.assertRaises(ValueError):
            parse_cslab3(img[:-5], "sha256")

        bad = bytearray(img)
        bad[100] ^= 0xFF
        with self.assertRaises(ValueError):
            parse_cslab3(_reseal(bad), "sha256")

    def test_wrong_chunk_id_rejected(self):
        img = _build_minimal_cslab3(self.chunks, group_size=1)
        bad = bytearray(img)
        # Flip one bit in the first hash-index ChunkId (still sorted if we flip LSB of last entry)
        hs = struct.unpack_from("<q", bad, len(bad) - 104 + 32)[0]
        bad[hs + 36 * 5 + 31] ^= 0x01
        with self.assertRaises(ValueError):
            parse_cslab3(_reseal(bad), "sha256")


if __name__ == "__main__":
    unittest.main()
