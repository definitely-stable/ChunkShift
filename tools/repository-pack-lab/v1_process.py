"""Interrupt the real private writer, sealing and no-replace installation on local disk."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile

import v1_pack_verifier as oracle


# Prefix flushed to the kernel by the test wrapper, or the actual production
# checkpoint after CompleteAsync. None means no temporary file should remain.
CUTS = {
    "BeforeCreate": None, "header": 32, "payload": 69, "directory": 101, "hash": 161,
    "footer": 229, "trailer": 281, "BeforeFlush": 301, "AfterFlush": 301,
    "AfterClose": 301, "BeforePromote": 301, "AfterPromote": None,
}
VISIBLE = "VISIBLE authority=NONE ack=UNKNOWN"


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def kill_at(command, cut):
    with subprocess.Popen(command, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as child, ThreadPoolExecutor(1) as waiter:
        try:
            line = waiter.submit(child.stdout.readline).result(timeout=60).strip()
            require(line == f"CUT {cut}", (command, line))
            child.kill()  # SIGKILL on Linux, TerminateProcess on Windows.
            code = child.wait(timeout=30)
            require(code == -signal.SIGKILL if os.name == "posix" else code != 0, (command, code))
            require(not child.stdout.read().strip(), (command, "Unexpected output after cut"))
        finally:
            if child.poll() is None:
                child.kill()


def run(command, stdin=""):
    result = subprocess.run(command, input=stdin, text=True, stdout=subprocess.PIPE, check=True, timeout=60)
    return result.stdout.strip()


def validate(lab, path):
    image = path.read_bytes()
    target = io.BytesIO()
    verified = oracle.export(io.BytesIO(image), target)
    require(target.getvalue() == b"abcaaa", "Recovered incorrect bytes")
    require(verified.descriptor.pack_id == bytes(32) and len(image) == 301, "Incorrect fixture")
    # Use a new reader process after the original writer is gone.
    report = json.loads(run([*lab, "v1-verify-lines"], json.dumps({"packHex": image.hex()}) + "\n"))
    require(report == verified.report(), ("C# and Python reports differ", report, verified.report()))
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dll", type=Path)
    args = parser.parse_args()
    lab = ["dotnet", str(args.dll.resolve(strict=True))]
    probe = [*lab, "v1-install-probe"]
    with tempfile.TemporaryDirectory(prefix="pack-loss-") as directory:
        root = Path(directory)
        control = root / "control"
        control.mkdir()
        require(run([*probe, str(control), "none", "control"]) == VISIBLE, "Control installation failed")
        name = f"{'0' * 64}.pack"
        reference = validate(lab, control / name)
        results = []
        for mode in ("fault", "stop"):
            for cut, prefix in CUTS.items():
                target = root / f"{cut}-{mode}"
                target.mkdir()
                command = [*probe, str(target), cut, mode]
                installed = cut == "AfterPromote"
                if mode == "stop":
                    kill_at(command, cut)
                else:
                    status = run(command)
                    require(status == ("UNCERTAIN" if installed else "FAILED"), (command, status))

                final = target / name
                private = list(target.glob("*.tmp"))
                expected_private = int(mode == "stop" and prefix is not None)
                require(len(list(target.iterdir())) == expected_private + int(installed), command)
                require(final.exists() == installed and len(private) == expected_private, command)
                if private:
                    require(private[0].read_bytes() == reference[:prefix], (command, "wrong private prefix"))
                if installed:
                    require(validate(lab, final) == reference, (command, "invalid visible image"))
                before = final.stat() if installed else None
                retry = run([*probe, str(target), "none", "control"])
                require(retry == ("COLLISION" if installed else VISIBLE), (command, retry))
                if before:
                    require(os.path.samestat(before, final.stat()), (command, "destination replaced"))
                require(validate(lab, final) == reference, (command, "invalid retry"))
                require(list(target.glob("*.tmp")) == private, (command, "retry changed a foreign file"))
                results.append(dict(mode=mode, cut=cut, installed=installed,
                                    privateBytes=prefix if private else None, retry=retry))
        print(json.dumps(dict(authority="NONE", ack="UNKNOWN", production="DEFER",
                              imageSha256=hashlib.sha256(reference).hexdigest(),
                              checks=len(results), cases=results), separators=(",", ":")))


if __name__ == "__main__":
    main()
