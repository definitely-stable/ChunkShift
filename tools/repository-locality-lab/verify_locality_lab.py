#!/usr/bin/env python3
"""
Independent stdlib-only verifier for REPO-LOC-001 (#146):
1. Independently parses and verifies real provisional P0 .cspack0 files produced
   by ChunkShift.Repository.LocalityLab (header/footer/trailer magic, CRC32C,
   strictly sorted hash index, frame CRC32C, SHA-256 PackDigest, and SHA-256
   logical ChunkId for sha256-v1 packs).
2. Independently recomputes and audits all scorecard metrics, remote cost
   projections, cross-suite FastCDC parity (BLAKE3 vs SHA-256), compression
   interaction verification flags, and GC reachability invariant positive +
   negative mutation control results.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import pathlib
import struct
import sys
from typing import Any

# Independent Castagnoli CRC32C table (polynomial 0x82F63B78).
def _make_crc32c_table() -> list[int]:
    table: list[int] = []
    for i in range(256):
        crc = i
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x82F63B78
            else:
                crc >>= 1
        table.append(crc)
    return table


_CRC32C_TABLE = _make_crc32c_table()


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    table = _CRC32C_TABLE
    for b in data:
        crc = table[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def verify_p0_pack_file(path: pathlib.Path) -> dict[str, Any]:
    raw = path.read_bytes()
    physical = len(raw)
    if physical < 236:
        raise ValueError(f"{path.name}: file too small ({physical} < 236)")

    trailer = raw[physical - 40 : physical]
    if trailer[:8] != b"CSRAWTR0":
        raise ValueError(f"{path.name}: invalid trailer magic")
    footer_off, footer_len, t_ver, t_flags, t_phys, t_crc, t_res = struct.unpack_from("<QIHHQII", trailer, 8)
    if footer_off != physical - 104 or footer_len != 64:
        raise ValueError(f"{path.name}: invalid footer extent in trailer")
    if t_ver != 1 or t_flags != 0 or t_res != 0:
        raise ValueError(f"{path.name}: invalid trailer version/flags")
    if t_phys != physical:
        raise ValueError(f"{path.name}: trailer physical length mismatch")
    if crc32c(trailer[:32]) != t_crc:
        raise ValueError(f"{path.name}: trailer CRC32C mismatch")

    footer = raw[physical - 104 : physical - 40]
    if footer[:8] != b"CSRAWFT0":
        raise ValueError(f"{path.name}: invalid footer magic")
    frame_count, f_flags, payload_len, dir_off, dir_len, hash_off, hash_len, f_res = struct.unpack_from("<IIQQQQQQ", footer, 8)
    if f_flags != 0 or f_res != 0 or frame_count == 0:
        raise ValueError(f"{path.name}: invalid footer flags or zero frames")
    if dir_len != frame_count * 32 or hash_len != frame_count * 36:
        raise ValueError(f"{path.name}: non-canonical directory/hash lengths")
    if dir_off != 64 + payload_len or hash_off != dir_off + dir_len or hash_off + hash_len != physical - 104:
        raise ValueError(f"{path.name}: footer sections not canonical and contiguous")

    header = raw[:64]
    if header[:8] != b"CSRAWPK0":
        raise ValueError(f"{path.name}: invalid header magic")
    h_ver, h_size, suite_code, h_flags = struct.unpack_from("<HHHH", header, 8)
    if h_ver != 1 or h_size != 64 or h_flags != 0 or header[48:64] != b"\x00" * 16:
        raise ValueError(f"{path.name}: invalid header version/size/flags")
    if suite_code not in (1, 2):
        raise ValueError(f"{path.name}: unknown hash suite code {suite_code}")
    suite_name = "blake3-256-v1" if suite_code == 1 else "sha256-v1"
    pack_id_hex = header[16:48].hex()

    # Verify FrameDirectory
    frames: list[tuple[int, int, int]] = []
    expected_off = 64
    for i in range(frame_count):
        off, raw_len, stored_len, f_crc, enc, f_ent_flags = struct.unpack_from("<QQQIHH", raw, dir_off + i * 32)
        if off != expected_off or raw_len != stored_len or enc != 0 or f_ent_flags != 0:
            raise ValueError(f"{path.name}: invalid directory entry {i}")
        payload = raw[off : off + raw_len]
        if crc32c(payload) != f_crc:
            raise ValueError(f"{path.name}: frame {i} CRC32C mismatch")
        frames.append((off, raw_len, f_crc))
        expected_off += raw_len
    if expected_off != dir_off:
        raise ValueError(f"{path.name}: frames do not cover payload exactly")

    # Verify strictly sorted HashIndex + bijection + SHA-256 ChunkId when suite == sha256-v1
    prev_key = None
    seen_ordinals: set[int] = set()
    for i in range(frame_count):
        entry_off = hash_off + i * 36
        key_bytes = raw[entry_off : entry_off + 32]
        (ordinal,) = struct.unpack_from("<I", raw, entry_off + 32)
        if prev_key is not None and prev_key >= key_bytes:
            raise ValueError(f"{path.name}: hash index not strictly sorted at {i}")
        if ordinal >= frame_count or ordinal in seen_ordinals:
            raise ValueError(f"{path.name}: invalid or repeated frame ordinal {ordinal}")
        seen_ordinals.add(ordinal)
        prev_key = key_bytes

        if suite_code == 2:
            off, raw_len, _ = frames[ordinal]
            observed_sha = hashlib.sha256(raw[off : off + raw_len]).digest()
            if observed_sha != key_bytes:
                raise ValueError(f"{path.name}: SHA-256 ChunkId mismatch at frame {ordinal}")

    pack_digest_hex = hashlib.sha256(raw).hexdigest()
    return {
        "file": path.name,
        "suite": suite_name,
        "packId": pack_id_hex,
        "packDigest": pack_digest_hex,
        "physicalBytes": physical,
        "frameCount": frame_count,
    }


def _approx_eq(a: float, b: float, tol: float = 1e-5) -> bool:
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def audit_evidence_dir(evidence_dir: pathlib.Path, retained_packs_dir: pathlib.Path | None = None) -> dict[str, Any]:
    metadata = json.loads((evidence_dir / "metadata.json").read_text(encoding="utf-8"))
    scorecard = json.loads((evidence_dir / "scorecard.json").read_text(encoding="utf-8"))
    comp = json.loads((evidence_dir / "compression-interaction.json").read_text(encoding="utf-8"))
    gc_reports = json.loads((evidence_dir / "gc-invariants.json").read_text(encoding="utf-8"))

    profiles = {p["ProfileId"]: p for p in metadata["remoteCostProfiles"]}
    primary_matrix = scorecard["primaryMatrix"]
    if not primary_matrix:
        raise ValueError("Empty primaryMatrix in scorecard.json")

    audited_rows = 0
    # Cross-suite FastCDC structural parity map: (workloadId, policy) -> {suite: summary}
    parity_groups: dict[tuple[str, str], dict[str, Any]] = {}

    for row in primary_matrix:
        audited_rows += 1
        wl = row["WorkloadId"]
        suite = row["HashSuite"]
        pol = row["Policy"]
        parity_groups.setdefault((wl, pol), {})[suite] = row

        # Invariants must all hold
        if not row["BudgetInvariantSatisfied"]:
            raise ValueError(f"{wl}/{suite}/{pol}: BudgetInvariantSatisfied is False")
        if not row["ShuffledOrderGreedyPlanIdentical"]:
            raise ValueError(f"{wl}/{suite}/{pol}: ShuffledOrderGreedyPlanIdentical is False")
        if not row["RebuiltIndexExactParity"]:
            raise ValueError(f"{wl}/{suite}/{pol}: RebuiltIndexExactParity is False")
        bench = row.get("LocalRestoreBenchmark")
        if not bench or not bench["ExactDigestMatch"]:
            raise ValueError(f"{wl}/{suite}/{pol}: LocalRestoreBenchmark ExactDigestMatch failed")

        # Recompute ratios
        expected_logical_dedup = row["TotalLogicalBytesAcrossVersions"] / row["UniqueLogicalBytes"]
        expected_phys_dedup = row["TotalLogicalBytesAcrossVersions"] / row["FinalActivePhysicalPackBytes"]
        expected_extra_pct = (row["FinalExtraPhysicalBytes"] / row["UniqueLogicalBytes"]) * 100.0
        expected_alt_idx_pct = (row["AlternateIndexBytes"] / row["PrimaryIndexBytes"]) * 100.0

        if not _approx_eq(row["LogicalDedupRatio"], expected_logical_dedup):
            raise ValueError(f"{wl}/{suite}/{pol}: LogicalDedupRatio mismatch")
        if not _approx_eq(row["PhysicalDedupRatio"], expected_phys_dedup):
            raise ValueError(f"{wl}/{suite}/{pol}: PhysicalDedupRatio mismatch")
        if not _approx_eq(row["FinalExtraPhysicalPct"], expected_extra_pct):
            raise ValueError(f"{wl}/{suite}/{pol}: FinalExtraPhysicalPct mismatch")
        if not _approx_eq(row["AlternateIndexOverheadPct"], expected_alt_idx_pct):
            raise ValueError(f"{wl}/{suite}/{pol}: AlternateIndexOverheadPct mismatch")

        if pol == "StrictDedupA":
            if row["FinalExtraPhysicalBytes"] != 0 or row["AlternateIndexBytes"] != 0 or row["MaxCopiesPerChunk"] > 1:
                raise ValueError(f"{wl}/{suite}/StrictDedupA: non-zero alternates or extra bytes")

        # Audit remote projections on final version
        final_pt = row["VersionTrajectory"][-1]
        for proj in final_pt["RemoteProjections"]:
            prof = profiles[proj["ProfileId"]]
            reqs = proj["TotalRequests"]
            fetched = proj["FetchedBytes"]
            waves = 0 if reqs == 0 else math.ceil(reqs / prof["MaxConcurrentRequests"])
            expected_time = waves * prof["RequestTtfbMs"] + (fetched / (prof["BandwidthMBps"] * 1024 * 1024)) * 1000.0
            expected_cost = (reqs / 1000.0) * prof["CostPer1kGetRequestsUsd"]
            if not _approx_eq(proj["ProjectedTotalFetchTimeMs"], expected_time, tol=1e-4):
                raise ValueError(f"{wl}/{suite}/{pol}/{proj['ProfileId']}: ProjectedTotalFetchTimeMs mismatch")
            if not _approx_eq(proj["ProjectedRequestCostUsd"], expected_cost, tol=1e-5):
                raise ValueError(f"{wl}/{suite}/{pol}/{proj['ProfileId']}: ProjectedRequestCostUsd mismatch")

    # Verify BLAKE3 vs SHA-256 structural parity (FastCDC cuts are hash-suite independent!)
    for (wl, pol), suite_map in parity_groups.items():
        if "blake3-256-v1" in suite_map and "sha256-v1" in suite_map:
            b3 = suite_map["blake3-256-v1"]
            s256 = suite_map["sha256-v1"]
            if b3["UniqueLogicalChunks"] != s256["UniqueLogicalChunks"]:
                raise ValueError(f"{wl}/{pol}: BLAKE3 vs SHA-256 UniqueLogicalChunks mismatch")
            if b3["UniqueLogicalBytes"] != s256["UniqueLogicalBytes"]:
                raise ValueError(f"{wl}/{pol}: BLAKE3 vs SHA-256 UniqueLogicalBytes mismatch")

    # Audit compression interaction verification flags
    for cmp_row in comp["Comparisons"]:
        if not cmp_row["AllChunksVerifiedViaZstdAndChunkId"]:
            raise ValueError(f"Compression interaction chunk verification failed: {cmp_row['WorkloadId']}/{cmp_row['Strategy']}")

    # Audit GC reachability invariants (positive + negative mutation controls)
    gc_suites_checked = 0
    for suite_name, rep in gc_reports.items():
        gc_suites_checked += 1
        if not rep["AllPassed"]:
            raise ValueError(f"GC invariant suite failed for {suite_name}")
        if rep["PositiveCasesPassed"] < 7 or rep["NegativeControlsCaught"] < 2:
            raise ValueError(f"GC invariant suite incomplete for {suite_name}")

    # Independently verify retained real P0 packs if provided
    verified_packs: list[dict[str, Any]] = []
    if retained_packs_dir is not None and retained_packs_dir.exists():
        for pack_file in sorted(retained_packs_dir.rglob("*.cspack0")):
            verified_packs.append(verify_p0_pack_file(pack_file))
        if not verified_packs:
            raise ValueError(f"No .cspack0 files found under {retained_packs_dir}")

    return {
        "status": "PASS",
        "auditedPolicyRows": audited_rows,
        "compressionComparisonsChecked": len(comp["Comparisons"]),
        "gcSuitesChecked": gc_suites_checked,
        "p0PacksIndependentlyVerified": len(verified_packs),
        "verifiedPacks": verified_packs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Independent verifier for REPO-LOC-001 (#146)")
    parser.add_argument("--evidence-dir", required=True, type=pathlib.Path)
    parser.add_argument("--retained-packs-dir", required=False, type=pathlib.Path)
    args = parser.parse_args()

    result = audit_evidence_dir(args.evidence_dir, args.retained_packs_dir)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
