"""Offline regression checks for the matched remote and lifecycle records."""

from copy import deepcopy
import json
import unittest

import v1_bandwidth as bandwidth
import v1_lifecycle as lifecycle
from v1_scale import REPO


def record(number):
    path = REPO / f"docs/research/results/data/REPO-INDEX-002-20261231-{number:03}/results.json"
    return json.loads(path.read_bytes())


class RetainedIndexTests(unittest.TestCase):
    def test_both_policies_replay_in_counterbalanced_order(self):
        data = record(8)
        bandwidth.audit(data)
        for pos, case in enumerate(bandwidth.planned()):
            if case.scenario != "clustered" or case.round:
                continue
            original = data["cases"][pos]
            for field in ("case", "transfer", "budget", "witness"):
                bad = deepcopy(original)
                sample = bad["samples"][-1]
                if field == "case":
                    bad["case"]["round"] = 2
                elif field == "transfer":
                    if case.k:
                        bad["charges"][1][2] = 0
                    else:
                        sample["ranges"][0]["offset"] += 1
                elif field == "budget":
                    bad["arenaBytes" if case.k else "budget"] = 1
                else:
                    (sample["result"] if case.k else sample)["digest"] = "0" * 64
                with self.subTest(case=case, changed=field), self.assertRaises(ValueError):
                    bandwidth.check_case(case, bad, data["binariesSha256"][lifecycle.ASSEMBLY])

    def test_recovery_and_both_compactions_are_bound_to_the_inputs(self):
        data = record(9)
        lifecycle.audit(data)
        for path in (("workers", 0, "round"), ("workers", 1, "build", "peakTemporaryBytes"),
                     ("workers", 1, "recover", "image", "catalog"),
                     ("workers", 1, "recover", "admission", "coverage", "packs"),
                     ("workers", 0, "compact", "bytesRead"),
                     ("workers", 0, "localized", "bytesWritten"),
                     ("workers", 1, "localized", "reused"),
                     ("workers", 1, "localized", "image", "parent"),
                     ("checks", "mixed", "remote", "e2", "localized", "gets"),
                     ("checks", "blake", "remote", "direct", "build", "oracle", "sha256")):
            bad = deepcopy(data)
            target = bad
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = -1
            with self.subTest(changed=path), self.assertRaises(ValueError):
                lifecycle.audit(bad)
