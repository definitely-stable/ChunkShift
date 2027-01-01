"""Negative controls for REPO-INGEST-004's independent identity and cost ledger."""

from hashlib import sha256
import unittest

from v1_ingest_contention import CELLS, audit


def sample(n, overlap):
    suffix = {0: 8, 50: 4, 100: 0}[overlap]
    indices = list(range(8))
    for writer in range(1, n):
        indices.extend(range(8 * writer + 8 - suffix, 8 * writer + 8))
    digest = sha256(b"".join(sha256(bytes([i]) * 4096).digest() for i in indices))
    visible = n if suffix else 1
    filtered = n - 1 if suffix == 4 else 0
    return dict(writers=n, overlap=overlap, changes=visible, visible=visible, locations=len(indices),
                logicalSha256=digest.hexdigest(), files=n + filtered, copies=4 * filtered, rebases=n - 1,
                incoming=n * 33416, installed=n * 33416 + filtered * 16792,
                retained=33416 + (n - 1) * {0: 0, 4: 16792, 8: 33416}[suffix],
                stagedRefs=n + visible - 1, elapsedUs=1, cpuUs=1, replayUs=1, peak=1, allocated=1)


class IngestLedgerTests(unittest.TestCase):
    def test_cells_and_metrics_are_bound(self):
        rows = [sample(*cell) for cell in CELLS]
        audit(rows)
        with self.assertRaises(ValueError):
            audit(rows[:-1])
        for key in ("changes", "visible", "locations", "files", "copies", "incoming", "installed", "retained"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit([*rows[:-2], {**rows[-2], key: rows[-2][key] + 1}, rows[-1]])
        for key, bad in (("logicalSha256", "0" * 64), ("elapsedUs", float("nan")), ("rebases", 2),
                         ("rebases", 7), ("stagedRefs", 3), ("allocated", 0), ("peak", -1)):
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                audit([*rows[:-1], {**rows[-1], key: bad}])

    def test_each_extra_partial_rebase_installs_an_extra_pack(self):
        rows = [sample(*cell) for cell in CELLS]
        row = rows[-2]
        row.update(rebases=6, stagedRefs=11)
        with self.assertRaises(ValueError):
            audit(rows)
        row.update(copies=24, files=10, installed=row["incoming"] + 6 * 16792)
        audit(rows)


if __name__ == "__main__":
    unittest.main()
