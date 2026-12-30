"""Independent Python 3.14 (stdlib compression.zstd) CSCLAB03 parser, decoder,
and evidence verifier for REPO-COMP-001 A2.4d and REPO-COMP-002.

Verifies without calling any C# writer/reader code:
  1. Full CSCLAB03 wire layout, header/footer/index bijection, and SHA-256 file seal.
  2. Independent polynomial CRC32C over every stored group payload.
  3. Independent libzstd decompression via Python 3.14 `compression.zstd` (both
     dictionary-free frames and dictionary-backed frames via `zstd.ZstdDict`).
  4. Explicit 256-bit DictionaryId binding (SHA-256 of exact dictionary bytes).
  5. Exact logical SHA-256 per chunk (for sha256 suite) and full logical stream
     SHA-256 across all chunks (for both blake3 and sha256 suites).
  6. Negative/hostile mutation rejection (truncated file, bad CRC, bad dict,
     missing dict, wrong ChunkId, corrupt hash index).
"""
from compression import zstd
import hashlib
import json
from pathlib import Path
import struct
import sys

MIB = 1048576
MAX_CHUNK = 262144
MAX_GROUP_BOUND = 4 * MIB
HEADER_BYTES = 96
FOOTER_AND_SEAL = 104


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def _make_crc32c_table():
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ (0x82F63B78 if (c & 1) else 0)
        table.append(c)
    return table


_CRC_TABLE = _make_crc32c_table()


def crc32c(data: bytes) -> int:
    state = 0xFFFFFFFF
    for b in data:
        state = _CRC_TABLE[(state ^ b) & 0xFF] ^ (state >> 8)
    return state ^ 0xFFFFFFFF


def parse_cslab3(image_bytes: bytes, expected_suite: str, dict_bytes: bytes | None = None) -> dict:
    require(301 <= len(image_bytes) <= 80 * MIB, "file extent out of bounds")
    require(hashlib.sha256(image_bytes[:-32]).digest() == image_bytes[-32:], "file SHA-256 seal mismatch")

    (
        magic,
        sid,
        group_bound,
        max_chunks_per_group,
        comp_level,
        gcount,
        ncount,
        raw_total,
        flags,
        payload_bytes,
        gs_header,
        dict_id_bytes,
        reserved,
    ) = struct.unpack_from("<8s8i2q32s8s", image_bytes, 0)

    require(magic == b"CSCLAB03", "header magic")
    require(sid == (1 if expected_suite == "blake3" else 2), "hash suite id")
    require(MAX_CHUNK <= group_bound <= MAX_GROUP_BOUND, "group bound")
    require(0 <= max_chunks_per_group <= 64 and 0 <= comp_level <= 19, "header params")
    require(0 < gcount <= ncount <= 16384 and 0 < raw_total <= 64 * MIB, "counts/raw total")
    require(flags in (0, 1) and not any(reserved), "header flags/reserved")

    has_dict = (flags & 1) != 0
    if has_dict:
        require(any(dict_id_bytes), "missing dictionary id in header")
        require(dict_bytes is not None and len(dict_bytes) > 0, "dictionary required but not provided")
        require(hashlib.sha256(dict_bytes).digest() == dict_id_bytes, "dictionary SHA-256 identity mismatch")
        zdict = zstd.ZstdDict(dict_bytes, is_raw=False)
    else:
        require(not any(dict_id_bytes), "non-zero dictionary id without flag")
        zdict = None

    footer_off = len(image_bytes) - FOOTER_AND_SEAL
    index_size = 32 * gcount + 68 * ncount
    require(0 < payload_bytes <= raw_total, "payload bounds")
    require(gs_header == HEADER_BYTES + payload_bytes, "group table offset")
    require(footer_off == gs_header + index_size, "footer offset")

    cs = gs_header + 32 * gcount
    hs = cs + 32 * ncount
    fm, fphys, fgs, fcs, fhs, fgc, fnc, fraw, fbound, fpad = struct.unpack_from(
        "<8s4q4i16s", image_bytes, footer_off
    )
    require(
        (fm, fphys, fgs, fcs, fhs, fgc, fnc, fraw, fbound)
        == (b"CSCLEND3", len(image_bytes), gs_header, cs, hs, gcount, ncount, raw_total, group_bound)
        and not any(fpad),
        "footer geometry",
    )

    keys: list[str | None] = [None] * ncount
    prior_key = None
    for i in range(ncount):
        kbytes, ordinal = struct.unpack_from("<32si", image_bytes, hs + 36 * i)
        require(0 <= ordinal < ncount and keys[ordinal] is None, "hash index bijection")
        require(prior_key is None or prior_key < kbytes, "hash index ordering")
        keys[ordinal] = kbytes.hex()
        prior_key = kbytes

    cursor = HEADER_BYTES
    ordinal = 0
    raw_seen = 0
    raw_groups = 0
    logical_hasher = hashlib.sha256()

    for g in range(gcount):
        offset, stored, raw, first, count, encoding, crc = struct.unpack_from(
            "<q5iI", image_bytes, gs_header + 32 * g
        )
        require(
            offset == cursor
            and 0 < stored <= raw <= group_bound
            and cursor + stored <= gs_header
            and first == ordinal
            and 0 < count <= ncount - ordinal
            and (max_chunks_per_group == 0 or count <= max_chunks_per_group)
            and raw_seen + raw <= raw_total,
            "group geometry",
        )
        body = image_bytes[cursor : cursor + stored]
        require(crc32c(body) == crc, "group CRC32C mismatch")

        if encoding == 0:
            require(stored == raw, "raw encoding length")
            decoded = body
            raw_groups += 1
        elif encoding == 1:
            require(not has_dict and stored < raw, "nodict zstd encoding")
            dec = zstd.ZstdDecompressor()
            decoded = dec.decompress(body, max_length=raw + 1)
            require(dec.eof and not dec.unused_data and len(decoded) == raw, "zstd decode length")
        elif encoding == 2:
            require(has_dict and stored < raw and zdict is not None, "dict zstd encoding")
            dec = zstd.ZstdDecompressor(zstd_dict=zdict)
            decoded = dec.decompress(body, max_length=raw + 1)
            require(dec.eof and not dec.unused_data and len(decoded) == raw, "dict zstd decode length")
        else:
            raise ValueError(f"unknown encoding {encoding}")

        within = 0
        for idx in range(first, first + count):
            gi, start, length, pad = struct.unpack_from("<3i20s", image_bytes, cs + 32 * idx)
            require(
                gi == g and start == within and 0 < length <= MAX_CHUNK and within + length <= raw and not any(pad),
                "chunk entry geometry",
            )
            chunk = decoded[within : within + length]
            if expected_suite == "sha256":
                require(hashlib.sha256(chunk).hexdigest() == keys[idx], "SHA-256 ChunkId mismatch")
            logical_hasher.update(chunk)
            within += length

        require(within == raw, "group chunk coverage")
        raw_seen += raw
        ordinal += count
        cursor += stored

    require(cursor == gs_header and ordinal == ncount and raw_seen == raw_total, "full pack coverage")

    return {
        "physical_bytes": len(image_bytes),
        "payload_bytes": payload_bytes,
        "metadata_bytes": len(image_bytes) - payload_bytes,
        "groups": gcount,
        "raw_groups": raw_groups,
        "chunks": ncount,
        "raw_bytes": raw_total,
        "dict_id": dict_id_bytes.hex(),
        "file_sha256": hashlib.sha256(image_bytes).hexdigest(),
        "logical_sha256": logical_hasher.hexdigest(),
    }


