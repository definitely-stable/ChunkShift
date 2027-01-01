"""Offline cross-checks for the fresh-process protocol and oracle."""
from collections import Counter
import copy
from io import StringIO
from types import SimpleNamespace
import unittest

import cold_audit as cold
from run import exchange


def sample(cap):
    baseline = cold.archived()["lanes"]["seaweedfs"]["rows"]
    calls = 2 if cap == cold.LIMIT else 15
    values = [cap, 917535, 12, 12, 0, 2, 2, calls, 917535, 454761, 462774, 0, 2, 1, 1]
    rows = {"runtime": baseline["runtime"]}
    for name, items in (("cold", [0, 7, 2, 3794, 1470, 1]), ("warm", [7, 0, 2, 256, 0, 1]),
                        ("first", values), ("repeat", values),
                        ("seeded", [cap, 917535, 12, 12, 12, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1])):
        cold.parse_row(rows, [name, *map(str, items)])
    grants = dict(immutable_gets=7 + 2 * calls, ref_gets=4, pack_gets=2 * calls)
    return rows, grants, baseline


class ColdTests(unittest.TestCase):
    def test_control_and_reject_counter_drift(self):
        for cap in cold.CAPS.values():
            rows, grants, baseline = sample(cap)
            cold.audit(rows, grants, baseline, cap)
            for phase, key in (("cold", "hits"), ("cold", "index_bytes"), ("cold", "downloaded_bytes"),
                               ("warm", "downloads"), ("warm", "ref_gets"), ("first", "short_span"),
                               ("first", "requests"), ("repeat", "long_span"), ("repeat", "received_bytes"),
                               ("seeded", "input_hits"), ("seeded", "requests"), ("seeded", "received_bytes")):
                bad = copy.deepcopy(rows)
                bad[phase][key] += 1
                with self.subTest(cap=cap, phase=phase, key=key), self.assertRaises(ValueError):
                    cold.audit(bad, grants, baseline, cap)
            with self.assertRaises(ValueError):
                cold.audit(rows, {**grants, "pack_gets": grants["pack_gets"] + 1}, baseline, cap)

    def test_reader_commands_are_get_only_and_publisher_cannot_send_early_or_extra_fields(self):
        session = SimpleNamespace(origin="http://127.0.0.1:1234/b/")
        for reader, command in ((True, "C\tref-main.head"), (True, "U\tref-main.head\tinvalid"),
                                (True, "G\t../bad"), (True, "G\tref-main.head\textra"),
                                (False, "H\tmain\t2\t" + "a" * 64),
                                (False, "H\tmain\t2\t" + "a" * 64 + "\textra")):
            proc = SimpleNamespace(stdin=StringIO(), stdout=StringIO(command + "\n"))
            with self.subTest(command=command), self.assertRaises(ValueError):
                exchange(proc, session, dict(rows={}, grants=Counter()),
                         handoff=["main\t2\t" + "b" * 64] if reader else [], reader=reader)

    def test_missing_or_unexpected_bytes_fail(self):
        import tempfile
        from pathlib import Path
        rows, _, _ = sample(cold.SMALL)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            cache = work / "metadata"
            cache.mkdir()
            (cache / ".chunkshift-metadata-v1").touch()
            for name, length in (("a.gic", 320), ("a.gix", 544), ("b.gix", 606), ("b.gen", 192),
                                 ("b.root", 408), ("a.csm", 646), ("b.csm", 822)):
                (cache / name).write_bytes(bytes(length))
            data = cold.payloads()[1]
            for name in cold.OUTPUTS:
                (work / (name + ".bin")).write_bytes(data)
            cold.files(work, rows)
            (work / "repeat.bin").write_bytes(data[:-1])
            with self.assertRaises(ValueError):
                cold.files(work, rows)
            (work / "repeat.bin").write_bytes(data)
            (cache / "hidden.pack").touch()
            with self.assertRaises(ValueError):
                cold.files(work, rows)


if __name__ == "__main__":
    unittest.main()
