"""Offline comparison of the three retained captures. Only Python's standard library is needed."""
import gzip
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REVISION = "d99d5b9fe46c224610002a3a2018bb09f6038374"
DEFINITION = "1a9fbfd97b401142f8206ba685b9f5876ad0edac887e2dcf12df583f70706014"
LOCAL = "750d93d97099bd3ee628d45a0fc23de944cc88f87910ca5d9614cc59aa5103de"
PINS = {
    # results.json.gz, then original host.json before Git text normalization.
    "linux-x64": ("1cc7f0872ccbdc37ac4509ef323af4d10539619e82a9d04f7630244b3967176e",
                  "6c264ebfb831758067feefe1b60562e3eabe7668e24c2336a85c02f07adef84c"),
    "linux-arm64": ("843d239651627b02286863f589fbf165b4b25b30ff727a67c2638c73fd6f8653",
                    "b2931b6f044fd1615711a7019047289705161fd41525c93defda66feaff8ad25"),
    "win-x64": ("20eee09de15ecb363fb6ca417d6718cda1920177f439d1546532f1df6d954455",
                "c8b1b5ccd89a8b867feaf8d63c45d016078a47242e9b1bd5e65c109eb83327a8"),
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def semantic(cell):
    # Keep logical and stored-payload digests. Physical identities are per installation.
    outputs = {k: v["bytes"] for k, v in cell["outputs"].items()}
    times = {k: {f: v[f] for f in ("read", "enc", "dec")} for k, v in cell["times"].items()}
    return dict(cell, outputs=outputs, times=times)


def main():
    ids, digests = set(), set()
    for slug, (raw_pin, host_pin) in PINS.items():
        raw = (HERE / slug / "results.json.gz").read_bytes()
        host = (HERE / slug / "host.json").read_bytes()
        require(b"\r" not in host, "expected LF in retained JSON")
        original = host.replace(b"\n", b"\r\n") if slug == "win-x64" else host
        require(sha256(raw).hexdigest() == raw_pin and sha256(original).hexdigest() == host_pin, slug)
        record, machine = json.loads(gzip.decompress(raw)), json.loads(host)
        require(record["commit"] == machine["commit"] == REVISION and record["dirty"] is False, "checkout")
        require(machine["githubRun"] == "53211767270" and machine["attempt"] == 1, "workflow")
        require(record["runId"] == f"REPO-COMP-004/RUN-20270101-001-d99d5b9-{slug}-gh53211767270", "RunId")
        require(record["sources"]["tools/repository-codec-screen/PROTOCOL.md"] == machine["protocol"], "protocol")
        definition = sha256(json.dumps(record["sources"], sort_keys=True).encode()).hexdigest()
        require(definition == DEFINITION == record["definitionSha256"], "definition")
        workers = record["workers"]
        require([w["suite"] for w in workers] == [1, 2], "suites")
        rows = [[semantic(c) for c in w["cells"]] for w in workers]
        require(sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                == LOCAL, "changed cell relative to the 001 reference")
        print(slug, "suite, peak B, zero CPU samples, pack B / fallbacks for Raw, L1, L3")
        for w in workers:
            require(w["arch"].upper() == machine["arch"] == slug.split("-")[1].upper(), "architecture")
            require(w["crc"] == ("arm64-crc" if slug.endswith("arm64") else "sse42-x64"), "CRC")
            require(w["thresholds"] == [dict(level=n, bps=9605, stored=19) for n in (1, 3)], "threshold")
            require(len(w["cells"]) == 21, "cell count")
            for c in w["cells"]:
                copy = c["times"]["copy"]
                require(copy["enc"] == copy["dec"] == 0 and copy["read"] == c["stored"], "copy")
                for output in c["outputs"].values():
                    ids.add(output["id"])
                    digests.add(output["digest"])
            zeros = sum(t["cpuUs"] == 0 for c in w["cells"] for t in c["times"].values())
            totals = []
            for level in (0, 1, 3):
                cells = [c for c in w["cells"] if c["level"] == level]
                totals.append((sum(c["outputs"]["source"]["bytes"] for c in cells),
                               sum(c["fallback"] for c in cells)))
            require(totals == [(823330, 0), (509040, 72), (503971, 71)], "physical accounting")
            print(w["suite"], w["peak"], zeros, totals)
    require(len(ids) == len(digests) == 378, "physical identities")
    print("Three hosts, 126 cells, 378 distinct physical outputs. All semantic rows match 001.")


if __name__ == "__main__":
    main()