def audit_a24d_output(output_dir: Path) -> dict:
    report = json.loads((output_dir / "a24d-results.json").read_text(encoding="utf-8"))
    require(report["phase"] == "REPO_COMP_001_A2_4D_MATRIX", "a24d phase")
    images_dir = output_dir / "retained-images"
    verified = 0
    for item in report["retained_images"]:
        img_path = images_dir / item["file"]
        parsed = parse_cslab3(img_path.read_bytes(), item["suite"], None)
        require(parsed["physical_bytes"] == item["physical_bytes"], "physical mismatch")
        require(parsed["raw_bytes"] == item["raw_bytes"], "raw mismatch")
        require(parsed["groups"] == item["groups"], "groups mismatch")
        require(parsed["chunks"] == item["chunks"], "chunks mismatch")
        require(parsed["file_sha256"] == item["file_sha256"], "file sha mismatch")
        require(parsed["logical_sha256"] == item["logical_sha256"], "logical sha mismatch")
        verified += 1
    require(verified >= 18, f"expected >= 18 retained A2.4d images, got {verified}")
    return {"a24d_verified_images": verified, "matrix_rows": len(report["matrix"])}


def audit_comp002_output(output_dir: Path) -> dict:
    report = json.loads((output_dir / "comp002-results.json").read_text(encoding="utf-8"))
    require(report["phase"] == "REPO_COMP_002_DICT_AGING_HOLDOUT", "comp002 phase")
    retained_dir = output_dir / "retained-dict-images"
    verified = 0
    for item in report["retained_files"]:
        img_path = retained_dir / item["image_file"]
        dict_bytes = (retained_dir / item["dict_file"]).read_bytes() if item["dict_file"] else None
        parsed = parse_cslab3(img_path.read_bytes(), item["suite"], dict_bytes)
        require(parsed["physical_bytes"] == item["physical_bytes"], "physical mismatch")
        require(parsed["raw_bytes"] == item["raw_bytes"], "raw mismatch")
        require(parsed["chunks"] == item["chunks"], "chunks mismatch")
        require(parsed["dict_id"] == item["dict_id"], "dict_id mismatch")
        require(parsed["file_sha256"] == item["file_sha256"], "file sha mismatch")
        require(parsed["logical_sha256"] == item["logical_sha256"], "logical sha mismatch")
        verified += 1
    require(verified >= 8, f"expected >= 8 retained COMP-002 images, got {verified}")
    return {"comp002_verified_images": verified, "holdout_rows": len(report["holdout"])}


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("a24d", "comp002"):
        print("Usage: audit_a24d_comp002.py a24d|comp002 <output_dir>", file=sys.stderr)
        return 2
    mode, target = sys.argv[1], Path(sys.argv[2])
    summary = audit_a24d_output(target) if mode == "a24d" else audit_comp002_output(target)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
