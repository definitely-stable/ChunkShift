"""Controlled disposable ext4 observer negatives; no simulated native EIO."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from contextlib import nullcontext

from integrated_crash_oracle import require, sha
from private_anchor_io import MAX_BYTES, inode, open_dir, owned
from lease_lifetime_cases import assert_no_children, contend
from reconciliation_negative_oracle import MODES, ERRORS, verify
from run_anchor_lease_lifetime import run_matrix
from run import ROOT, LAB


def flip(data, offset):
    return data[:offset] + bytes([data[offset] ^ 1]) + data[offset+1:]


def rehash_anchor(data, offset):
    body = flip(data[:-32], offset)
    return body + hashlib.sha256(b"ChunkShift.AnchorLab.Record.v1\0"+body).digest()


def prepare(mode, point, data, anchors):
    path = point / mode
    path.mkdir(mode=0o700)
    a, l = path/"anchor.lab", path/"intent.lab"
    peer = None
    if mode != "missing-anchor":
        a.write_bytes(anchors[1])
    if mode != "missing-ledger":
        l.write_bytes(data[:192])
    if mode == "residual-temp":
        (path/"anchor-1.tmp").write_bytes(anchors[1])
    elif mode == "corrupt-anchor":
        a.write_bytes(flip(anchors[1], 159))
    elif mode == "foreign-anchor":
        a.write_bytes(rehash_anchor(anchors[1], 16))
    elif mode == "corrupt-ledger":
        l.write_bytes(flip(data[:192], 191))
    elif mode == "partial-ledger":
        l.write_bytes(data[:191])
    elif mode == "ledger-behind":
        l.write_bytes(b"")
    elif mode == "ledger-ahead":
        l.write_bytes(data)
    elif mode == "tip-conflict":
        a.write_bytes(rehash_anchor(anchors[1], 88))
    elif mode == "unknown-name":
        (path/"unknown.lab").write_bytes(b"sentinel")
    elif mode == "two-temps":
        a.unlink()
        (path/"anchor-0.tmp").write_bytes(anchors[0])
        (path/"anchor-1.tmp").write_bytes(anchors[1])
    elif mode in ("symlink-anchor", "hardlink-anchor"):
        peer = point/(mode+"-peer.lab")
        peer.write_bytes(anchors[1])
        a.unlink()
        if mode == "symlink-anchor":
            a.symlink_to("../"+peer.name)
        else:
            os.link(peer, a)
    elif mode == "fifo-anchor":
        a.unlink()
        os.mkfifo(a, 0o600)
    elif mode == "oversized-anchor":
        a.write_bytes(anchors[1]+b"\0")
    elif mode == "oversized-ledger":
        l.write_bytes(bytes(MAX_BYTES+1))
    return path, peer


def metadata(p):
    s = p.lstat()
    return dict(inode=list(inode(s)), mode=s.st_mode, nlink=s.st_nlink,
                size=s.st_size, uid=s.st_uid, gid=s.st_gid,
                mtime_ns=s.st_mtime_ns, ctime_ns=s.st_ctime_ns)


def capture(path, peer, evidence, label):
    # Test fixture supervisor only, never follows the deliberately bad symlink
    # or opens a FIFO. All names and sizes are controlled by prepare().
    result = dict(directory=metadata(path), members={}, peer=None)
    def member(p, name):
        row = metadata(p)
        if stat.S_ISREG(row["mode"]):
            require(row["size"] <= MAX_BYTES+1, "fixture extent")
            with owned(os.open(p, os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)) as fd:
                require(list(inode(os.fstat(fd))) == row["inode"], "fixture inode changed")
                with os.fdopen(os.dup(fd), "rb") as stream:
                    data = stream.read(MAX_BYTES+2)
            require(len(data) == row["size"], "fixture read differs")
            row["sha256"] = sha(data)
            (evidence/(label+"-"+name+".bin")).write_bytes(data)
        elif stat.S_ISLNK(row["mode"]):
            row["target"] = os.readlink(p)
        else:
            require(stat.S_ISFIFO(row["mode"]), "unexpected fixture object")
        return row
    for p in sorted(path.iterdir()):
        result["members"][p.name] = member(p, p.name)
    if peer is not None:
        result["peer"] = member(peer, "external-peer")
    (evidence/(label+".json")).write_text(json.dumps(result), encoding="utf-8")
    return result


def case(mode, point, device, source, data, anchors, evidence):
    path, peer = prepare(mode, point, data, anchors)
    dev, ino = inode(path.stat())
    require(dev == device.stat().st_rdev, "fixture device differs")
    before = capture(path, peer, evidence, mode+"-before")
    label = mode+"-observer"
    with (owned(open_dir(path)) if mode == "held-lease" else nullcontext(None)) as holder:
        if holder is not None:
            fcntl.flock(holder, fcntl.LOCK_EX|fcntl.LOCK_NB)
            contend(path, evidence, mode+"-holder", "blocked")
        result = subprocess.run(
            [sys.executable, "-B", str(LAB/"reconciliation_observer.py"),
             str(path), str(evidence), label, str(dev), str(ino+1 if mode == "wrong-inode" else ino),
             "cd"*32, "ab"*32],
            cwd=ROOT, capture_output=True, text=True, timeout=30, close_fds=True)
        if holder is not None:
            contend(path, evidence, mode+"-holder-after", "blocked")
    (evidence/(label+".stdout")).write_text(result.stdout, encoding="utf-8")
    (evidence/(label+".stderr")).write_text(result.stderr, encoding="utf-8")
    after = capture(path, peer, evidence, mode+"-after")
    emitted = {}
    for role, name in (("anchor", "anchor.lab"), ("ledger", "intent.lab"),
                       ("temp", "anchor-1.tmp")):
        actual = evidence/(label+"-"+role+".bin")
        if actual.exists():
            expected = evidence/(mode+"-before-"+name+".bin")
            require(expected.exists() and actual.read_bytes() == expected.read_bytes(),
                    "observer bytes differ")
            emitted[role] = sha(actual.read_bytes())
    # No extra binary output accepted (including on rejection).
    require({p.name for p in evidence.glob(label+"-*.bin")} ==
            {label+"-"+role+".bin" for role in emitted}, "unexpected observer output")
    row = verify(mode, result.returncode, result.stdout, result.stderr, before, after,
                 emitted=emitted)
    assert_no_children(evidence, mode+"-after-observer")
    final = contend(path, evidence, mode+"-final", "acquired")
    return dict(mode=mode, returncode=result.returncode, observer=row,
                refusal=ERRORS.get(mode), emitted=emitted, unchanged=True,
                final_contention=final, authority="NONE", outcome="pass")


if __name__ == "__main__":
    run_matrix(MODES, case, evidence_name="repository-reconciliation-negative-evidence",
               qualification="reconciliation-observer-negative-only")
