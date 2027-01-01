"""Controls for the append series accounting and predeclared screen."""

from copy import deepcopy
from hashlib import sha256
import unittest

import v1_series as trial


class SeriesControls(unittest.TestCase):
    def test_seed_and_time_counters_are_bound(self):
        for kind, (packs, locations, root, catalog) in trial.PINS.items():
            seed = dict(packs=packs, locations=locations, root=root, catalog=catalog, space="a" * 64, generation="b" * 64)
            with self.assertRaises(ValueError):
                trial.check_seed(seed, trial.PINS[kind])
        sample = dict.fromkeys(trial.PHASES + trial.DETAILS, 0)
        sample.update(sequence=2, locations=10, generation="1" * 64, catalog="2" * 64, root="3" * 64,
                      indexMs=2, hashMs=1, ms=2, cpuMs=2, allocated=1, parsedBytes=1, imageBytes=2, rchar=2,
                      activeGixBytes=2, addedGixBytes=1, stableBytesChanged=0, peak=1, rss=1, wchar=1,
                      l0=1, stable=1, inheritedLocations=0)
        trial.check_sample(sample, 2, 10)
        for key, value in (("hashMs", 3), ("ms", 1), ("parsedBytes", 0), ("rchar", 1), ("inheritedLocations", 12)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                trial.check_sample({**sample, key: value}, 2, 10)

    def test_distribution_is_distinct_and_local_case_uses_one_prefix(self):
        for name in ("local", "spread"):
            keys = [p["frames"][1]["chunkId"] for p in trial.additions(name, 32)]
            self.assertEqual(len(set(keys)), 32)
            prefix = sha256(bytes(1024)).hexdigest()[:2]
            self.assertEqual(all(k.startswith(prefix) for k in keys), name == "local")

    def test_cost_of_final_compaction_and_both_orders_count(self):
        runs = []
        for profile, pair, lane, mib in trial.plan():
            control = lane == "control"
            sample = dict(ms=10 if control else 5, rss=1, peak=1, stableBytesChanged=int(control))
            runs.append(dict(profile=profile, pair=pair, lane=lane, mib=mib, samples=[sample, sample],
                             exitPeak=1, flush=dict(ms=2)))
        self.assertEqual(trial.decision(runs)["screen"], "ADOPT")
        for profile, field in (("local", "flush"), ("spread", "stableBytesChanged"), ("wide", "ms"),
                               ("spill", "exitPeak")):
            data = deepcopy(runs)
            row = next(r for r in data if r["profile"] == profile and r["pair"] == 1 and r["lane"] == "candidate")
            if field == "flush":
                row["flush"]["ms"] = 20
            elif field == "exitPeak":
                row[field] = (1 << 30) + 1
            else:
                row["samples"][0][field] = 50
            with self.subTest(field=field):
                self.assertEqual(trial.decision(data)["screen"], "DEFER")

    def test_sort_trial_balances_order_and_rejects_small_savings_or_slow_totals(self):
        runs = []
        for profile, pair, lane, mib in trial.plan(True):
            size = 1 if lane == "candidate" else 6
            sample = dict(ms=1, allocated=size << 20, rss=1, peak=1, stableBytesChanged=0)
            runs.append(dict(profile=profile, pair=pair, lane=lane, mib=mib, samples=[sample, sample.copy()],
                             exitPeak=1, flush=dict(ms=1), snapshot="a" * 64))
        self.assertEqual(len(runs), 18)
        for profile in trial.SMALL:
            order = [r["lane"] for r in runs if r["profile"] == profile]
            for i in range(3):
                self.assertEqual(set(order[i::3]), {"control", "fold", "candidate"})
        self.assertEqual(trial.sort_decision(runs)["screen"], "ADOPT")
        for field in ("allocated", "flush", "exitPeak", "snapshot"):
            with self.subTest(field=field):
                altered = deepcopy(runs)
                row = next(r for r in altered if r["lane"] == "candidate" and r["pair"] == 2)
                if field == "snapshot":
                    row["snapshot"] = "b" * 64
                    with self.assertRaises(ValueError):
                        trial.sort_decision(altered)
                    continue
                if field == "allocated":
                    row["samples"][0]["allocated"] += 1
                elif field == "flush":
                    row["flush"]["ms"] += 2
                else:
                    row["exitPeak"] = (1 << 30) + 1
                self.assertEqual(trial.sort_decision(altered)["screen"], "DEFER")

    def test_directory_fingerprint_binds_names_and_contents(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as name:
            root = Path(name)
            folder = root / "idx"
            folder.mkdir()
            path = folder / "one"
            path.write_bytes(b"a")
            before = trial.snapshot(root)
            path.write_bytes(b"b")
            self.assertNotEqual(before, trial.snapshot(root))
            path.write_bytes(b"a")
            path.rename(root / "one")
            self.assertNotEqual(before, trial.snapshot(root))
