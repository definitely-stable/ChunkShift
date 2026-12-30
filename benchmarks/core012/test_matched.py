"""Verify the writer cost comparison independently of the timed processes."""
from copy import deepcopy
from itertools import islice
import unittest

from matched import SUITES, analyze, contrast, runtime, schedule


def examples():
    spec = dict(pilot=True, tfm="net8.0", runtime=runtime("net8.0"), n=1, sdk="10.0.405",
                graphs={k: {} for k in "ABC"}, run="test",
                inputs={f"seq-{n}.bin": [n << 20, "d" * 64] for n in (1, 384)})
    samples = []
    for job in schedule(True):
        size = job["size"]
        count = 15 if size == 1 else 5000
        samples.append([job, dict(RunId="test", Runtime=spec["runtime"], Architecture="X64", ProcessorCount=4,
                     Mode=job["mode"], Bidx=bool(job["bidx"]), Suite=SUITES[job["suite"]], CheckedBytes=True,
                     Count=count, PairPeriod=count, Input=f"seq-{size}.bin", ContentLength=size << 20,
                     ChunkBlockCount=1 if size == 1 else 2, CallsPerSession=6, BytesPerSession=36*count+300,
                     InputSha256="D"*64, Sha256="E"*64, ManifestId="a"*64, FileDigest="b"*64,
                     Warmup=0, Sessions=0, IdleMs=0, WallSeconds=None, CpuSeconds=None, AllocatedBytes=None,
                     IdleSeconds=None, Before=None, After=None, Idle=None)])
    return spec, samples


class MatchedTests(unittest.TestCase):
    def test_reverse_whole_block(self):
        first = list(islice(schedule(), 12))
        order = ["readyA", "readyB", "readyC", "createA", "createB", "createC"]
        self.assertEqual(order + order[::-1], [job["mode"] + job["lane"] for job in first])
        self.assertEqual(480, len(list(schedule())))

    def test_pilot_rejects_a_mismatched_csm_or_partial_batch(self):
        spec, samples = examples()
        self.assertEqual(len(analyze(spec, samples)), 8)
        with self.assertRaises(ValueError):
            analyze(spec, samples[:-1])
        for field, value in (("CpuSeconds", 1.0), ("Sha256", "F"*64), ("RunId", "another"),
                             ("CheckedBytes", False), ("InputSha256", "E"*64), ("BytesPerSession", 999)):
            changed = deepcopy(samples)
            changed[4][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                analyze(spec, changed)

    def test_normalize_by_sessions_before_forming_ratios(self):
        left = dict(Sessions=2, WallSeconds=4, CpuSeconds=8, AllocatedBytes=64)
        right = dict(Sessions=512, WallSeconds=512, CpuSeconds=512, AllocatedBytes=4096)
        result = contrast([left]*10, [right]*10)
        self.assertEqual(result["wall"]["median"], 0.5)
        self.assertEqual(result["cpu"]["median"], 0.25)
        self.assertEqual(result["saved"]["median"], 24)
