"""Kill real writers at protocol boundaries. Use a disposable directory only."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile


def main(lab):
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "store"
        cmd = ["dotnet", lab, "gc-probe", str(path)]

        def run(mode, cut="none", code=0, expected=None):
            p = subprocess.run([*cmd, mode, cut], text=True, capture_output=True, timeout=30)
            if p.returncode != code or expected is not None and p.stdout.strip() != str(expected):
                raise RuntimeError((mode, cut, p.returncode, p.stdout, p.stderr))

        def hold(mode):
            return subprocess.Popen([*cmd, mode, "none"], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        def fence(mode):
            proc = hold(mode)
            try:
                if proc.stdout.readline().strip() != "ready":
                    raise RuntimeError("Pin failed")
                if mode == "reader":
                    run("repack", "RefSwapped", 73)
                run("sweep", "blocked", 74)
                proc.communicate("\n", timeout=15)
                if proc.returncode:
                    raise RuntimeError("Reader lost data after publication")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

        run("seed", expected=6)
        run("migrate", "MigrationStaged", 73)
        if Path(str(path) + "-copy").exists():
            raise RuntimeError("Premature migration")
        run("check", expected=6)
        run("migrate", "MigrationInstalled", 73)
        run("check-copy", expected=6)
        run("check", expected=6)
        print("two-ref migration before and after install passed", flush=True)
        for cut in ("MarkRun", "MarkMerge", "MarksReady", "FrameCopied", "PacksReady",
                    "SegmentInstalled", "IndexReady", "RootInstalled", "GenerationInstalled", "RefStaged"):
            run("repack", cut, 73)
            run("check", expected=6)
            print(cut, "old generation intact", flush=True)
        fence("reader")
        run("check", expected=4)
        fence("writer")
        run("sweep", "RetirementStarted", 73)
        run("check", expected=4)
        run("sweep", "PackDeleted", 73)
        run("check", expected=4)
        run("sweep", expected=1)
        run("sweep", expected=0)
        run("check", expected=4)
        print("reader and writer exclusion, lost ACK, retirement and partial deletion passed")


if __name__ == "__main__":
    os.environ["DOTNET_SYSTEM_IO_DISABLEFILELOCKING"] = "1"
    main(sys.argv[1])
