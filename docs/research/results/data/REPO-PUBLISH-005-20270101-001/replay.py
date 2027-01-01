"""One-host, bounded 1M cross-check. Execute from the root of the source tree."""
from pathlib import Path
from hashlib import sha256
import json, sys, resource, struct, time
from time import perf_counter as clock

sys.path.insert(0, str(Path("tools/repository-pack-lab").resolve()))
from v1_repository_process import _object, _read_ref, ROW
from v1_segment_oracle import compare, RebuildLimits

if sys.flags.optimize:
    raise SystemExit("Disable Python -O")
start = clock()
report = json.loads(Path(sys.argv[1]).read_text())
fixture = Path(sys.argv[2])
n = 1_000_000
frames = 50_000
initial = n - 2048

# Follow the pinned head. Discovering any other .root or .gic would be insufficient.
gen = _read_ref(fixture, 5)
phases = {k["phase"]: k for k in report["phases"]}
assert gen == phases["recover"]["generation"]
state = _object(fixture / (gen + ".gen"), b"CSREPG01", 160, 1, pin=gen)
assert struct.unpack_from("<QQ", state, 16) == (5, 0)
assert state[32:64].hex() == phases["compact"]["generation"]
root, gic, space = [state[i:i+32].hex() for i in [64, 96, 128]]
assert root == phases["compact"]["root"] == phases["recover"]["root"]
body = _object(fixture / (root + ".root"), b"CSROOT01", 64, tail=ROW.size * 22, pin=root)
assert body[16:64] == struct.pack("<II40x", 22, 0)

packs = []
expected = []
digest = sha256()
for i in range(22):
    packid = sha256(f"scale-v1/physical-{n}-{frames}/{i}".encode()).digest()
    first = frames * i if i < 20 else initial + (i - 20) * 1024
    count = min(frames, initial - first) if i < 20 else 1024
    total = count + int(i == 21)
    packs.append(fixture / (packid.hex() + ".pack"))
    with packs[-1].open("rb") as f:
        raw = f.read(168 + 64 * total + 1)
    assert len(raw) == 168 + 64 * total
    assert raw[64:64 + count * 4] == struct.pack(f"<{count}I", *range(first, first + count))
    if i == 21:
        assert raw[64 + count * 4:68 + count * 4] == bytes(4)
    digest.update(raw[64:64 + count * 4])
    expected.append((2, 0, packid, sha256(raw).digest(), len(raw), total))
assert sorted(expected) == list(ROW.iter_unpack(body[64:]))
assert digest.hexdigest() == report["sha256"]

# Budget the duplicate explicitly. All per-pack and per-segment limits stay at defaults.
result = compare(fixture / ("idx-" + space) / (gic + ".gic"), packs,
                 total=RebuildLimits(packs=22, physical=64_003_760, index=60_000_060,
                                     locations=1_000_001, decoded=4_000_004))
assert result["rows"] == result["locations"] == 1_000_001 and result["segments"] == 5
assert result["catalogSha256"] == phases["recover"]["catalog"]
print(json.dumps(dict(validation="independent", sha256=digest.hexdigest(), root=root, generation=gen,
                      elapsedSeconds=clock() - start, cpuSeconds=time.process_time(),
                      peakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                      **result), sort_keys=True))
