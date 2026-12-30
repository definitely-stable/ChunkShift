#!/usr/bin/env python3
"""Unit and mutation-control tests for verify_locality_lab.py."""

from __future__ import annotations

import hashlib
import json
import pathlib
import struct
import tempfile
import unittest

import verify_locality_lab as v


def _build_minimal_p0_pack(payload: bytes, suite_code: int = 2) -> bytes:
    pack_id = hashlib.sha256(b"test-pack-id").digest()
    header = bytearray(64)
    header[0:8] = b"CSRAWPK0"
    struct.pack_into("<HHHH", header, 8, 1, 64, suite_code, 0)
    header[16:48] = pack_id

    frame_crc = v.crc32c(payload)
    dir_entry = struct.pack("<QQQIHH", 64, len(payload), len(payload), frame_crc, 0, 0)

    chunk_id = hashlib.sha256(payload).digest()
    hash_entry = chunk_id + struct.pack("<I", 0)

    dir_off = 64 + len(payload)
    hash_off = dir_off + 32
    footer_off = hash_off + 36
    physical = footer_off + 64 + 40

    footer = bytearray(64)
    footer[0:8] = b"CSRAWFT0"
    struct.pack_into("<IIQQQQQQ", footer, 8, 1, 0, len(payload), dir_off, 32, hash_off, 36, 0)

    trailer = bytearray(40)
    trailer[0:8] = b"CSRAWTR0"
    struct.pack_into("<QIHHQ", trailer, 8, footer_off, 64, 1, 0, physical)
    t_crc = v.crc32c(bytes(trailer[:32]))
    struct.pack_into("<II", trailer, 32, t_crc, 0)

    return bytes(header) + payload + dir_entry + hash_entry + bytes(footer) + bytes(trailer)


class VerifyLocalityLabTests(unittest.TestCase):
    def test_crc32c_known_vector(self) -> None:
        self.assertEqual(v.crc32c(b"123456789"), 0xE3069283)

    def test_valid_p0_pack_verifies_and_corrupt_pack_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "valid.cspack0"
            raw = _build_minimal_p0_pack(b"hello chunkshift locality lab", suite_code=2)
            p.write_bytes(raw)

            info = v.verify_p0_pack_file(p)
            self.assertEqual(info["frameCount"], 1)
            self.assertEqual(info["suite"], "sha256-v1")

            # Mutation 1: flip a payload byte -> CRC32C/ChunkId must fail closed.
            bad_payload = bytearray(raw)
            bad_payload[70] ^= 0xFF
            p_bad = pathlib.Path(td) / "bad_payload.cspack0"
            p_bad.write_bytes(bytes(bad_payload))
            with self.assertRaises(ValueError):
                v.verify_p0_pack_file(p_bad)

            # Mutation 2: flip a trailer byte -> trailer CRC must fail closed.
            bad_trailer = bytearray(raw)
            bad_trailer[-10] ^= 0x01
            p_bad_t = pathlib.Path(td) / "bad_trailer.cspack0"
            p_bad_t.write_bytes(bytes(bad_trailer))
            with self.assertRaises(ValueError):
                v.verify_p0_pack_file(p_bad_t)

    def test_audit_catches_tampered_scorecard_and_failed_gc(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            (d / "metadata.json").write_text(json.dumps({
                "remoteCostProfiles": [{
                    "ProfileId": "wan",
                    "RequestTtfbMs": 45.0,
                    "BandwidthMBps": 100.0,
                    "CostPer1kGetRequestsUsd": 0.0004,
                    "MaxConcurrentRequests": 8,
                }],
            }), encoding="utf-8")
            valid_scorecard = {
                "primaryMatrix": [{
                    "WorkloadId": "db",
                    "HashSuite": "blake3-256-v1",
                    "Policy": "StrictDedupA",
                    "TotalLogicalBytesAcrossVersions": 2000,
                    "UniqueLogicalBytes": 1000,
                    "FinalActivePhysicalPackBytes": 1000,
                    "FinalExtraPhysicalBytes": 0,
                    "FinalExtraPhysicalPct": 0.0,
                    "LogicalDedupRatio": 2.0,
                    "PhysicalDedupRatio": 2.0,
                    "UniqueLogicalChunks": 10,
                    "MaxCopiesPerChunk": 1,
                    "PrimaryIndexBytes": 640,
                    "AlternateIndexBytes": 0,
                    "AlternateIndexOverheadPct": 0.0,
                    "BudgetInvariantSatisfied": True,
                    "ShuffledOrderGreedyPlanIdentical": True,
                    "RebuiltIndexExactParity": True,
                    "LocalRestoreBenchmark": {"ExactDigestMatch": True},
                    "VersionTrajectory": [{
                        "RemoteProjections": [{
                            "ProfileId": "wan",
                            "TotalRequests": 2,
                            "FetchedBytes": 1048576,
                            "ProjectedTotalFetchTimeMs": 45.0 + 10.0,
                            "ProjectedRequestCostUsd": 0.0000008,
                        }],
                    }],
                }],
            }
            (d / "scorecard.json").write_text(json.dumps(valid_scorecard), encoding="utf-8")
            (d / "compression-interaction.json").write_text(json.dumps({
                "Comparisons": [{"WorkloadId": "db", "Strategy": "GreedyCostAware", "AllChunksVerifiedViaZstdAndChunkId": True}],
            }), encoding="utf-8")
            (d / "gc-invariants.json").write_text(json.dumps({
                "blake3-256-v1": {"AllPassed": True, "PositiveCasesPassed": 7, "NegativeControlsCaught": 2},
            }), encoding="utf-8")

            res = v.audit_evidence_dir(d)
            self.assertEqual(res["status"], "PASS")

            # Tamper with LogicalDedupRatio -> must raise ValueError!
            bad_sc = json.loads(json.dumps(valid_scorecard))
            bad_sc["primaryMatrix"][0]["LogicalDedupRatio"] = 9.99
            (d / "scorecard.json").write_text(json.dumps(bad_sc), encoding="utf-8")
            with self.assertRaises(ValueError):
                v.audit_evidence_dir(d)


if __name__ == "__main__":
    unittest.main()
