"""Wire, retry, memory and answer invariants for the recorded loopback experiment."""

from copy import deepcopy
import json
import unittest

import v1_http as study
import v1_http_audit as review


class HttpRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = review.REPO / "docs/research/results/data/REPO-INDEX-002-20261231-006/results.json"
        cls.record = json.loads(path.read_bytes())
        cls.binary = cls.record["binariesSha256"][review.first.ASSEMBLY]
        cls.cases = dict(zip(review.planned(), cls.record["cases"], strict=True))

    def reject(self, spec, *path, value=-1):
        changed = deepcopy(self.cases[spec])
        obj = changed
        for key in path[:-1]:
            obj = obj[key]
        obj[path[-1]] = value
        with self.subTest(case=spec, path=path), self.assertRaises(ValueError):
            review.check_case(spec, changed, self.binary)

    def test_complete_replay_and_caps(self):
        review.audit(self.record)
        self.assertEqual(87, len(self.cases))
        for name, gets in (("point", [2, 3, 3]), ("adjacent", [9, 10, 3]),
                           ("scattered", [9, 10, 10]), ("dense", [65, 66, 10])):
            self.assertEqual(gets, [study.summary(self.record, 1, name, 8, 4, m)["gets"] for m in review.prior.MODES])
        pressure = study.summary(self.record, 4, "dense", 8, 4, "joined")
        self.assertEqual((2, 2), (pressure["peak"], pressure["waves"]))
        self.assertLessEqual(pressure["staging"], 32 << 20)

    def test_pins_positions_limits_and_early_ranges(self):
        spec = review.Trial("dense", 4, 8, action="measure")
        for field in ("pin", "keys", "repositorySha256", "originPeak", "originActive", "peak", "active",
                      "verified", "resident", "staging", "opens", "directoryBytes"):
            self.reject(spec, field)
        self.reject(spec, "result", "digest")
        self.reject(spec, "waves", 0, "bytes")
        self.reject(spec, "ranges", 0, "offset")
        for field in ("status", "sent", "offset", "bytes", "name", "ifMatch", "range"):
            self.reject(spec, "events", -1, field)
        events = self.cases[spec]["events"].copy()
        events[-1], events[-5] = events[-5], events[-1]
        self.reject(spec, "events", value=events)

    def test_no_hidden_replay_no_unsafe_suffix(self):
        spec = review.Trial(fault="drop-once")
        for field in ("offset", "received", "requested", "number", "status", "outcome"):
            self.reject(spec, "attempts", -1, field)
        self.reject(spec, "events", -1, "ifMatch", value=None)
        events = self.cases[spec]["events"].copy()
        events[-2:] = events[-2:][::-1]
        self.reject(spec, "events", value=events)
        # Reordering independent GETs in a wave must remain legal.
        multi = review.Trial("scattered", 4, 8, fault="drop-once")
        changed = deepcopy(self.cases[multi])
        changed["events"][2:7] = sorted(changed["events"][2:7], key=lambda x: -x["offset"] - x["bytes"])
        review.check_case(multi, changed, self.binary)
        before, after = [i for i, e in enumerate(changed["events"]) if e["offset"] + e["bytes"] ==
                         changed["directoryBytes"] + changed["ranges"][0]["bytes"]]
        changed["events"][before], changed["events"][after] = changed["events"][after], changed["events"][before]
        self.reject(multi, "events", value=changed["events"])
        before = review.Trial(fault="drop-before-headers-always", expected="disconnect")
        self.reject(before, "events", value=self.cases[before]["events"] * 2)
        self.reject(before, "attempts", value=self.cases[before]["attempts"][:-1])
        cap = review.Trial("scattered", fault="drop-each-once", expected="disconnect")
        self.assertEqual(4, sum(a["number"] > 1 for a in self.cases[cap]["attempts"]))
        self.reject(cap, "result", value={"hits": 3})

    def test_failed_controls_have_no_answer(self):
        for spec, w in self.cases.items():
            if spec.expected != "ok":
                self.assertIsNone(w["result"])
                self.reject(spec, "outcome", value="ok")
        peer = review.Trial("scattered", 2, fault="stall-peer", expected="rejected")
        self.reject(peer, "attempts", -2, "outcome", value="ok")
        self.reject(peer, "originPeak", value=1)
        suffix = review.Trial(fault="drop-then-corrupt", expected="invalid")
        self.reject(suffix, "events", -1, "fault", value="none")
        self.reject(suffix, "opens", value=0)


if __name__ == "__main__":
    unittest.main()
