"""Fast checks on the retained datasets. No benchmark in CI."""

import copy
import json
from pathlib import Path
import unittest

import v1_batch
import v1_cache
import v1_fanout
import v1_fanout_work
import v1_index_space
import v1_locations
import v1_ordinals
import v1_scale
import v1_stages
import v1_threshold


DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data"


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scale_path = DATA / "REPO-PACK-001-20261230-004/results.json"
        cls.scale = json.loads(cls.scale_path.read_bytes())
        cls.locations = json.loads((DATA / "REPO-INDEX-003-20261230-001/results.json").read_bytes())
        cls.cache = json.loads((DATA / "REPO-INDEX-003-20261230-002/results.json").read_bytes())
        cls.batch = json.loads((DATA / "REPO-INDEX-005-20261230-001/results.json").read_bytes())
        cls.threshold = json.loads((DATA / "REPO-INDEX-005-20261230-002/results.json").read_bytes())
        cls.gaps = json.loads((DATA / "REPO-INDEX-005-20261230-003/results.json").read_bytes())
        cls.fanout_path = DATA / "REPO-INDEX-005-20261230-004/results.json"
        cls.fanout = json.loads(cls.fanout_path.read_bytes())
        cls.stages = json.loads((DATA / "REPO-INDEX-005-20261230-005/results.json").read_bytes())
        cls.mixed = json.loads((DATA / "REPO-INDEX-005-20261230-006/results.json").read_bytes())
        cls.ordinal_path = DATA / "REPO-INDEX-005-20261230-007/results.json"
        cls.ordinals = json.loads(cls.ordinal_path.read_bytes())
        cls.repeat = json.loads((DATA / "REPO-INDEX-005-20261230-008/results.json").read_bytes())
        cls.compact = json.loads((DATA / "REPO-INDEX-005-20261230-009/results.json").read_bytes())

    def test_retained_runs_and_corpus_binding(self):
        v1_scale.audit(self.scale)
        v1_locations.audit(self.locations)
        v1_cache.audit(self.cache)
        v1_batch.audit(self.batch)
        v1_threshold.audit(self.threshold)
        v1_threshold.audit(self.gaps)
        v1_fanout.audit(self.fanout)
        v1_stages.audit(self.stages, self.fanout)
        self.assertEqual(self.stages["fanoutSha256"], v1_scale.fingerprint(self.fanout_path))
        v1_stages.audit(self.mixed)
        v1_ordinals.audit(self.ordinals)
        v1_ordinals.audit(self.repeat, self.ordinal_path)
        v1_ordinals.audit(self.compact)
        for study in (self.locations, self.cache, self.batch, self.threshold, self.gaps,
                      self.fanout, self.stages, self.mixed, self.ordinals, self.repeat, self.compact):
            self.assertEqual(study["scaleSha256"], v1_scale.fingerprint(self.scale_path))
            self.assertEqual(study["scaleRun"], self.scale["runId"])
            for name, profile in study["profiles"].items():
                self.assertEqual(profile["source"], self.scale["oracle"][name])

    def test_compact_timing_requires_equal_allocation_and_actual_pairs(self):
        for fault in ("fallback", "extra", "mode", "full_width"):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.compact)
                work = data["profiles"]["ceiling"]["measured"]["memory"]["48000"]
                if fault == "fallback":
                    work["paired"] = work["fused"]
                elif fault == "extra":
                    work["paired"]["allocated"] += 8
                elif fault == "mode":
                    data["compact"] = False
                else:
                    work["paired"]["targetBytes"] *= 2
                with self.assertRaises(ValueError):
                    v1_ordinals.audit(data)

    def test_ordinal_repeat_binds_the_original_run(self):
        for fault in ("link", "binary", "memory"):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.repeat)
                if fault == "link":
                    data["repeatOf"]["sha256"] = "00" * 32
                elif fault == "binary":
                    data["binariesSha256"]["ChunkShift.Repository.PackLab.dll"] = "00" * 32
                else:
                    for side in data["profiles"]["ceiling"]["measured"]["memory"]["48000"].values():
                        side["allocated"] += 8
                with self.assertRaises(ValueError):
                    v1_ordinals.audit(data, self.ordinal_path)

    def test_ordinal_layout_storage_and_replay(self):
        for fault in ("both", "partial", "capacity", "allocated", "cost", "projection", "counts",
                      "visits", "order", "repeats", "reference", "clock", "timing"):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.ordinals)
                item = data["profiles"]["mixed"]
                m = item["measured"]
                case = m["cases"]["32000"]["p96"]
                heap = m["memory"]["32000"]["paired"]
                if fault == "both":
                    heap["positionBytes"] = 4 * heap["capacity"]
                elif fault == "partial":
                    heap["targetBytes"] = 8 * case["answer"]["locations"]
                elif fault == "capacity":
                    heap["capacity"] = 32_000
                elif fault == "allocated":
                    heap["allocated"] += 8
                elif fault == "cost":
                    case["paired"][1]["allocated"] = -1
                elif fault == "projection":
                    case["answer"]["locations"] = case["answer"]["hits"]
                elif fault == "counts":
                    case["countsSha256"] = "00" * 32
                elif fault == "visits":
                    m["final"]["hits"] -= 1
                elif fault == "order":
                    m["orders"].reverse()
                elif fault == "repeats":
                    case["fused"].pop()
                elif fault == "reference":
                    item["reference"]["sha256"] = "00" * 32
                elif fault == "clock":
                    m["frequency"] = 0
                else:
                    case["paired"][2]["group"] += 1
                with self.assertRaises(ValueError):
                    v1_ordinals.audit(data)

    def test_ordinal_summary_preserves_the_paired_denominator(self):
        def sample(n):
            return dict(total=3 * n, search=n, group=n, resolve=n)

        case = dict(fused=[sample(4)] * 6, paired=[sample(2)] * 3 + [sample(8)] * 3)
        stats = v1_ordinals.summary([case])
        self.assertEqual(stats["speedups"], [1.25] * 5)
        self.assertEqual(stats["changes"], [25] * 5)
        self.assertEqual(stats["outcomes"], [0, 0, 1])

    def test_ordinal_screen_counts_block_wins_and_reverses_ratios(self):
        def sample(t):
            return dict(total=t, search=1)

        control = [sample(11)] * 6
        faster = [sample(10)] * 5 + [sample(18)]
        case = dict(fused=control, paired=faster)
        self.assertEqual(v1_ordinals.ratios(case, "post"), [10 / 9] * 5 + [10 / 17])
        self.assertEqual(v1_ordinals.screen(case), "+")
        self.assertEqual(v1_ordinals.screen(dict(fused=faster, paired=control)), "-")
        faster[0] = sample(11)
        self.assertEqual(v1_ordinals.screen(case), "?")

    def test_stage_alternate_locations_and_complete_groups(self):
        for fault in ("collapsed", "group", "profile"):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.mixed)
                item = data["profiles"]["mixed"]
                for row in (item["measured"]["cases"]["32000"]["p80"], item["oracle"]["32000"]["p80"]):
                    if fault == "collapsed":
                        row["answer"]["locations"] = row["answer"]["hits"]
                    elif fault == "group":
                        row["maxRows"] = row["answer"]["hits"] // row["answer"]["packs"] + 12
                    else:
                        data["fanoutRun"] = self.fanout["runId"]
                with self.assertRaises(ValueError):
                    v1_stages.audit(data)

    def test_stage_report_uses_per_call_denominators(self):
        samples = [dict(total=40, search=30, group=1, resolve=9, gather=6, scatter=2),
                   dict(total=120, search=20, group=20, resolve=80, gather=40, scatter=30)]
        shares = v1_stages.shares(samples, v1_stages.after_search)
        for value, expected in zip(shares, (0.15, 0.1, 0.5, 0.25), strict=True):
            self.assertAlmostEqual(value, expected)
        case = dict(direct=[dict(total=20), dict(total=80)], fused=samples, staged=samples[::-1])
        self.assertEqual(v1_stages.paired(case), [(2, 10), (1.5, 0.1)])

    def test_stage_time_accounting(self):
        for fault in ("total", "negative", "overlap", "unit", "unsplit", "count", "frequency"):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.stages)
                m = data["profiles"]["ceiling"]["measured"]
                case = m["cases"]["32000"]["p128"]
                sample = case["staged"][0]
                if fault == "total":
                    sample["total"] += 1
                elif fault == "negative":
                    sample["scatter"] = -1
                elif fault == "overlap":
                    sample["gather"] = sample["resolve"] - sample["scatter"] + 1
                elif fault == "unit":
                    sample["scatter"] = float(sample["scatter"])
                elif fault == "unsplit":
                    case["fused"][1]["gather"] = 1
                elif fault == "count":
                    case["direct"].pop()
                else:
                    m["frequency"] = 0
                with self.assertRaises(ValueError):
                    v1_stages.audit(data, self.fanout)

    def test_stage_width_cache_and_replay(self):
        for fault in ("prior", "missing", "groups", "rows", "width", "scratch", "budget", "order", "visits"):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.stages)
                item = data["profiles"]["ceiling"]
                m = item["measured"]
                cases = m["cases"]["48000"]
                if fault == "prior":
                    for row in (cases, item["oracle"]["48000"]):
                        row["spread"]["answer"]["resultSha256"] = "00" * 32
                elif fault == "missing":
                    del cases["p512"]
                elif fault == "groups":
                    cases["p64"]["countsSha256"] = "00" * 32
                elif fault == "rows":
                    cases["p64"]["minRows"] += 1
                elif fault == "width":
                    for row in (cases, item["oracle"]["48000"]):
                        row["p64"]["answer"]["packs"] = 63
                elif fault == "scratch":
                    m["capacity"] += 1
                elif fault == "budget":
                    m["budget"] += 1
                elif fault == "order":
                    m["final"]["oldestFirst"] = ""
                else:
                    m["final"]["hits"] -= 1
                with self.assertRaises(ValueError):
                    v1_stages.audit(data, self.fanout)

    def test_fanout_splits_endpoints_and_answers(self):
        for fault in ("empty", "last", "one", "projection", "workload", "cache", "samples", "split", "plan"):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.fanout)
                item = data["profiles"]["ceiling"]
                m = item["measured"]
                case = m["cases"]["stripes"]["32000"]
                if fault == "empty":
                    m["directory"]["ends"].clear()
                elif fault == "last":
                    m["directory"]["ends"][-1] -= 1
                    item["ends"][-1] -= 1
                elif fault == "one":
                    m["directory"]["ends"][128] += 1
                elif fault == "projection":
                    case["answer"]["resultSha256"] = "00" * 32
                elif fault == "workload":
                    del m["cases"]["head"]["48000"]
                elif fault == "cache":
                    m["final"]["hits"] -= 1
                elif fault == "samples":
                    case["direct"][0].pop()
                elif fault == "split":
                    case["warmSearch"][2][1] = case["warm"][2][1] + 1
                else:
                    m["plans"].reverse()
                with self.assertRaises(ValueError):
                    v1_fanout.audit(data)

    def test_fanout_sequential_work_ignores_initial_seek_and_skipped_buckets(self):
        rows = [bytes((0, i)) for i in range(50)] + [bytes((1, i)) for i in range(40)] + [bytes((255, 1))]
        queries = [bytes((0, 1)), bytes((0, 49)), bytes((2, 0)), bytes((255, 1))]
        ranks, hits, ends = v1_fanout_work.ranks(queries, reversed(rows))
        self.assertEqual(list(ranks), [1, 49, 90, 90, 91])
        self.assertEqual(list(hits), [1, 1, 0, 1])
        self.assertEqual(ends[:3], [50, 90, 90])
        self.assertEqual(ends[-1], 91)
        self.assertEqual(v1_fanout_work.advances(queries, queries, ranks, hits, ends), (3, 68, 90, 51, 2))

    def test_fanout_workload_geometry(self):
        from v1_fanout_oracle import FILTERS, WINDOWS

        self.assertEqual(len(FILTERS), 8)
        prior_end = 502  # Last ordinal used by the earlier threshold series was 501.
        for size, begin, end, origin in WINDOWS:
            self.assertGreaterEqual(begin, prior_end)
            self.assertLessEqual(end, 976)
            self.assertGreater(size, 1_000_000 // 32)
            self.assertEqual(len({(origin + i * 405) % 1024 for i in range(1024)}), 1024)
            prior_end = end
        for shape, accepts in FILTERS.items():
            hits = sum(accepts(bytes((i, j))) for i in range(256) for j in range(256))
            self.assertEqual(hits, 65_536 if shape == "spread" else 16_384)

    def test_gap_reference_matches_complete_threshold_run(self):
        path = DATA / "REPO-INDEX-005-20261230-002/results.json"
        self.assertEqual(self.gaps["referenceSha256"], v1_scale.fingerprint(path))
        oracle = self.threshold["profiles"]["ceiling"]["oracle"]
        self.assertEqual(self.gaps["profiles"]["ceiling"]["oracle"], v1_threshold.subset(oracle))
        broken = copy.deepcopy(self.gaps)
        broken["profiles"]["ceiling"]["measured"]["cases"]["tail"]["64000"]["warm"].pop()
        with self.assertRaises(ValueError):
            v1_threshold.audit(broken)

    def test_static_index_space_accounts_for_copies_and_slot_map(self):
        primary, extra = v1_index_space.columns("ceiling")
        self.assertFalse(extra)
        n, compressed, pack, encoding, pair = v1_index_space.stats(primary)
        self.assertEqual((n, compressed, encoding), (1_000_000, 0, 0))
        self.assertAlmostEqual(pack, 9.99999981385)
        self.assertEqual(pair, pack)
        primary, extra = v1_index_space.columns("mixed")
        self.assertEqual(v1_index_space.stats(primary)[:2], (57_600, 3100))
        self.assertEqual(v1_index_space.stats(extra)[:2], (6400, 3300))
        self.assertAlmostEqual(v1_index_space.stats(primary)[4], 7.18534490482)
        a, b = dict(v1_index_space.projections(1_000_000_000)).values()
        self.assertEqual(a[:2], [64, 59.25])
        self.assertEqual(b[:2], [40, 37.25])
        self.assertAlmostEqual(a[3], 63.49275)
        self.assertAlmostEqual(b[2], 39.99275)
        self.assertAlmostEqual(b[3], 41.49275)

    def test_threshold_rejects_mismatches(self):
        for fault in ("rule", "order", "projection", "cache", "samples", "manifest", "pack", "run"):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.threshold)
                profile = data["profiles"]["ceiling"]
                measured = profile["measured"]
                case = measured["cases"]["bands"]["31251"]
                if fault == "rule":
                    case["sparse32"] = True
                elif fault == "order":
                    measured["orders"][0].reverse()
                elif fault == "projection":
                    case["answer"]["resultSha256"] = "00" * 32
                elif fault == "cache":
                    measured["final"]["hits"] -= 1
                elif fault == "samples":
                    case["warm"][2].pop()
                elif fault == "manifest":
                    data["definitionSha256"] = "00" * 32
                elif fault == "pack":
                    profile["oracle"]["bands"]["31251"]["skipped"].append(1024)
                else:
                    data["dirty"] = True
                with self.assertRaises(ValueError):
                    v1_threshold.audit(data)

    def test_threshold_screens_both_directions_in_both_modes(self):
        cell = {m: [[10] * 6, [8] * 5 + [15]] for m in ("direct", "warm")}
        self.assertEqual(v1_threshold.screen(cell, 1, 0)[0], "+")
        self.assertEqual(v1_threshold.screen(cell, 0, 1)[0], "-")
        cell["warm"][1][0] = 15
        self.assertEqual(v1_threshold.screen(cell, 1, 0)[0], "?")
        self.assertEqual(v1_threshold.screen(cell, 0, 1)[0], "?")

    def test_batch_matches_earlier_wide_trace(self):
        for name, profile in self.batch["profiles"].items():
            earlier = self.cache["profiles"][name]["oracle"]["wide"][0]
            self.assertEqual(profile["oracle"]["1000"], earlier)
            cases = profile["measured"]["cases"]
            self.assertEqual(cases["hit128"]["answer"]["hits"], 128)
            self.assertEqual(cases["miss128"]["modes"]["warm"]["initialFill"]["opens"], 0)
            for label in ("32", "1000"):
                modes = cases[label]["modes"]
                self.assertEqual(modes["warm"]["initialFill"], modes["empty"]["initialFill"])

    def test_batch_rejects_bad_dispatch_and_incomplete_pairs(self):
        for field in ("dispatch", "groups", "raw", "cache", "capacity"):
            with self.subTest(field=field):
                item = copy.deepcopy(self.batch["profiles"]["ceiling"])
                case = item["measured"]["cases"]["32"]
                if field == "dispatch":
                    case["sparse"] = False
                elif field == "groups":
                    case["sparseGrouping"] = False
                elif field == "raw":
                    case["modes"]["direct"]["adaptiveUs"][0].clear()
                elif field == "cache":
                    case["modes"]["warm"]["initialFill"]["opens"] += 1
                else:
                    case["capacity"] = 31
                with self.assertRaises(ValueError):
                    v1_batch.audit_profile("ceiling", item)

    def test_exact_fit_and_oversize_do_not_disturb_a_resident(self):
        steps = [{"groups": [[1, 1]]}, {"groups": [[2, 2]]}, {"groups": [[1, 1]]}]
        cold = v1_cache.replay(steps, "lru", 231)[-1]
        self.assertEqual((cold["hits"], cold["bypasses"], cold["peak"]), (0, 3, 0))
        exact = v1_cache.replay(steps, "lru", 232)[-1]
        self.assertEqual((exact["hits"], exact["bypasses"], exact["evictions"]), (1, 1, 0))
        self.assertEqual((exact["peak"], exact["livePeak"], exact["oldestFirst"]), (232, 528, "1"))

    def test_repeated_scan_uses_residents_before_admission(self):
        steps = [{"groups": [[1, 1], [2, 1], [3, 1]]}] * 2
        plain = v1_cache.replay(steps, "lru", 464)[-1]
        first = v1_cache.replay(steps, "resident", 464)[-1]
        self.assertEqual((plain["hits"], plain["opens"], plain["oldestFirst"]), (0, 6, "2,3"))
        self.assertEqual((first["hits"], first["opens"], first["oldestFirst"]), (2, 4, "3,1"))

    def test_reject_incomplete_cache_samples_and_changed_lru(self):
        for field in ("order", "peak", "time", "answer"):
            with self.subTest(field=field):
                item = copy.deepcopy(self.cache["profiles"]["mixed"])
                trace = item["measured"]["traces"]["wide"]
                cell = trace["cells"][3]
                if field == "order":
                    cell["states"][-1]["oldestFirst"] = ""
                elif field == "peak":
                    cell["states"][1]["peak"] += 1
                elif field == "time":
                    cell["timesUs"][0].pop()
                else:
                    trace["answers"][2]["resultSha256"] = "00" * 32
                with self.assertRaises(ValueError):
                    v1_cache.audit_profile("mixed", item)

    def test_wrong_order_and_wrong_frame_map_are_rejected(self):
        scale = copy.deepcopy(self.scale)
        rows = scale["samples"]
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaises(ValueError):
            v1_scale.audit(scale)
        rows[0], rows[1] = rows[1], rows[0]
        rows[0]["observed"]["mapSha256"] = "00" * 32
        with self.assertRaises(ValueError):
            v1_scale.audit(scale)

    def test_lost_copy_and_wrong_cache_charge_are_rejected(self):
        for field in ("copy", "cache", "digest"):
            with self.subTest(field=field):
                study = copy.deepcopy(self.locations)
                row = study["profiles"]["mixed"]["measured"]["probes"]["copy"]
                if field == "copy":
                    row["answer"]["locations"] = 1
                elif field == "cache":
                    row["samples"][0]["metadataBytes"] -= 4
                else:
                    row["answer"]["resultSha256"] = "00" * 32
                with self.assertRaises(ValueError):
                    v1_locations.audit(study)
