"""Audit the fixed-key and original workload studies without running the lab."""

from collections import Counter
import copy
import json
from pathlib import Path
import unittest

import v1_layouts as fixed
import v1_replay as original

DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data"


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((DATA / "REPO-INDEX-005-20261230-010/results.json").read_bytes())
        cls.replay = json.loads((DATA / "REPO-INDEX-005-20261230-011/results.json").read_bytes())

    def test_retained_runs(self):
        fixed.audit(self.data)
        original.audit(self.replay)

    def test_order_balances_slot_and_immediate_predecessor(self):
        for start in (0, 4):
            orders = fixed.ORDERS[start:start + 4]
            pairs = Counter((a, b) for order in orders for a, b in zip(order, order[1:]))
            self.assertEqual(pairs, Counter((a, b) for a in range(4) for b in range(4) if a != b))
        for parity in (0, 1):
            for slot in range(4):
                self.assertEqual(sorted(row[slot] for row in fixed.ORDERS[parity::2]), list(range(4)))

    def test_rejects_changed_logical_keys_even_if_both_projections_change(self):
        for field in ("querySha256", "logicalSha256"):
            item = copy.deepcopy(self.data["profiles"]["512"])
            item["oracle"]["cases"]["spread32"][field] = "00" * 32
            item["measured"]["cases"]["spread32"]["projection"][field] = "00" * 32
            with self.assertRaisesRegex(ValueError, "logical input"):
                fixed.audit_profile(512, item)

    def test_rejects_incorrect_order_groups_and_cache_history(self):
        # Mutate one counter or structural field in a fresh copy each time.
        for path, replacement in (
            ("sample.mode", "direct"), ("warm.evictions", -1), ("sample.state.oldest", 32),
            ("sample.state.opens", 0), ("sample.state.peak", 0), ("sample.state.hits", 0),
            ("sample.state.indexBytes", 0), ("sample.timing.allocated", 0),
            ("sample.timing.group", 0), ("trace.budget", 0), ("trace.pendingBytes", 0),
            ("case.memory.frame16.targetBytes", 0), ("case.projection.answer.resultSha256", "00" * 32),
            ("case.projection.countsSha256", "00" * 32), ("trace.samples", []),
        ):
            with self.subTest(path=path):
                item = copy.deepcopy(self.data["profiles"]["64"])
                case = item["measured"]["cases"]["spread48"]
                trace = case["traces"]["resident"]
                target = dict(case=case, trace=trace, sample=trace["samples"][5], warm=trace["samples"][1]["state"])
                *keys, field = path.split(".")
                for key in keys:
                    target = target[key]
                target[field] = replacement
                with self.assertRaises(ValueError):
                    fixed.audit_profile(64, item)

    def test_paired_results_exclude_warmup_and_count_by_workload(self):
        traces = [case["traces"]["warm"] for item in self.data["profiles"].values()
                  for case in item["measured"]["cases"].values()]
        for mode, wins, faster in (("frame32", [2, 1, 12], 73), ("frame16", [4, 0, 11], 78)):
            result = fixed.aggregate(traces, "fused", mode)
            self.assertEqual((result["count"], result["faster"], result["outcomes"]), (120, faster, wins))

    def test_replay_bound_to_original_1m_inputs(self):
        for part in ("reference", "source", "selection", "occupancy"):
            data = copy.deepcopy(self.replay)
            case = data["measured"]["cases"]["p512"]
            if part == "reference":
                data["reference"]["sha256"] = "01" * 32
            elif part == "source":
                data["measured"]["observed"]["locations"] -= 1
            elif part == "selection":
                case["projection"]["querySha256"] = "01" * 32
            else:
                case["traces"]["warm"]["samples"][1]["state"]["peakSources"] = 512
            with self.assertRaises(ValueError):
                original.audit(data)

    def test_screen_requires_seven_pairs_and_a_full_ten_percent_speedup(self):
        self.assertEqual(fixed.screen([1.10] * 7 + [0.2]), "+")
        self.assertEqual(fixed.screen([1.099] * 8), "?")
        self.assertEqual(fixed.screen([1.2] * 6 + [1.0, 1.0]), "?")
        self.assertEqual(fixed.screen([0.8] * 7 + [2]), "-")
        self.assertEqual(fixed.screen([1.5] * 7), "?")
