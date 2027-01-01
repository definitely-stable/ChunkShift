"""Small offline controls for the publication replay and order-specific decision."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

import v1_publication as trial


class PublicationTrialTests(unittest.TestCase):
    def setUp(self):
        # Replace only the large pinned input with one known Pack v1 row.
        pack = trial.encode("seed", 2, sha256(b"scale-v1/mixed/0").digest(), [(bytes(1024), None)])
        entry, _ = trial.segment(2, [pack])
        gic = trial.catalog([entry])
        digest = pack["sha256OfSuppliedImage"]
        self.enterContext(patch.object(trial, "PROFILES_USED", {"mixed": 1}))
        self.enterContext(patch.object(trial, "PROFILES", {"mixed": (1, 1, 0)}))
        self.enterContext(patch.object(trial, "INPUT", {"mixed": sha256(bytes.fromhex(digest)).hexdigest()}))
        self.enterContext(patch.object(trial, "original", return_value={"catalog": gic[-32:].hex()}))
        seed = dict(packs=[[digest, pack["physicalBytes"]]], space="a" * 64, gic=gic.hex(),
                    added=[p["sha256OfSuppliedImage"] for p in trial.additions("mixed")])
        seed["expected"] = trial.witness("mixed", seed)
        runs = []
        for profile, pair, lane in trial.plan(2):
            ms = 8 if lane == "parent" else 4
            samples = [dict(generation=row["generation"], sequence=i, ms=ms, cpuMs=1, allocated=200,
                            packsMs=1, stageMs=1, admitToSwapMs=ms - 3, finishMs=1,
                            rss=1000, peak=2000, rchar=row["gixBytes"], wchar=200)
                       for i, row in enumerate(seed["expected"][1:], 2)]
            runs.append(dict(profile=profile, pair=pair, lane=lane, runtime="10", verified=True,
                             exitPeak=2000, samples=samples))
        definition = {name: "a" * 64 for name in trial.files()}
        self.data = dict(reference=trial.REFERENCE_PIN, startedUtc="2027-01-01", finishedUtc="2027-01-02",
                         experiment=trial.EXPERIMENT, issues=[11, 139], sequence="001", cpuId=0,
                         runId=f"{trial.EXPERIMENT}/RUN-20270101-001-1111111-linux-x64", commit="1" * 40,
                         dirty=False, parent=trial.BASE, parentSha256="f" * 64, sourceSha256=definition,
                         binariesSha256={trial.ASSEMBLY: "c" * 64, trial.DLL.name: "a" * 64},
                         definitionSha256=sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest(),
                         pairs=2, seeds={"mixed": seed}, runs=runs, decision=trial.decision(runs))

    def test_audit_rejects_mutated_samples_and_pins(self):
        self.assertEqual(trial.audit(self.data)["screen"], "ADOPT")
        for keys in [("runs", 1, "lane"), ("runs", 0, "samples", 0, "generation"),
                     ("runs", 2, "samples", 2, "stageMs"), ("runs", 3, "samples", 1, "rchar"),
                     ("seeds", "mixed", "expected", 1, "root"), ("seeds", "mixed", "added", 0),
                     ("decision", "peakBytes"), ("definitionSha256",)]:
            data = deepcopy(self.data)
            target = data
            for key in keys[:-1]:
                target = target[key]
            target[keys[-1]] = 0
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                trial.audit(data)

    def test_each_gate_can_defer(self):
        for reason in ("rss", "first", "warm"):
            runs = deepcopy(self.data["runs"])
            if reason == "rss":
                runs[0]["exitPeak"] = (1 << 30) + 1
            elif reason == "first":
                runs[1]["samples"][0]["ms"] = runs[2]["samples"][0]["ms"] = 9
            else:
                runs[1]["samples"][1]["ms"] = runs[1]["samples"][2]["ms"] = 8
            with self.subTest(reason=reason):
                self.assertEqual(trial.decision(runs)["screen"], "DEFER")
