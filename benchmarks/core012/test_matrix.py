"""Contract checks for the process order, witness and pre-registered statistic."""
import math
import unittest

import evaluate
import matrix


def trial():
    spec = dict(group="verify", tfm="net8.0", selected="na", n=10)
    rows = []
    for job in matrix.schedule(spec):
        count = (8 if job["case"] == "eight" else 1) * job["repeat"]
        seconds = {"strict": 3.0, "wrapped": 2.0, "direct": 1.0}[job["arm"]]
        values = dict(kind="sample", work=job["work"], suite=job["suite"], repeat=job["repeat"],
                      bytes=1 << 30, output=0, chunks=128, count=count, semantic="ab" * 32,
                      shortSessions=0, emptySessions=0, detail={}, wall=seconds, cpu=2.0,
                      secondsPerOp=seconds/count, opsPerSecond=count/seconds, cpuPerGiB=2.0,
                      wallPerGiB=seconds, gibPerSecond=1/seconds,
                      peak=65536, idle=65536, rssBefore=16384, rssEnd=32768, lastGcLoh=None,
                      idleSeconds=1.0, allocated=count*8192, bytesPerOp=8192, startupSeconds=.1,
                      gen0=0, gen1=0, gen2=0, firstUs=None, firstCount=0)
        rows.append({"job": job, "data": values})
    spec["count"] = len(rows)
    return spec, rows


class MatrixTests(unittest.TestCase):
    def test_schedule(self):
        for group in ("hash", "scanner", "dispatch", "clear", "hygiene", "verify", "workers", "writer",
                      "small", "encoder", "pair", "patch"):
            jobs = list(matrix.schedule(dict(group=group, tfm="net10.0", selected="na", n=10)))
            for key in {(j["case"], j["suite"]) for j in jobs}:
                blocks = [[j["arm"] for j in jobs if (j["case"], j["suite"]) == key and j["block"] == i]
                          for i in range(10)]
                self.assertGreaterEqual(len(blocks[0]), 2)
                self.assertEqual(len(blocks[0]), len(set(blocks[0])))
                self.assertEqual([blocks[0], blocks[0][::-1]]*5, blocks)
        with self.assertRaises(ValueError):
            list(matrix.definitions("patch", "net8.0", "na"))

    def test_encoder_keeps_the_full_create_schedule_and_direct_comparisons(self):
        for tfm in ("net8.0", "net10.0"):
            controls = list(matrix.definitions("writer", tfm, "na"))
            projections = list(matrix.definitions("encoder", tfm, "selected"))
            for a, b in zip(controls, projections, strict=True):
                self.assertEqual((a.name, a.suites, a.repeat), (b.name, b.suites, b.repeat))
                self.assertEqual((("selected", "b"), ("b", "c"), ("selected", "c")), b.comparisons)
                self.assertEqual(["selected", "b", "c"], [arm[1] for arm in b.arms])
            self.assertEqual(210, len(list(matrix.schedule(
                dict(group="encoder", tfm=tfm, n=10, selected="selected")))))

    def test_rate_directions(self):
        spec, rows = trial()
        groups = evaluate.verify(spec, rows)
        arms = groups["file256", "blake"]
        result = evaluate.compare(arms["strict"], arms["direct"])
        self.assertEqual(dict(median=3, lo=3, hi=3), result["speed"])
        self.assertEqual(1/3, result["cost"]["wall"]["median"])
        self.assertTrue(result["costPass"])
        self.assertTrue(result["speedPass"])
        self.assertFalse(result["allocationPass"])

    def test_percentile_order_statistics(self):
        values = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512]
        # Independent implementation with the same resampling scheme.
        import random
        rng = random.Random(20261230)
        medians = []
        for _ in range(10000):
            sample = sorted(values[int(rng.random() * 10)] for _ in range(10))
            medians.append((sample[4] + sample[5]) * .5)
        medians.sort()
        self.assertEqual(dict(median=24, lo=medians[249], hi=medians[9749]), evaluate.interval(values))

    def test_missing_invalid_or_altered_data(self):
        for field, value in (("cpu", 0), ("wall", math.nan), ("allocated", math.inf), ("count", 1),
                             ("semantic", "00" * 32), ("output", 123), ("idleSeconds", 0.1)):
            spec, rows = trial()
            rows[1]["data"][field] = value
            with self.subTest(field), self.assertRaises(ValueError):
                evaluate.verify(spec, rows)
        spec, rows = trial()
        with self.assertRaises(ValueError):
            evaluate.verify(spec, rows[:-1])
        rows[1], rows[2] = rows[2], rows[1]
        with self.assertRaises(ValueError):
            evaluate.verify(spec, rows)
        with self.assertRaises(ValueError):
            evaluate.interval([1.0]*9)


if __name__ == "__main__":
    unittest.main()
