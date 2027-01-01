"""Tiny independent GIC, GIX and E2 images through real HTTP with the Release worker."""

from hashlib import sha256
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from test_v1_section_oracle import image
from test_v1_segment_oracle import catalog, segment
from v1_first import worker
from v1_http_origin import Origin
from v1_scale import DLL, require
from v1_vectors import encode


def fixtures(root):
    pack = encode("raw", 2, b"x" * 32, [(bytes([i]), None) for i in range(17)])
    rows = {bytes.fromhex(f["chunkId"]): f for f in pack["frames"]}
    parts = [segment(2, [pack], {key}) for key in sorted(rows)]
    gic = catalog([e for e, _ in parts])
    e2 = image(parts)
    pin, identity = sha256(e2[:64]).hexdigest(), gic[-32:].hex()
    payloads = {e.digest.hex() + ".gix": b for e, b in parts}
    payloads.update({pin + ".e2": e2, identity + ".gic": gic})
    files = {name: root / name for name in payloads}
    for name, path in files.items():
        path.write_bytes(payloads[name])

    keys = [bytes(32), *sorted(rows), b"\xff" * 32]
    physical = bytes.fromhex(pack["packHex"])
    table = struct.pack("<32s32sQI", physical[16:48], sha256(physical).digest(), len(physical), len(rows))
    answer = sha256()
    for k in keys:
        answer.update(k)
        if k not in rows:
            answer.update(b"\0")
        else:
            f = rows[k]
            answer.update(b"\1" + table + struct.pack("<IQIIIH", f["ordinal"], f["offset"], 1, 1,
                                                       int(f["crc32c"], 16), f["encoding"]))
    expected = dict(hits=17, digest=answer.hexdigest())
    return files, keys, expected, pin, identity, 64 + len(gic), len(parts[0][1])


def smoke(root):
    files, keys, expected, pin, identity, offset, size = fixtures(root)

    def run(mode, fault="none", query=keys, catalog_id=identity, action="once", k=2):
        path = root / "queries"
        path.write_bytes(b"".join(query))
        with Origin(files, 3, fault, (pin + ".e2", offset)) as origin:
            w = worker(DLL, "index-http", origin.url, catalog_id, mode, "-" if mode == "direct" else pin,
                       str(k), action, path)
            require(origin.wait_idle() and w["active"] == 0 and max(origin.peak, w["peak"]) <= k, "Transfer leak")
            require(len(w["attempts"]) == len(origin.events), "Hidden GET")
            return w, origin.events

    for mode, count in (("direct", 18), ("e2", 19), ("joined", 5)):
        w, events = run(mode)
        require(len(events) == count and w["result"] == expected and w["opens"] == 17, "Boundary keys or hits")
    w, events = run("joined", "drop-once")
    retry = next(e for e in events if e["offset"] == offset + 4 * size)
    require(w["result"] == expected and len(events) == 6 and retry["ifMatch"] == f'"{pin}"'
            and retry["bytes"] == 4 * size, "Suffix or byte witness")
    for fault, status in (("drop-then-change", "rejected"), ("drop-then-corrupt", "invalid")):
        w, _ = run("joined", fault, k=1)
        require(w["result"] is None and w["outcome"] == status, "Untrusted partial answer")
    w, events = run("joined", query=[keys[0], keys[-1]])
    require(len(events) == 2 and not w["staging"] and w["result"]["hits"] == 0, "Outside keys")
    w, events = run("joined", catalog_id="0" * 64)
    require(len(events) == 1 and w["result"] is None and w["outcome"] == "invalid", "Catalog pin")
    w, events = run("joined", action="cancel-before")
    require(not events and w["result"] is None and w["outcome"] == "cancelled", "Pre-cancelled worker")
    print("9 HTTP checks passed with 17 independently encoded sections")


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        smoke(Path(work))
