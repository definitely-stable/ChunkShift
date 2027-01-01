"""Independent arithmetic and no-echo controls. No service or credentials required."""
import contextlib
import copy
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from audit import FIELDS, GRANTS, LANES, PREFIX, audit, compare, files, parse_row, payloads, redacted
import run


def sample():
    rows = {}

    def add(name, *values):
        rows[name] = dict(zip(FIELDS[name].split(), values, strict=True))

    a, b = PREFIX + 77, PREFIX + (384 << 10) + 31
    pa, pb = a + 168 + 60 * 65, b - PREFIX + 168 + 60 * 50
    one, two = pa + 7500, pa + pb + 12_500
    add("fixture", a, b, 65, 50, 64, PREFIX, pa, pb, 5000)
    add("runtime", 10, 0, 1)
    add("publish1", 6, 6, 2, 1, 0, 6, one, 1)
    add("replay1", 6, 0, 2, 0, 0, 0, one, 1)
    add("race", 6, 6, 2, 1, one, 1)
    add("advance2", 9, 9, 2, 0, 1, 6, two, 1)
    for name in ("staleWriter", "stalePin", "wrongHead"):
        add(name, 1, 1)
    add("cold1", 0, 5, 2, 7756, 1000, 1)
    add("warm1", 5, 0, 2, 256, 0, 1)
    add("delta2", 2, 5, 2, 7756, 1200, 1)
    add("warm2", 7, 0, 2, 256, 0, 1)
    add("probe1", 1, 206, 1, 1)
    add("probe2", 1, 206, 1, 1)
    add("wrongVersion", 1, 412, 0, 1)
    add("stream1", 13_003, 121_003, 15, 15, 1, 1, 1, 130_000, 0, 1, 0, 1, 1)
    add("file1", 0, a, 65, 65, 1, 1, 1, a, 0, 1, 0, 0, 1)
    add("file2", 0, b, 114, 114, 2, 2, 2, b, 0, 2, 1, 0, 1)
    add("split2", 0, b, 114, 114, 2, 2, 15, b, 0, 2, 2, 0, 1)
    add("stream2", PREFIX - 50_013, 159_734, 22, 22, 2, 2, 2, 170_000, 0, 2, 2, 1, 1)
    return rows


class RemoteCommitTests(unittest.TestCase):
    def test_require_complete_publication_cache_and_restore_counts(self):
        rows = sample()
        audit(rows, GRANTS)
        for phase, key in (("fixture", "original_pack"), ("publish1", "created"), ("replay1", "immutable_puts"),
                           ("advance2", "ref_updates"), ("race", "ref_gets"), ("staleWriter", "ref_gets"),
                           ("delta2", "hits"), ("cold1", "downloads"), ("warm2", "downloaded_bytes"),
                           ("file1", "received_bytes"), ("file2", "requests"), ("stream2", "packs"),
                           ("stream1", "proof_bytes"), ("wrongVersion", "body_bytes"),
                           ("split2", "requests"), ("split2", "first_write_us"), ("stream1", "first_write_us"),
                           ("stream1", "overlap_mask"), ("warm1", "index_bytes")):
            invalid = copy.deepcopy(rows)
            invalid[phase][key] += 1
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                audit(invalid, GRANTS)
        with self.assertRaises(ValueError):
            audit(rows, {**GRANTS, "immutable_puts": 0})

    def test_compare_independent_of_elapsed_time_and_concurrency(self):
        lanes = {lane: dict(rows=sample(), grants=GRANTS, passed=True) for lane in LANES}
        row = lanes[LANES[1]]["rows"]["stream2"]
        row.update(peak=1, overlap_mask=0, first_write_us=10, elapsed_us=1000)
        compare(lanes)
        row["received_bytes"] += 1
        with self.assertRaises(ValueError):
            compare(lanes)

    def test_reconstruct_bytes_and_detect_wrong_file_or_slice(self):
        rows = sample()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            cache = folder / "cache"
            cache.mkdir()
            for i in ("1", "2"):
                for suffix, size in (("gic", 100), ("gix", 1000), ("gen", 400), ("root", 1000), ("csm", 5000)):
                    (cache / f"{i}.{suffix}").write_bytes(bytes(size))
            (folder / "split2.bin").write_bytes(payloads()[1])
            for i, data in enumerate(payloads(), start=1):
                (folder / f"file{i}.bin").write_bytes(data)
                sample_row = rows[f"stream{i}"]
                left = sample_row["offset"]
                (folder / f"stream{i}.bin").write_bytes(data[left:left + sample_row["length"]])
            files(folder, rows)
            for path in folder.glob("*.bin"):
                original = path.read_bytes()
                path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
                with self.assertRaises(ValueError):
                    files(folder, rows)
                path.write_bytes(original)
            (cache / "1.gix").write_bytes(bytes(900))
            (cache / "1.root").write_bytes(bytes(1100))
            with self.assertRaises(ValueError):
                files(folder, rows)

    def test_reject_non_numeric_extra_and_duplicate_observations(self):
        rows = {}
        parse_row(rows, ["runtime", "10", "0", "16"])
        for fields in (["runtime", "10", "0", "16"], ["cold1", "1"], ["unknown", "1"],
                       ["probe1", "1", "2", "3", "value"], ["probe1", "1", "2", "3", "0" * 100]):
            with self.assertRaises(ValueError):
                parse_row(rows, fields)

    def test_only_fixed_object_names_and_conditional_operations(self):
        for args in (["G", "../outside"], ["C", "foo.pack"], ["U", run.REF, "*"],
                     ["U", "a" * 64 + ".pack", '"x"'], ["G", run.REF, "extra"]):
            with self.assertRaises(ValueError):
                run.signed(None, args, {})

    def test_arbitrary_provider_failures_are_never_echoed(self):
        def failure(*args, **kwargs):
            raise RuntimeError("private diagnostic")

        output = io.StringIO()
        with patch.dict("sys.modules", {"providers": SimpleNamespace(local_session=failure)}), \
                contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            lane = run.exercise("fixture", None, "")
        self.assertEqual("", output.getvalue())
        self.assertEqual({"phase": "service"}, lane["failure"])
        self.assertNotIn("private diagnostic", str(lane))

    def test_refuse_diagnostic_markers_in_retained_data(self):
        redacted("verified_bytes")
        for field in ("X-Amz-", "Credential", "ETag", "authorization", "password"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                redacted(field)


if __name__ == "__main__":
    unittest.main()
