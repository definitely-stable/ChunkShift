"""Negative and stop controls. The original verified seed is never modified."""

from contextlib import contextmanager
import errno
import fcntl
import os
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from sink import check, pin, publish


@contextmanager
def trial(root, basis):
    with TemporaryDirectory(dir=root) as child:
        directory = Path(child)
        output = directory / "output"
        with output.open("xb") as file:
            file.write(basis)
            file.flush()
            os.fsync(file.fileno())
        yield directory, pin(output.lstat())


def controls(root, source, basis, verified):
    rows = []

    for mode, force in (("clone", "unsupported"), ("copy-punch", "no-punch")):
        with trial(root, basis) as (job, selected):
            result = publish(job, source, basis, verified, selected, mode, force=force)
            check((job / "output").read_bytes() == verified, "Bad fallback")
            check((result["fallback"] or result["punchFallback"]) == "ENOTSUP" or
                  (result["fallback"] or result["punchFallback"]) == "EOPNOTSUPP", "Missing fallback")
            check(not result["skipped"] and not result["punched"] and result["zeroWritten"] > 0, "Unsafe zero")
            rows.append(dict(control=force, mode=mode, writeBytes=result["writeBytes"], outcome="verified"))

    for action, expected in (
        ("cancel-created", InterruptedError), ("cancel-midwrite", InterruptedError),
        ("cancel-checked", InterruptedError), ("stale-base", ValueError), ("mutated-base", ValueError),
        ("bad-output", ValueError), ("new-output", ValueError), ("different-temp", ValueError),
        ("busy", BlockingIOError), ("collision", FileExistsError), ("io", OSError),
    ):
        with trial(root, basis) as (job, selected):
            output, private = job / "output", job / "pending"
            # Inject stale/mutable data only into expendable copies.
            shadow = job / "shadow"
            shadow.write_bytes(basis)
            if action == "stale-base":
                shadow.write_bytes(verified)
            if action == "collision":
                private.write_bytes(b"foreign")

            def boundary(name):
                if action == "cancel-" + name:
                    raise InterruptedError("cancelled")
                if name == "staged":
                    if action == "mutated-base":
                        shadow.write_bytes(verified)
                    if action == "bad-output":
                        private.write_bytes(basis)
                if name == "checked":
                    if action == "new-output":
                        (job / "winner").write_bytes(basis)
                        os.replace(job / "winner", output)
                    if action == "different-temp":
                        private.rename(job / "moved")
                        private.write_bytes(b"foreign")

            with (job / "lock").open("xb") as guard:
                if action == "busy":
                    fcntl.flock(guard, fcntl.LOCK_EX)
                try:
                    publish(job, shadow, basis, verified, selected, "clone", boundary, force=action)
                except expected as error:
                    if action == "io":
                        check(error.errno == errno.EIO, "Unexpected I/O error")
                    rows.append(dict(control=action, outcome=type(error).__name__, detail=str(error) if
                                     isinstance(error, ValueError) else None))
                else:
                    raise ValueError(f"Accepted {action}")
            check(output.read_bytes() == basis, "Old target changed on failure")
            if action in ("collision", "different-temp"):
                check(private.read_bytes() == b"foreign", "Deleted another private file")
            else:
                check(not private.exists(), "Leaked owned private name")
            check(source.read_bytes() == basis, "Original base mutated")

    for mode in ("clone", "fresh-sparse", "copy-punch"):
        for cut in ("created", "ready", "midwrite", "staged", "checked", "renamed", "synced"):
            with trial(root, basis) as (job, selected):
                def stop(name):
                    if name == cut:
                        os.kill(os.getpid(), signal.SIGKILL)

                pid = os.fork()
                if pid == 0:
                    try:
                        publish(job, source, basis, verified, selected, mode, stop)
                    finally:
                        os._exit(73)
                _, status = os.waitpid(pid, 0)
                check(os.waitstatus_to_exitcode(status) == -signal.SIGKILL, "Stop boundary missed")
                committed = cut in ("renamed", "synced")
                check((job / "output").read_bytes() == (verified if committed else basis), "Torn publication")
                check((job / "pending").exists() != committed, "Unexpected scratch state")
                check(source.read_bytes() == basis, "Base changed on stop")
                with (job / "lock").open("rb") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                rows.append(dict(control="SIGKILL", cut=cut, mode=mode, outcome="new" if committed else "old",
                                 pending=not committed))
    return rows
