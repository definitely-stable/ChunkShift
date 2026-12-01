"""Fail-closed A0 ledger checks. Synthetic fixtures, not compression evidence."""
import copy
import unittest

from compression_a0 import validate


class CompressionA0LedgerTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"bytes": 200, "sha256": "a" * 64}
        base = dict(lane="C0", verdict="pass", suite="sha256",
                    source_sha256=self.spec["sha256"], restore_sha256=self.spec["sha256"],
                    logical_bytes=200, logical_occurrences=2, unique_frames=2,
                    unique_payload_bytes=200, pack_count=1, raw_pack_bytes=504,
                    actual_payload_bytes=200, modeled_metadata_bytes=304, modeled_total_bytes=504)
        self.rows = [base]
        for lane in ("C1", "C2", "C3"):
            groups = ([dict(offset=0, stored=50, raw=100, compressed=True, chunks=1),
                       dict(offset=50, stored=100, raw=100, compressed=False, chunks=1)]
                      if lane == "C1" else
                      [dict(offset=0, stored=150, raw=200, compressed=True, chunks=2)])
            self.rows.append(dict(base, lane=lane, groups=groups, group_count=len(groups),
                                  raw_groups=int(lane == "C1"), group_bound=1048576 if lane == "C3" else 262144,
                                  actual_payload_bytes=150, modeled_metadata_bytes=304 + 24 * len(groups),
                                  modeled_total_bytes=454 + 24 * len(groups),
                                  cold_fetched_bytes=150 if lane == "C1" else 300,
                                  cold_decoded_bytes=200 if lane == "C1" else 400,
                                  sequential_fetched_bytes=150, sequential_decoded_bytes=200))

    def test_valid(self):
        validate(self.rows, self.spec, "sha256")

    def test_missing_lane(self):
        with self.assertRaises(ValueError):
            validate(self.rows[:-1], self.spec, "sha256")

    def test_wrong_restore(self):
        self.rows[2]["restore_sha256"] = "b" * 64
        with self.assertRaises(ValueError):
            validate(self.rows, self.spec, "sha256")

    def test_group_geometry(self):
        for field, value in (("offset", 1), ("raw", 262145), ("stored", 101), ("chunks", 2),
                             ("compressed", False)):
            with self.subTest(field=field):
                rows = copy.deepcopy(self.rows)
                rows[1]["groups"][0][field] = value
                with self.assertRaises(ValueError):
                    validate(rows, self.spec, "sha256")

    def test_modeled_metadata_not_optional(self):
        self.rows[3]["modeled_metadata_bytes"] -= 24
        self.rows[3]["modeled_total_bytes"] -= 24
        with self.assertRaises(ValueError):
            validate(self.rows, self.spec, "sha256")


if __name__ == "__main__":
    unittest.main()
