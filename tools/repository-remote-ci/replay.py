"""Replay REPO-REMOTE-005..008 and REPO-REMOTE-011 from the checkout using only the Linux stdlib.

Run with python3.14 -I -S -B tools/repository-remote-ci/replay.py.
This verifies recorded observations. It never starts servers or signs requests.
"""

from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import unittest


def offline(event, _):
    if event.startswith("socket.") or event in ("subprocess.Popen", "os.system", "os.exec"):
        raise RuntimeError("live operation in offline replay")


if __name__ == "__main__":
    sys.addaudithook(offline)

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "docs/research/results"
LAB = ROOT / "tools/repository-remote-lab"
MODEL = ROOT / "tools/repository-cost-model"
sys.path[:0] = [str(LAB), str(MODEL), str(ROOT / "tools/repository-remote-range-lab")]
import audit
import cold_audit
import costs
import scope


# The two excluded attempts are evidence too. Keep them distinct from
# the approved rows. The calculator separately pins the 004 TCP capture.
PINS = {
    ("local-s3", 2): (5, "628960b2f482e3cc3b143f497da5acfb3c616864a56070ab9d18425a6c54fc0b"),
    ("local-commit", 2): (6, "c6f8a2d4bcfc3c526bd3502294b46951f4687ef27ca10418b15a4bfd08930726"),
    ("cold-readers", 3): (7, "9b3208ab06fce1ad89bf2e380130e6fe7bf1076ae5793c5f3cc68b1f9d7f5ed9"),
    "local-s3": (5, "0586c5d092b1bb6f83cc7f59414bbf908bf308570fcc647f7a8a32165d7e2e46"),
    "pilot-64k": (6, "aff8f7b3ccf80eed0085efde3f4be9b4b6e18e9ce87b7ff5ae80f63d169844b5"),
    "local-commit": (6, "b2940eb83ab07b191df6c05e6b29671aa2ac60eb33739364c5afaef240d1f606"),
    "cache-path-rejection": (7, "438454f6e6d14e5bc6dc3fac68a623c64306857f44b3936c54a9db5da2306b92"),
    "cold-readers": (7, "f1ad984d41cd50ff728a195a1fd810065ceaf1539c8b509c04c798221a7d5750"),
    ("cold-readers", 2): (7, "b16366a79e089edad9a505734dc6862ff1455be61e709d528f56008d8f34b0c4"),
    ("receipt-range", 2): (11, "67a2359ffcc25164cc0783b0faa9ba7c1364d3bacc1aab4222087cd254ec0556"),
    "receipt-range": (11, "58cbaa48e1e00a307aa50d1c86c1c73cff1c8c6a0d8bca58aecbd02da3b52bfe"),
    "costs": (8, "440b6b9e234665ef65823ebdaf152e224c8027cdfb78723fac1e2d4b6b1390dd"),
}


def require(condition, label):
    if not condition:
        raise ValueError(label)


def load(name, revision=1):
    number, digest = PINS[name if revision == 1 else (name, revision)]
    experiment = f"REPO-REMOTE-{number:03}"
    source = RESULTS / "data" / f"{experiment}-20270101-{revision:03}" / f"{name}.json"
    evidence = RESULTS / f"{experiment}-EVIDENCE-20270101-{revision:03}.md"
    with source.open("rb") as stream:
        raw = stream.read(1 << 20)
        require(not stream.read(1) and sha256(raw).hexdigest() == digest, f"capture pin for {name}")
    require(digest in evidence.read_text(encoding="utf-8"), f"missing evidence digest for {name}")
    if number in (6, 7, 11):
        audit.redacted(raw.decode("utf-8"))
    return json.loads(raw)


