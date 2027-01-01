"""Kill real managed writers and repair processes. Use only disposable local fixtures."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

from v1_pack_verifier import Descriptor, verify
from v1_repository_process import ROW, _inspect_rows, _object, _read_ref


def inspect(path, locations, baseline):
    """Check the selected root, direct A projection and exact keys independently of .NET."""
    sequence = 1 if locations == 1 else 2
    head = _read_ref(path, sequence)
    if sequence == 1 and head != baseline:
        raise RuntimeError("Unexpected change to the original generation")
    gen = _object(path / (head + ".gen"), b"CSREPG01", 160, int(sequence > 1), pin=head)
    pin = gen[64:96].hex()
    body = _object(path / (pin + ".root"), b"CSROOT01", 64, tail=sequence * ROW.size, pin=pin)
    rows = list(ROW.iter_unpack(body[64:]))
    _inspect_rows(path, rows, sequence, baseline if sequence == 2 else None, head)
    actual = []
    for suite, flags, name, digest, size, count in rows:
        if (suite, flags) != (2, 0):
            raise RuntimeError("Wrong suite or pack flags")
        with (path / (name.hex() + ".pack")).open("rb") as source:
            pack = verify(source, expected=Descriptor(suite, name, digest, size, count))
        actual.extend(frame.chunk_id for frame in pack.frames)
    if sorted(actual) != sorted(sha256(bytes([i])).digest() for i in range(locations)):
        raise RuntimeError("Missing or repeated logical identity")


def main(lab):
    with tempfile.TemporaryDirectory() as root:
        seed = Path(root) / "seed"
        path = seed

        def command(mode, cut="none"):
            return ["dotnet", lab, "ingest-probe", str(path), mode, cut]

        def run(mode, cut="none", code=0, expected=None):
            p = subprocess.run(command(mode, cut), text=True, capture_output=True, timeout=45)
            if p.returncode != code or expected is not None and p.stdout.strip() != expected:
                raise RuntimeError((mode, cut, p.returncode, p.stdout, p.stderr))

        def packs():
            return {p.name: p.read_bytes() for p in path.glob("*.pack")}

        def fence(mode):
            with subprocess.Popen(command(mode), text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    try:
                        if pool.submit(p.stdout.readline).result(timeout=30).strip() != "ready":
                            raise RuntimeError("Pin failed")
                        run("recover", "blocked", 74)
                        out, _ = p.communicate("\n", timeout=45)
                        if p.returncode or out.strip() != "1":
                            raise RuntimeError(("Pinned data changed", mode, p.returncode, out))
                    finally:
                        if p.poll() is None:
                            p.kill()
                            p.wait()

        run("seed", expected="1")
        baseline = packs()
        genesis = _read_ref(seed, 1)
        archive = (seed / "ref-archive.head").read_bytes()
        inspect(seed, 1, genesis)
        for phase, groups, removed, ambiguous, expected in (
                ("IngestStaged", 1, 0, 0, 1),
                ("IngestIntentReady", 1, 0, 0, 1),
                ("IngestMoved", 0, 0, 1, 1),
                ("IngestInstalled", 1, 1, 0, 1),
                ("FrameCopied", 2, 1, 0, 1),
                ("RefStaged", 2, 2, 0, 1),
                ("RefSwapped", 2, 1, 0, 3),
                ("RefSynced", 2, 1, 0, 3),
                ("IngestReturnReady", 1, 1, 1, 1),
                ("IngestOrphanReturned", 2, 1, 0, 1),
                ("IngestFinished", 2, 1, 0, 1)):
            path = shutil.copytree(seed, Path(root) / phase)
            if phase in ("IngestReturnReady", "IngestOrphanReturned", "IngestFinished"):
                run("write", "RefStaged", 73)
                run("recover", phase, 73)
            else:
                run("write", phase, 73)
            inspect(path, expected, genesis)
            run("recover", expected=f"{groups} {removed} {ambiguous} 0")
            run("check", expected=str(expected))
            before = packs()
            if not baseline.items() <= before.items() or len(before) != 1 + ambiguous + (expected == 3):
                raise RuntimeError(("Unexpected pack inventory", phase, sorted(before)))
            run("recover", expected=f"0 0 {ambiguous} 0")
            inspect(path, expected, genesis)
            if before != packs() or archive != (path / "ref-archive.head").read_bytes():
                raise RuntimeError(("Non-idempotent recovery or archive changed", phase))
            print(phase, "passed", flush=True)

        path = shutil.copytree(seed, Path(root) / "leases")
        fence("reader")
        fence("writer")
        run("recover", expected="1 1 0 0")
        inspect(path, 1, genesis)
        if baseline != packs():
            raise RuntimeError("No-op writer changed the retained inventory")
        print("Reader and active producer exclusion, no-op recovery passed")


if __name__ == "__main__":
    os.environ["DOTNET_SYSTEM_IO_DISABLEFILELOCKING"] = "1"
    main(sys.argv[1])
