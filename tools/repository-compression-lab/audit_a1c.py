"""Independent native-zstd verification of synthetic copy-through images and mutations."""
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile

from audit_a1b import parse_image, require

PHASE = "A1C_COPY_THROUGH_SYNTHETIC_ONLY"
COMMON = {"source-digest", "empty", "missing", "duplicate-request", "duplicate-destination",
          "suite", "stale-encoded", "existing-output"}


def sha(body):
    return hashlib.sha256(body).hexdigest()


def fixture(pack, i):
    repeat = i < 8 if pack == 0 else i >= 8
    if repeat:
        return bytes([pack * 32 + i + 1]) * 131072
    return b"".join(hashlib.sha256(struct.pack("<iii", pack, i, j)).digest() for j in range(4096))


def inspect(path, suite, lane):
    out = io.BytesIO()
    metrics, locations = parse_image(path, suite, out, lane)
    body = path.read_bytes()
    gs = struct.unpack_from("<q", body, 40)[0]
    groups, chunks = struct.unpack_from("<ii", body, 16)
    cs = gs + groups * 32
    hs = cs + chunks * 32
    keys = [None] * chunks
    for i in range(chunks):
        key, ordinal = struct.unpack_from("<32si", body, hs + 36 * i)
        keys[ordinal] = key.hex()
    result = []
    for i in range(groups):
        offset, stored, raw, first, count, encoding, crc = struct.unpack_from("<q5iI", body, gs + 32 * i)
        entries = []
        for j in range(first, first + count):
            _, start, size, _ = struct.unpack_from("<3i20s", body, cs + 32 * j)
            entries.append((keys[j], start, size))
        result.append(dict(encoded=body[offset:offset+stored], raw=raw, first=first,
                           encoding=encoding, crc=crc, entries=entries))
    require(len(locations) == chunks, "index coverage")
    return metrics, result, out.getvalue()


def rejection_matrix(path, suite, lane, root):
    image = path.read_bytes()
    gs = struct.unpack_from("<q", image, 40)[0]
    groups, chunks = struct.unpack_from("<ii", image, 16)
    cs = gs + 32 * groups
    hs = cs + 32 * chunks
    cases = []
    def add(label, pos, value, reseal=True):
        mutated = bytearray(image)
        mutated[pos:pos+len(value)] = value
        if reseal:
            mutated[-32:] = hashlib.sha256(mutated[:-32]).digest()
        cases.append((label, bytes(mutated)))
    add("outer-seal", len(image)-1, bytes([image[-1] ^ 1]), False)
    add("encoded-bit-resealed", 64, bytes([image[64] ^ 1]))
    add("group-gap-resealed", gs, struct.pack("<q", 65))
    add("chunk-offset-resealed", cs+4, struct.pack("<i", 1))
    add("ordinal-outside-resealed", hs+32, struct.pack("<i", chunks))
    add("duplicate-key-resealed", hs+36, image[hs:hs+32])
    rejected = []
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        target = Path(tmp) / "negative.cslab2"
        for label, bad in cases:
            target.write_bytes(bad)
            try:
                parse_image(target, suite, io.BytesIO(), lane)
            except ValueError:
                rejected.append(dict(label=label, sha256=sha(bad)))
                continue
            raise ValueError("independent parser accepted " + label)
    return rejected


def main():
    root = Path(sys.argv[1])
    doc = json.loads((root / "result.json").read_text(encoding="utf-8"))
    require(doc["phase"] == PHASE, "phase")
    expected = {(s, l) for s in ("sha256", "blake3") for l in ("C1", "C2", "C3")}
    require(len(doc["rows"]) == 6 and {(r["suite"], r["lane"]) for r in doc["rows"]} == expected,
            "matrix coverage")
    negatives = {s+"-"+l+":"+n for s,l in expected for n in COMMON |
                 ({"partial-group"} if l != "C1" else set()) |
                 ({"destination-bound"} if l == "C3" else set())}
    require(len(doc["negatives"]) == len(negatives) == 54 and set(doc["negatives"]) == negatives,
            "C# rejection coverage")
    reports = []
    for row in doc["rows"]:
        suite, lane = row["suite"], row["lane"]
        tag = suite + "-" + lane
        ap, bp, dp = [root / (tag + suffix + ".cslab2") for suffix in ("-a", "-b", "-out")]
        ma, a, ra = inspect(ap, suite, lane)
        mb, b, rb = inspect(bp, suite, lane)
        md, dest, rd = inspect(dp, suite, lane)
        require(ra == b"".join(fixture(0,i) for i in range(12))
                and rb == b"".join(fixture(1,i) for i in range(12)), "source fixture")
        require(row["input_a_sha256"] == ma["Sha256"] and row["input_b_sha256"] == mb["Sha256"]
                and row["output_sha256"] == md["Sha256"], "image digests")
        selected = [(0,len(b)-1,b[-1],1), (1,0,a[0],0), (1,len(a)-1,a[-1],0)]
        require(len(dest) == len(selected) == 3, "group coverage")
        movement = []
        expected_raw = bytearray()
        for d,(source,index,g,pack) in zip(dest,selected):
            require(all(d[k] == g[k] for k in ("encoded","raw","encoding","crc","entries")),
                    "encoded group or chunk membership changed")
            expected_raw.extend(b"".join(fixture(pack,i) for i in range(g["first"],g["first"]+len(g["entries"]))))
            movement.append(dict(Source=source,Group=index,EncodedSha256=sha(g["encoded"]),
                                 Stored=len(g["encoded"]),Raw=g["raw"],Encoding=g["encoding"]))
        require(rd == expected_raw and {g["encoding"] for g in dest} == {0,1}, "output oracle")
        actual = dict(PayloadReadBytes=md["Payload"],PayloadWrittenBytes=md["Payload"],
                      MetadataWrittenBytes=md["Metadata"],PhysicalBytes=md["Physical"],
                      OutputWriteBytes=md["Physical"]+64,DestinationSealReadBytes=md["Physical"]-32,
                      Groups=md["Groups"],Chunks=md["Chunks"],RawBytes=md["RawPayload"],Movements=movement)
        require(actual == row["result"], "movement ledger")
        reports.append(dict(suite=suite,lane=lane,source_a=ma["Sha256"],source_b=mb["Sha256"],
                            output=md["Sha256"],decoded_sha256=sha(rd),result=actual,
                            independent_rejections=rejection_matrix(dp,suite,lane,root)))
    require(len(list(root.glob("*.cslab2"))) == 18, "image inventory")
    (root / "audit.json").write_text(json.dumps(dict(phase=PHASE,rows=reports,
        csharp_negative_count=54, independent_negative_count=36),indent=2),encoding="utf-8")
    print("18/18 images; 18/18 moved groups byte-identical; 54 reported C# and 36 independent negative checks")


if __name__ == "__main__":
    main()