def service(name, lane):
    """Cross-check the status and byte ledgers without trusting the pass flags."""
    seaweed = name == "seaweedfs"
    setup = int(seaweed)
    require(lane["requests"] == 86 + setup and lane["setup_requests"] == setup, "request count")
    require(lane["same_bytes_reuse_etag"] is True and lane["loopback_listeners"] > 0, "ABA and scope")
    samples = dict(lane["samples"])
    errors = {400: "InvalidArgument", 403: "AccessDenied", 404: "NoSuchKey",
              412: "PreconditionFailed", 416: "InvalidRange"}

    def expect(label, status, size=0):
        response, code, count = samples.pop(label)
        require(response == status and code == errors.get(status), f"status for {label}")
        require(type(count) is int and (count == size if status < 400 else count > 0), f"size for {label}")

    checks = {"pack-create", "anonymous-denied", "immutable-create-only", "pack-unchanged",
              "missing-still-absent", "ref-update", "stale-ref-read", "stale-ref-write", "aba-control"}
    for label in ("pack-create", "ref-create", "ref-cas", "ref-repeat-bytes"):
        expect(label, 200)
    for label in ("ref-fresh", "ref-reread", "ref-repeat-read"):
        expect(label, 200, 6)
    for label in ("pack-duplicate", "ref-stale", "ref-stale-cas"):
        expect(label, 412)
    expect("pack-full", 200, 8193)
    expect("anonymous", 403 if seaweed else 400)
    expect("missing-cas", 404 if seaweed else 412)
    expect("missing-read", 404)

    headers = lane["range_headers"]
    tag = headers["signed-range"]["ETag"]
    require(re.fullmatch(r'"[!#-~]+"', tag), "quoted strong validator")
    expected = {"Content-Length": "4097", "Content-Range": "bytes 7-4103/8193", "ETag": tag}
    require(headers == {"signed-range": expected, "presigned-range": expected}, "range framing")
    for mode in ("signed", "presigned"):
        for suffix, status in (("range", 206), ("stale", 412), ("outside", 416)):
            label = mode + "-" + suffix
            checks.add(label)
            expect(label, status, 4097)

    require(set(lane["winners"]) == {"new", "cas"}, "race families")
    for kind, winners in lane["winners"].items():
        require(len(winners) == 6, "race count")
        for index, winner in enumerate(winners):
            require(type(winner) is int and winner in (0, 1), "winner index")
            label = f"{kind}-{index}"
            checks.add(label)
            if kind == "cas":
                expect(label + "-seed", 200)
                checks.add(label + "-seed")
            expect(f"{label}-writer{winner}", 200)
            expect(f"{label}-writer{1 - winner}", 412)
            expect(label + "-stale", 412)
            for read in ("-read", "-reread"):
                expect(label + read, 200, len(f"winner-{label}-{winner}"))

    require(not samples and len(checks) == 33 and set(lane["checks"]) == checks, "coverage")
    require(lane["passed"] is True and all(v is True for v in lane["checks"].values()), "verdict")
    require(sum(size for status, _, size in lane["samples"].values() if status < 400) == 16741,
            "successful response bodies")


def encoded(data):
    return (json.dumps(data, sort_keys=True, indent=2) + "\n").encode("utf-8")


