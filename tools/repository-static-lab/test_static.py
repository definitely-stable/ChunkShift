"""Replay both protocols. A counterexample or a preflight must never count as a pass."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest

import audit


BASE = Path(__file__).resolve().parents[2] / "docs/research/results/data/REPO-REMOTE-009-20270101-001"
PINS = {
    "dev-preflight": "d9fc3ae1539dd429e54d9a94020d63c471be48b07242d2308b3ac80d68297f73",
    "run-001": "3de6b21b68712bdf8c052ae18ec863c4e6675ce228ebdbcb3a18f9de51d2c411",
    "run-002": "8b9a3c4880057e14c01b7e0195c5243811735a414c4fc44227fd1cc5700e5f88",
}


def load(name):
    raw = (BASE / (name + ".json")).read_bytes()
    if sha256(raw).hexdigest() != PINS[name]:
        raise ValueError(f"{name} capture changed")
    return json.loads(raw)


class StaticReaderTests(unittest.TestCase):
    def test_follow_up(self):
        audit.replay(BASE / "run-002.json")
        data = load("run-002")
        first = load("run-001")
        for path, digest in data["inputs"].items():
            if path.endswith((".dll", ".cs", "origin.py")):
                self.assertEqual(digest, first["inputs"][path])
        self.assertEqual(data["nginx"], first["nginx"])

    def test_instrumented_reader(self):
        path = BASE.parent / "REPO-REMOTE-009-20270102-002/run-003.json"
        raw = path.read_bytes()
        self.assertEqual(sha256(raw).hexdigest(),
                         "ed6d299951b90aeb6404507d5998a04b0124f1de328a30c46879549b9db6c44d")
        audit.replay(path)
        data = json.loads(raw)
        self.assertEqual(data["nginx"], load("run-002")["nginx"])
        clients = [c[k] for c in data["cells"] for k in ("client", "restart") if k in c]
        self.assertEqual(len(clients), 8)
        for reader in clients:
            for r in reader["reads"]:
                self.assertTrue(0 < r["firstVerifiedTicks"] <= r["longestWaitTicks"] <= r["restoreTicks"])

    def test_negative_history(self):
        preflight = load("dev-preflight")
        self.assertEqual(preflight["cells"], [dict(mode="singles", service="origin")])
        original = load("run-001")
        self.assertNotIn("complete", original)
        audit.audit(original, rejected=True)
        for key in ("run-001", "dev-preflight"):
            with self.assertRaisesRegex(ValueError, "incomplete run"):
                audit.replay(BASE / (key + ".json"))
        with self.assertRaisesRegex(ValueError, "incomplete matrix"):
            audit.audit(original)

    def test_accounting_controls(self):
        clean = load("run-002")
        # Each mutation runs through the semantic audit, without the file pin.
        for key in ("logical", "digest", "origin", "ref", "metadata", "admission", "fallback",
                    "warm", "conditional", "interval", "coalescing", "probe", "head", "missing",
                    "framing", "capability", "repeat", "cache", "duplicate"):
            with self.subTest(mutation=key):
                data = deepcopy(clean)
                single, join, multi, limited, edge, primed = data["cells"]
                first = edge["client"]["reads"][0]
                parts = [r for r in multi["direct"] if r["code"] == 206]
                probes = [r for r in limited["direct"] if r["code"] == 200 and r["ranges"]]
                if key == "logical":
                    first["OutputBytes"] += 1
                elif key == "digest":
                    first["digest"] = first["digest"][::-1]
                elif key == "origin":
                    edge["origin"].append(next(r for r in edge["origin"] if r["key"].endswith(".pack")))
                elif key == "ref":
                    edge["origin"].pop()
                elif key == "metadata":
                    primed["direct"][1]["cache"] = "HIT"
                elif key == "admission":
                    first["ImmutableDownloads"] -= 1
                elif key == "fallback":
                    next(r for r in edge["direct"] if r["ranges"] and r["code"] == 200)["size"] = 1 << 28
                elif key == "warm":
                    primed["direct"][-1]["cache"] = "MISS"
                elif key == "conditional":
                    for row in parts:
                        row["conditional"] = False
                elif key == "interval":
                    parts[1]["ranges"] = parts[0]["ranges"]
                elif key == "coalescing":
                    join["client"]["reads"][0]["Fetched"] -= 8192
                elif key == "probe":
                    probes[1]["ranges"] = probes[0]["ranges"]
                elif key == "head":
                    single["direct"][0]["method"] = "HEAD"
                elif key == "missing":
                    data["cells"].pop()
                elif key == "framing":
                    parts[0]["size"] += 1
                    multi["client"]["reads"][0]["received"] += 1
                elif key == "capability":
                    first["MultipartAvailable"] = True
                elif key == "repeat":
                    limited["client"]["reads"][1]["requests"] -= 1
                elif key == "cache":
                    edge["direct"][0]["cache"] = "HIT"
                elif key == "duplicate":
                    edge["direct"].append(edge["direct"][-1])
                with self.assertRaises(ValueError):
                    audit.audit(data)


if __name__ == "__main__":
    unittest.main()
