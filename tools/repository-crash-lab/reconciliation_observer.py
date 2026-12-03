"""Fresh, read-only observation of an existing private lab namespace.

No virgin admission, Session, worker, repair, replay or trusted-current read.
Trusted cooperative namespace and process-only failure scope.
"""
import fcntl
import json
import os
from pathlib import Path
import re
import sys

from integrated_crash_oracle import require, sha
from private_anchor_io import (Identity, MAX_BYTES, RECORD_BYTES, inode, open_dir,
                               owned, read_at, observation)
from lease_lifetime_cases import contend, fd_observation
from reconciliation_observation import classify


def names_at(fd):
    names = []
    # Fresh directory description per enumeration, not a dup sharing
    # the lease fd's directory offset. Keep the original flock held.
    with owned(open_dir(".", dir_fd=fd)) as listing:
        require(inode(os.fstat(listing)) == inode(os.fstat(fd)), "listing inode differs")
        with os.scandir(listing) as entries:
            for entry in entries:
                require(len(names) < 3, "unexpected namespace extent")
                names.append(entry.name)
    names.sort()
    require(all(n in ("anchor.lab", "intent.lab") or
                re.fullmatch(r"anchor-[01]\.tmp", n) for n in names),
            "unexpected namespace member")
    temps = [n for n in names if n.endswith(".tmp")]
    require(len(temps) <= 1, "ambiguous temporary names")
    return names, temps[0] if temps else None


def snapshot(fd):
    names, temp = names_at(fd)
    current = read_at(fd, "anchor.lab", RECORD_BYTES, missing=True)
    ledger = read_at(fd, "intent.lab", MAX_BYTES, missing=True)
    pending = read_at(fd, temp, RECORD_BYTES) if temp else (None, None)
    require(("anchor.lab" in names) == (current[0] is not None) and
            ("intent.lab" in names) == (ledger[0] is not None), "name changed")
    return names, temp, current, ledger, pending


def main(*, between_snapshots=None):
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.getuid() != 0,
            "hosted only")
    path, evidence, label, device, expected_ino, repo, lid = sys.argv[1:]
    path, evidence = Path(path), Path(evidence)
    identity = Identity(bytes.fromhex(repo), bytes.fromhex(lid))
    expected = (int(device), int(expected_ino))
    with owned(open_dir(path)) as lease:
        require(inode(os.fstat(lease)) == expected, "wrong namespace")
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        observed, cloexec = fd_observation(os.getpid(), lease, path, evidence, label)
        require(tuple(observed) == expected and cloexec, "observer lease differs")
        contend(path, evidence, label+"-held", "blocked")
        first = snapshot(lease)
        if between_snapshots is not None:
            between_snapshots(lease, first)
        second = snapshot(lease)
        require(first == second and inode(os.fstat(lease)) == inode(path.stat()) == expected,
                "unstable snapshot")
        names, temp, current, ledger, pending = first
        result = classify(identity, observation(current[0]), observation(ledger[0]),
                          observation(pending[0]), stable_exclusive=True)
        files = {}
        for role, value in (("anchor", current), ("ledger", ledger), ("temp", pending)):
            data, ident = value
            if data is not None:
                (evidence / f"{label}-{role}.bin").write_bytes(data)
            files[role] = None if data is None else dict(
                bytes=len(data), sha256=sha(data), inode=list(ident))
        row = dict(pid=os.getpid(), lease_fd=lease, directory_inode=observed,
                   cloexec=cloexec, names=names, temp_name=temp, files=files,
                   stable_twice=True, contention="blocked", verdict=result.name,
                   authority="NONE")
    # No explicit LOCK_UN and no namespace mutation. Return only after close.
    row["lease_closed"] = True
    print(json.dumps(row))


if __name__ == "__main__":
    main()
