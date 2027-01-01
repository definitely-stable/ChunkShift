"""Known comparisons and negative controls for retained HTTP sessions."""

from copy import deepcopy
import json
import unittest

import v1_http_session as study
import v1_http_session_audit as review


class SessionRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = review.REPO / "docs/research/results/data/REPO-INDEX-002-20261231-007/results.json"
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

    def test_exact_session_records(self):
        review.audit(self.record)
        self.assertEqual(63, len(self.cases))
        self.assertEqual(48, sum(t.timed for t in self.cases))
        for t, w in self.cases.items():
            if not t.timed:
                continue
            cold, hot = (study.summary(w, flag) for flag in (False, True))
            self.assertEqual(cold["gets"] - hot["gets"], 1 if t.mode == "direct" else 2)
            self.assertEqual(cold["bytes"] - hot["bytes"], 7264 if t.mode == "direct" else 7328)
            self.assertEqual(w["connections"], hot["peak"] if t.sockets == "pool" else len(w["events"]))
            self.assertEqual(hot["connections"], 0 if t.sockets == "pool" else hot["gets"])
            if t.scenario == "dense":
                self.assertEqual((64 // t.cap, min(t.k, 16 // t.cap)), (hot["gets"], hot["peak"]))

    def test_no_idle_socket_substitution(self):
        spec = next(t for t in self.cases if t.timed and t.sockets == "pool" and t.k == 4 and t.mode == "e2")
        w = self.cases[spec]
        self.reject(spec, "originConnections", value=5)
        self.reject(spec, "samples", 1, "connections", value=1)
        self.reject(spec, "events", -1, 0, value=0)
        self.reject(spec, "events", -1, 1, value=w["events"][-2][1])
        self.reject(spec, "events", -1, 6, value=w["strings"].index(None))
        fresh = next(t for t in self.cases if t.timed and t.sockets == "fresh" and t.mode == "e2")
        events = deepcopy(self.cases[fresh]["events"])
        events[0][1], events[1][1] = events[1][1], events[0][1]
        self.reject(fresh, "events", value=events)

    def test_equal_budgets_and_actual_width(self):
        spec = next(t for t in self.cases if t.timed and t.scenario == "dense" and t.k == 4 and t.cap == 8)
        self.reject(spec, "maxViewBytes", value=32 << 20)
        self.reject(spec, "arenaBytes", value=32 << 20)
        self.reject(spec, "originPeak", value=4)
        self.reject(spec, "plans", 0, 1, 0, "count", value=4)
        self.reject(spec, "samples", 0, "staging", value=0)
        self.reject(spec, "samples", 1, "opens", value=0)
        self.reject(spec, "samples", 1, "verified", value=0)
        self.reject(spec, "samples", 1, "result", "digest", value="0" * 64)

    def test_failed_calls_and_changed_pins(self):
        for spec, w in self.cases.items():
            if spec.expected == "ok":
                continue
            initial, failed, last = w["samples"]
            self.assertIsNone(failed["result"])
            self.assertFalse(last["directoryHit"])
            self.assertEqual(last["result"], initial["result"])
            self.reject(spec, "samples", 1, "result", value=initial["result"])
            self.reject(spec, "samples", 2, "directoryHit", value=True)
            self.reject(spec, "samples", 2, "directoryBytes", value=0)
        changed = review.Trial(profile="change-section", expected="invalid")
        self.reject(changed, "samples", 1, "directoryHit", value=True)

    def test_retry_chain_and_peer_preservation(self):
        spec = review.Trial("scattered", 4, "joined", 4, fault="drop-once")
        w = self.cases[spec]
        self.assertEqual([4, 1, 0], [s["connections"] for s in w["samples"]])
        events = deepcopy(w["events"])
        before, after = [i for i, e in enumerate(events) if e[0] == 1 and e[3] + e[4] == 7328 + 1048530]
        self.reject(spec, "events", after, 1, value=events[before][1])
        events[before], events[after] = events[after], events[before]
        self.reject(spec, "events", value=events)
        self.reject(spec, "samples", 1, "attempts", 1, 3, value=1048530)


if __name__ == "__main__":
    unittest.main()
