"""Small independent live checks for pinned HTTP sessions. No prior run files required."""

from pathlib import Path
from tempfile import TemporaryDirectory

from v1_first import worker
from v1_http_origin import Origin
from v1_http_smoke import fixtures
from v1_scale import DLL, require


def smoke(root):
    files, keys, answer, pin, catalog, start, size = fixtures(root)
    files["0" * 64 + ".e2"] = files[pin + ".e2"]
    files["0" * 64 + ".gic"] = files[catalog + ".gic"]
    query = root / "keys"

    def run(mode="joined", sockets="pool", profile="control", fault="none", k=2, inputs=keys):
        query.write_bytes(b"".join(inputs))
        with Origin(files, 3, fault, (pin + ".e2", start), target_phase=1) as origin:
            w = worker(DLL, "index-http-session", origin.url, catalog, mode, "-" if mode == "direct" else pin,
                       str(k), "4" if mode == "joined" else "1", sockets, profile, query)
            samples = w["samples"]
            require(origin.wait_idle() and origin.peak <= k and all(s["active"] == 0 for s in samples), "Leak")
            require(origin.connections == w["connections"] == sum(s["connections"] for s in samples)
                    and len(origin.events) == sum(len(s["attempts"]) for s in samples), "Hidden GET or connect")
            require(w["arenaBytes"] == 16 << 20 and w["maxViewBytes"] == 1 << 20, "Payload limits")
            return samples, origin.events

    for mode, k in (("direct", 2), ("e2", 4), ("joined", 2)):
        for policy in ("fresh", "pool"):
            calls, wire = run(mode, policy, "first", k=k)
            require([s["directoryHit"] for s in calls] == [False, False, True, True, False, False, True],
                    "Wrong directory cadence")
            require(all(s["result"] == answer and s["opens"] == 17 and s["verified"] == 17 * size
                        for s in calls), "Cached unverified data or changed answer")
            sockets = {e["connection"] for e in wire}
            require(len(sockets) == (k if policy == "pool" else len(wire)), "TCP reuse")
            require(all(s["directoryBytes"] == 0 for s in calls if s["directoryHit"]), "Hot directory transferred")

    # Restrict fault probes to one joined request, including four complete
    # children in a dropped prefix. A failed operation must not expose those hits.
    for profile, fault, outcome in (("control", "drop-before-headers-once", "ok"), ("control", "drop-once", "ok"),
                                    ("control", "drop-before-headers-always", "disconnect"),
                                    ("control", "precondition-open", "rejected"), ("control", "drop-then-corrupt", "invalid"),
                                    ("cancel-body", "stall", "cancelled"), ("cancel-backoff", "drop-once", "cancelled"),
                                    ("change-catalog", "none", "invalid"), ("change-section", "none", "invalid")):
        (initial, injected, last), wire = run(profile=profile, fault=fault, inputs=keys[1:9])
        require(injected["outcome"] == outcome and last["result"] == initial["result"] and
                last["directoryHit"] == (outcome == "ok"), "Stale pin or failed recovery")
        require(injected["result"] == (initial["result"] if outcome == "ok" else None), "Unexpected output")
        if fault == "drop-before-headers-always":
            require(sum(e["phase"] == 1 for e in wire) == 3, "Retry cap")
        if fault == "precondition-open":
            require(last["connections"] == 1, "Failed connection survived")

    calls, wire = run(inputs=[keys[0], keys[-1]])
    require(len(wire) == 2 and all(s["result"]["hits"] == s["staging"] == 0 for s in calls),
            "Empty hit set should need only the initial directory")
    print("16 live session checks passed on 17 independently encoded sections")


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        smoke(Path(work))