class Captures(unittest.TestCase):
    def test_005_fixture_and_both_transport_traces(self):
        record = load("local-s3")
        self.assertEqual(record["run_id"], "REPO-REMOTE-005/RUN-20270101-001-4ec663f-linux-x64")
        self.assertIs(record["dirty_tree"], False)
        data = b"".join(sha256(f"local-{i}".encode("ascii")).digest() for i in range(257))[:8193]
        self.assertEqual(record["workload"]["fixture_sha256"], sha256(data).hexdigest())
        self.assertEqual(record["workload"]["fixture_bytes"], len(data))
        self.assertEqual(record["workload"]["pair_trials_per_condition"], 6)
        self.assertEqual(set(record["lanes"]), set(audit.LANES))
        for name, lane in record["lanes"].items():
            service(name, lane)

    def test_005_detect_inconsistent_ranges_and_races_even_with_passing_flags(self):
        lane = load("local-s3")["lanes"]["seaweedfs"]
        for field in ("duplicate", "wrong-winner", "framing", "stale", "missing-check"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                bad = deepcopy(lane)
                if field == "duplicate":
                    bad["samples"]["cas-0-writer1"] = [200, None, 0]
                elif field == "wrong-winner":
                    bad["winners"]["new"][1] ^= 1
                elif field == "framing":
                    bad["range_headers"]["presigned-range"]["Content-Length"] = "4096"
                elif field == "stale":
                    bad["samples"]["signed-stale"] = [206, None, 4097]
                else:
                    del bad["checks"]["ref-update"]
                service("seaweedfs", bad)

    def test_updated_providers_and_bound_reader_control(self):
        providers = load("local-s3", 2)
        original = load("local-s3")
        self.assertEqual(providers["workload"], original["workload"])
        self.assertIs(providers["dirty_tree"], False)
        self.assertEqual(providers["environment"]["ws"], "8.23.4")
        self.assertEqual(set(providers["lanes"]), set(audit.LANES))
        previous = load("local-commit")
        current = load("local-commit", 2)
        cold = load("cold-readers", 3)
        audit.decision(current)
        cold_audit.decision(cold)
        self.assertEqual(cold["control_sha256"], PINS["local-commit", 2][1])
        for name, lane in providers["lanes"].items():
            service(name, lane)
            self.assertEqual(lane["range_headers"], original["lanes"][name]["range_headers"])
            audit.compare({**previous["lanes"], name: current["lanes"][name]})
            self.assertEqual(current["lanes"][name]["grants"], previous["lanes"][name]["grants"])
        for record in (current, cold):
            self.assertEqual(record["providers_sha256"], providers["definition_sha256"])
            for key, value in providers["environment"].items():
                self.assertEqual(record["environment"][key], value)

    def test_cold_capture_cannot_borrow_a_different_control(self):
        for revision, invalid in ((1, cold_audit.CONTROL_SHA), (3, cold_audit.ORIGINAL_SHA),
                                  (3, "0" * 64)):
            with self.subTest(revision=revision, control=invalid), self.assertRaises(ValueError):
                cold_audit.decision(dict(load("cold-readers", revision), control_sha256=invalid))
        cold = load("cold-readers", 3)
        cold["environment"]["ws"] = "8.23.1"
        with self.assertRaises(ValueError):
            cold_audit.decision(cold)

    def test_006_pilot_retains_original_payload_and_is_excluded(self):
        pilot = load("pilot-64k")
        self.assertIs(pilot["dirty_tree"], True)
        self.assertIs(pilot["development_only"], True)
        self.assertEqual(pilot["workload"]["request_bytes"], 65536)
        with self.assertRaises(ValueError):
            audit.decision(pilot)
        registration = pilot.pop("registration")
        self.assertEqual(len(registration["source_files_sha256"]), 10)
        pilot.pop("development_only")
        pilot.update(run_id=None, definition_sha256=registration["collected_definition_sha256"])
        self.assertEqual(sha256(encoded(pilot)).hexdigest(), registration["collected_payload_sha256"])

    def test_006_publisher_and_007_isolated_readers(self):
        committed = load("local-commit")
        cold = load("cold-readers")
        audit.decision(committed)
        cold_audit.decision(cold)
        providers = load("local-s3")
        for record in (committed, cold):
            self.assertEqual(record["providers_sha256"], providers["definition_sha256"])
            for key, value in providers["environment"].items():
                self.assertEqual(record["environment"][key], value)
        cold["lanes"]["miniflare"]["readers"]["split"]["rows"]["seeded"]["requests"] = 1
        with self.assertRaises(ValueError):
            cold_audit.decision(cold)

    def test_007_full_admission_after_scope_and_011_scoped_receipt(self):
        providers = load("local-s3")
        original = load("cold-readers")
        again = load("cold-readers", 2)
        scoped = load("receipt-range")
        cold_audit.decision(again)
        scope.decision(scoped)
        for record in (again, scoped):
            self.assertEqual(record["providers_sha256"], providers["definition_sha256"])
            for key, value in providers["environment"].items():
                if key != "cpus":  # CPU affinity differed on the two reruns.
                    self.assertEqual(record["environment"][key], value)

        def stable(trial):
            variable = {"elapsed_us", "first_write_us", "peak", "overlap_mask"}
            return trial["grants"], {
                k: {n: v for n, v in observed.items() if n not in variable}
                for k, observed in trial["rows"].items()
            }

        for name in audit.LANES:
            before, after = original["lanes"][name], again["lanes"][name]
            self.assertEqual(stable(before["control"]), stable(after["control"]))
            for case in cold_audit.CAPS:
                self.assertEqual(stable(before["readers"][case]), stable(after["readers"][case]))

    def test_011_replay_after_provider_update(self):
        providers = load("local-s3", 2)
        original = load("receipt-range")
        updated = load("receipt-range", 2)
        scope.decision(updated)
        self.assertEqual(updated["providers_sha256"], providers["definition_sha256"])
        for key, value in providers["environment"].items():
            if key != "cpus":  # Same host, two different two-CPU sets.
                self.assertEqual(updated["environment"][key], value)

        def stable(lane):
            return lane["grants"], {
                k: {n: v for n, v in row.items() if n != "elapsed_us"}
                for k, row in lane["rows"].items()
            }

        for name in audit.LANES:
            self.assertEqual(stable(original["lanes"][name]), stable(updated["lanes"][name]))

    def test_007_failed_reader_is_excluded_and_never_used_a_grant(self):
        rejected = load("cache-path-rejection")
        self.assertIs(rejected["passed"], False)
        with self.assertRaises(ValueError):
            cold_audit.decision(rejected)
        for name in audit.LANES:
            lane = rejected["lanes"][name]
            self.assertIs(lane["passed"], False)
            self.assertEqual(lane["processes"], 2)
            self.assertEqual(set(lane["readers"]), {"wide"})
            trial = lane["readers"]["wide"]
            self.assertEqual(trial["grants"], {})
            self.assertEqual(trial["failure"], {"category": 8, "phase": "startup", "status": 0})
            self.assertEqual(set(trial["rows"]), {"runtime"})
        audit.compare({name: row["control"] for name, row in rejected["lanes"].items()})

    def test_008_recalculate_all_costs_and_cross_check_exact_rational_units(self):
        capture = load("costs")
        self.assertEqual(sha256(encoded(costs.calculate())).hexdigest(), PINS["costs"][1])
        for family, cases in (("tcp", 12), ("providers", 9)):
            self.assertEqual(len(capture[family]), cases)
            for name, row in capture[family].items():
                with self.subTest(case=name):
                    scale = Fraction(2**40, row["logical"])
                    self.assertEqual(row["body_ratio"], format(Fraction(row["body"], row["logical"]), ".6f"))
                    for plan, get, put, gb in (("charged", "0.40", "5.00", "0.09"),
                                               ("included", "0.36", "4.50", "0")):
                        requests = (Fraction(get) * row["gets"] + Fraction(put) * row["puts"]) / 10**6
                        response = Fraction(gb) * row["body"] / 10**9
                        self.assertEqual(row["usd_per_tib"][plan], format((requests + response) * scale, ".6f"))


def load_tests(loader, tests, _):
    # These three suites use synthetic files and mocked channels. The live
    # providers package needs external dependencies and is never imported.
    tests.addTests(loader.loadTestsFromNames(("test_commit", "test_cold", "test_costs", "test_scope")))
    return tests


if __name__ == "__main__":
    unittest.main(verbosity=2)
