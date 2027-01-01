"""Linux recovery controls. Only fixed PackLab probes and disposable stores, no user paths."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

LAB = Path(__file__).resolve().parents[1]
DLL = LAB / "bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
sys.dont_write_bytecode = True
sys.path.insert(0, str(LAB))
from v1_pack_verifier import Descriptor, verify
from v1_repository_process import ROW, _inspect_rows, _object
from v1_scale import require


def read_head(path, name, sequence, parent, expected, packs):
    ref = _object(path / f"ref-{name}.head", b"CSREF001", 96)
    require(struct.unpack_from("<QQ", ref, 16) == (sequence, 0), "ref sequence")
    require(ref[32:64] == sha256(name.encode("ascii")).digest(), "ref name")
    head = ref[64:96].hex()
    gen = _object(path / (head + ".gen"), b"CSREPG01", 160, int(sequence > 1), pin=head)
    pin = gen[64:96].hex()
    root = _object(path / (pin + ".root"), b"CSROOT01", 64, tail=packs * ROW.size, pin=pin)
    rows = list(ROW.iter_unpack(root[64:]))
    _inspect_rows(path, rows, sequence, parent, head)
    ids = []
    for suite, flags, name_bytes, digest, size, count in rows:
        require((suite, flags) == (2, 0), "unexpected suite or flags")
        with (path / (name_bytes.hex() + ".pack")).open("rb") as stream:
            pack = verify(stream, expected=Descriptor(suite, name_bytes, digest, size, count))
        ids.extend(frame.chunk_id for frame in pack.frames)
    require(Counter(ids) == Counter(sha256(bytes([value])).digest() for value in expected), "reachability")
    return head, {r[2].hex() + ".pack" for r in rows}


def inventory(path):
    return {f.relative_to(path): sha256(f.read_bytes()).digest() if f.is_file() else None
            for f in path.rglob("*")}


def payloads(path):
    return {p.name: p.read_bytes() for p in path.glob("*.pack")}


class Case:
    def __init__(self, base, probe):
        self.base = base
        self.path = base / "store"
        self.gc = probe == "gc"
        self.cmd = ["dotnet", str(DLL), probe + "-probe", str(self.path)]
        self.checks = 0
        self.faults = []
        self.run("seed", expected="6" if self.gc else "1")
        self.initial = self.inspect(False)
        self.archive = (self.path / "ref-archive.head").read_bytes()
        self.originals = payloads(self.path)

    def invoke(self, command, status, expected=None):
        env = dict(os.environ, TMPDIR=str(self.base), DOTNET_SYSTEM_IO_DISABLEFILELOCKING="1",
                   DOTNET_EnableDiagnostics="0")
        p = subprocess.run(command, cwd=self.base, env=env, text=True, capture_output=True, timeout=30)
        require(p.returncode == status and (expected is None or p.stdout.strip() == expected),
                f"{command[-2:]} exited {p.returncode}, expected {status}/{expected}: {p.stdout} {p.stderr}")

    def run(self, mode, cut="none", expected=None):
        self.invoke([*self.cmd, mode, cut], 0 if cut == "none" else 73, expected)

    def inject(self, mode, target, call, error, phase):
        # No wildcard path or PID attachment. The traced probe already translates IOException
        # to exit 74 in blocked mode. Require a separate syscall witness before accepting it.
        require(mode in ("sweep", "recover") and call in ("fsync", "unlink", "pread64"), "operation")
        require(error in ("EIO", "ENOSPC"), "errno")
        require(target.resolve(strict=True) == target and self.path in target.parents, "scope")
        log = self.base / (phase + ".log")
        args = ["strace", "-f", "-qq", "-yy", "-s", "4096", "-o", str(log),
                "-P", str(target), "-e", "trace=" + call,
                "-e", f"inject={call}:error={error}:when=1", *self.cmd, mode, "blocked"]
        self.invoke(args, 74)
        failed = [line for line in log.read_text().splitlines() if "(INJECTED)" in line]
        require(len(failed) == 1, f"expected one injected failure in {phase}: {failed}")
        witness = failed[0]
        address = f'"{target}"' if call == "unlink" else f"<{target}>"
        require(address in witness and re.search(rf"\b{call}\(.*= -1 {error} .*\(INJECTED\)$", witness),
                f"wrong syscall or target in {phase}: {witness}")
        # Keep a compact witness without transient PIDs, addresses and temporary root paths.
        statement = witness[witness.index(call + "("):].replace(str(self.path), "$store")
        statement = re.sub(r"[a-f0-9]{64}", "<id>", statement)
        statement = re.sub(r"[a-f0-9]{32}", "<job>", statement)
        statement = re.sub(r"0x[0-9a-f]+", "<address>", statement)
        self.faults.append(dict(phase=phase, syscall=call, errno=error, blocked=74, witness=statement))

    def inspect(self, published):
        # Both selected graphs must be verified, even if they share packs.
        self.checks += 1
        _, archive = read_head(self.path, "archive", 1, None, [4] if self.gc else [0], 1)
        if hasattr(self, "archive"):
            require((self.path / "ref-archive.head").read_bytes() == self.archive, "archive changed")
        if self.gc:
            keys, count = ([0, 1, 2, 3] if published else [0, 0, 0, 1, 2, 3]), 3
        else:
            keys, count = ([0, 1, 2], 2) if published else ([0], 1)
        head, main = read_head(self.path, "main", 2 if published else 1,
                               self.initial[0] if published else None, keys, count)
        state = head, main, archive
        if not published and hasattr(self, "initial"):
            require(state == self.initial, "original graph changed")
        return state


def collection(base):
    case = Case(base, "gc")
    path = case.path
    before = inventory(path)
    case.run("repack", "RefStaged")
    case.inspect(False)
    job, = path.glob("gc-work-*")
    moved = {k: v for k, v in payloads(path).items() if k not in case.originals}
    require(len(moved) == 2, "replacement count")
    case.inject("recover", job, "fsync", "ENOSPC", "collection-return-barrier")
    case.inspect(False)
    require(payloads(path) == case.originals and payloads(job) == moved, "unexpected return prefix")
    case.run("recover", expected="1")
    case.inspect(False)
    case.run("recover", expected="0")
    case.inspect(False)
    require(inventory(path) == before, "cleanup did not converge")

    case.run("repack", expected="4")
    selected = case.inspect(True)
    _, main, archive = selected
    first, second = sorted(case.initial[1] - (main | archive))
    retained_bytes = dict(original=sum(map(len, case.originals.values())),
                          beforeSweep=sum(map(len, payloads(path).values())))
    retained, = archive
    before = inventory(path)
    case.inject("sweep", path / retained, "pread64", "EIO", "sibling-scrub")
    require(inventory(path) == before and case.inspect(True) == selected, "scrub failure removed data")
    case.inject("sweep", path / second, "unlink", "EIO", "second-victim")
    require(payloads(path).keys() == main | archive | {second} and not (path / first).exists(),
            "sweep failed at wrong prefix")
    require((path / second).read_bytes() == case.originals[second], "failed unlink changed pack")
    require(case.inspect(True) == selected, "selected graph changed after partial sweep")
    retained_bytes["afterFirstUnlink"] = sum(map(len, payloads(path).values()))
    case.run("sweep", expected="1")
    require(case.inspect(True) == selected, "retry changed selection")
    before = inventory(path)
    case.run("sweep", expected="0")
    require(inventory(path) == before and payloads(path).keys() == main | archive, "sweep not idempotent")
    require(case.inspect(True) == selected, "sweep lost published data")
    case.run("check", expected="4")
    retained_bytes["afterSweep"] = sum(map(len, payloads(path).values()))
    return dict(case="collection", faults=case.faults, graphChecks=case.checks,
                leftUnproven=0, publicPackBytes=retained_bytes)


def ingest(base, ambiguous):
    case = Case(base, "ingest")
    path = case.path
    case.run("write", "IngestInstalled")
    case.inspect(False)
    job, = path.glob("ingest-work-*")
    ack, = job.glob("*.ack")
    proof = ack.read_bytes()
    pack = path / (ack.stem + ".pack")
    original = pack.read_bytes()
    staged = job / "stage" / pack.name
    if not ambiguous:
        before = inventory(path)
        case.inject("recover", ack, "pread64", "EIO", "receipt-read")
        require(inventory(path) == before, "failed receipt read consumed proof")
        case.inspect(False)

    barrier = job if ambiguous else staged.parent
    case.inject("recover", barrier, "fsync", "ENOSPC", "spent-barrier" if ambiguous else "stage-barrier")
    case.inspect(False)
    require(not ack.exists() and ack.with_suffix(".spent").read_bytes() == proof, "receipt transition")
    require(pack.exists() == ambiguous and staged.exists() != ambiguous, "unexpected return boundary")
    require((pack if ambiguous else staged).read_bytes() == original, "moved bytes changed")
    unproven = int(ambiguous)
    case.run("recover", expected=f"{1 - unproven} 0 {unproven} 0")
    case.inspect(False)
    before = inventory(path)
    case.run("recover", expected=f"0 0 {unproven} 0")
    require(inventory(path) == before, "non-idempotent recovery")
    case.inspect(False)

    case.run("write", expected="3")
    selected = case.inspect(True)
    case.run("recover", expected=f"2 1 {unproven} 0")
    require(case.inspect(True) == selected, "cleanup removed selected object")
    before = inventory(path)
    case.run("recover", expected=f"0 0 {unproven} 0")
    require(inventory(path) == before and case.inspect(True) == selected, "cleanup not stable")
    _, main, archive = selected
    require(pack.name not in main | archive, "unpublished pack adopted")
    require(payloads(path).keys() == main | archive | ({pack.name} if ambiguous else set()), "pack inventory")
    if ambiguous:
        require(pack.read_bytes() == original and ack.with_suffix(".spent").read_bytes() == proof,
                "unproven copy or evidence lost")
    case.run("check", expected="3")
    require(job.exists() == ambiguous, "unexpected workspace after recovery")
    private_bytes = sum(p.stat().st_size for p in job.rglob("*") if p.is_file())
    return dict(case="ingest-spent" if ambiguous else "ingest-return", faults=case.faults,
                graphChecks=case.checks, leftUnproven=unproven, retainedExtraPackBytes=len(original) * unproven,
                retainedJournalBytes=private_bytes)


def main():
    require(sys.platform == "linux" and len(sys.argv) == 1 and DLL.is_file(), "build the fixed Linux lab first")
    results = []
    for probe in (collection, lambda base: ingest(base, False), lambda base: ingest(base, True)):
        with tempfile.TemporaryDirectory(prefix="recovery-io-") as root:
            results.append(probe(Path(root).resolve(strict=True)))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
