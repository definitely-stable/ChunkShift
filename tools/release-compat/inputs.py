"""Private, reproducible package-consumer inputs. Never regenerate committed vectors."""
import hashlib
from pathlib import Path
import sys
from unittest.mock import patch
import zipfile

from packages import sha

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "csp-fixtures"))
import decode
import forward_apply
import generate
from test_repeated_lengths import replay_cases

MIB = 1024 * 1024
RUNTIME_PAIR = (
    ("base", "10.0.8", "9fd601a3aed96ea90a7e369b3208afdab4675e0516290277d3525ddecac145eb",
     "e6f53b00de3488acc8f0c72c9a8bc6349cbbac39f5dfedc8aebf4f22ce4ef7ac"),
    ("target", "10.0.16", "6a811607ee89e2927046bf0786cf8c8d0acbb884dbd2a6606cac3ad6f0ba234d",
     "cf83ea343eff6c46193cfc4dce02480338cb34a620e00e8d47452424d3ae52d8"),
)


def controls(directory):
    directory.mkdir()
    cuts = directory / "cuts"
    cuts.mkdir()
    with (directory / "cases.tsv").open("x", encoding="utf-8", newline="\n") as listing:
        def add(key, data, expected, base=None, content=None):
            (directory / (key + ".csp")).write_bytes(data)
            if base is not None:
                (directory / (key + ".csm")).write_bytes(base)
                (directory / (key + ".bin")).write_bytes(content)
            print(key, expected, sep="\t", file=listing)

        for name, (data, base, content), expected in replay_cases():
            for apply in (decode.decode, forward_apply.apply):
                actual = decode.verdict_text(apply(data, base, content))
                if actual != expected:
                    raise ValueError(f"{name} expected {expected}, oracle returned {actual}")
            # The .NET enum distinguishes the patch's digest from the embedded CSM's.
            verdict = "verification:PatchFileDigest" if expected == "verification:FileDigest" else expected
            add(name, data, verdict, base, content)

        for suite in (generate.csmgen.HASH_SUITE_ID, generate.BLAKE3):
            layout = generate.csmgen.Layout(hash_suite_id=suite)
            chunk = b"A" * 100
            entry = generate.Entry(chunk, stored=b"B" * len(chunk))
            broken = generate.Patch([chunk], target_layout=layout, entries=[entry]).build()
            add(suite.decode() + "-payload-hash", broken, "verification:PayloadChunk")
            corrupt = generate.Patch([chunk], target_layout=layout, payl_crc_xor=1).build()
            add(suite.decode() + "-payload-crc", corrupt, "malformed")

            # Valid bytes and digests, impossible registered cuts (100 < 16 KiB).
            # Python checks the format. The .NET public apply adds D13.
            profile = b"fastcdc.gear.chunkshift.v1.64k"
            layout.profile_id = profile
            with patch.object(generate.csmgen, "PROFILE_FINGERPRINT",
                              decode.csm.REGISTERED_PROFILES[profile]):
                chunks = [chunk, b"B" * 100]
                csm, _ = generate.manifest(chunks, layout)
                recut = generate.Patch(chunks, target_layout=layout).build()
            (cuts / (suite.decode() + ".csm")).write_bytes(csm)
            (cuts / (suite.decode() + ".bin")).write_bytes(b"".join(chunks))
            if decode.decode(recut)["verdict"] != "valid" or forward_apply.apply(recut)["verdict"] != "valid":
                raise ValueError("the D13 control must pass physical and logical verification")
            add(suite.decode() + "-recut", recut, "verification:ProfileContent")


def prepare(directory: Path, feed: Path, runtime_pair: bool):
    directory.mkdir()
    controls(directory / "controls")
    base = hashlib.shake_256(b"ChunkShift release compatibility base").digest(MIB)
    (directory / "mixed-base.bin").write_bytes(base)
    target = base[:450000] + b"inserted" * 512 + base[450000:] + bytes(3 * 256 * 1024)
    (directory / "mixed-target.bin").write_bytes(target)
    for size in (0, 4096, 65536, 4*MIB-1, 4*MIB, 4*MIB+1, 16*MIB, 64*MIB):
        with (directory / f"pilot-{size}.bin").open("xb") as stream:
            for i in range(0, size, MIB):
                stream.write(hashlib.shake_256(f"ChunkShift pilot {i}".encode()).digest(min(MIB, size-i)))
    if runtime_pair:
        for name, version, archive_sha, expected in RUNTIME_PAIR:
            path = feed / f"microsoft.netcore.app.runtime.linux-x64.{version}.nupkg"
            if sha(path) != archive_sha:
                raise ValueError("unexpected runtime archive " + version)
            with zipfile.ZipFile(path) as package:
                data = package.read("runtimes/linux-x64/lib/net10.0/System.Private.CoreLib.dll")
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError("unexpected runtime input " + version)
            (directory / f"runtime-{name}.bin").write_bytes(data)
