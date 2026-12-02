"""Hosted-only private ext4 capability; no anchor, recovery or durability claim."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from directory_eio_oracle import BLOCK, SIZE, SECTORS
from run_directory_eio import mount_rw, qualify_mount, observed_unmount
from integrated_crash_oracle import require, sha
from run import ROOT, LAB, DLL, digest, invoke
from lease_lifetime_cases import enable_subreaper, assert_no_children, case
from lease_lifetime_oracle import MODES

sys.path.insert(0, str(ROOT / "tools/repository-preflight"))
from intent_model import Binding, Kind, Record
from intent_framing import encode_history, scan, ScanState
from anchor_framing import Identity, Record as AnchorRecord, encode as encode_anchor


def main():
    run_matrix(MODES,lambda mode,point,device,source,data,anchors,evidence:
               case(mode,point,device,source,data,anchors[0],evidence),
               evidence_name="repository-anchor-lease-lifetime-evidence",
               qualification="anchor-lease-lifetime-only")


def run_matrix(modes,run_case,*,evidence_name,qualification):
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.getuid() != 0,
            "restricted to unprivileged hosted Linux")
    root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT != root and ROOT not in root.parents and
            not run("git", "-C", ROOT, "status", "--porcelain"), "unsafe or dirty checkout")
    evidence = root / evidence_name
    evidence.mkdir()
    ledger_id = bytes.fromhex("ab"*32)
    binding = Binding("01"*32,"02"*32,"03"*32,65850)
    records = (Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding))
    data, anchor = encode_history(ledger_id,records)
    source = evidence / "fixture.bin"
    source.write_bytes(data)
    (evidence / "manifest.json").write_text(json.dumps(dict(
        commit=run("git","-C",ROOT,"rev-parse","HEAD"), machine=os.uname().machine,
        kernel=os.uname().release, sdk=run("dotnet","--version"), ledger_id=ledger_id.hex(),
        fixture_sha256=sha(data), repository_id="cd"*32, qualification=qualification),indent=2),encoding="utf-8")
    work = Path(tempfile.mkdtemp(prefix="chunkshift-lease-",dir=root))
    image,point = work/"backing.img",work/"mount"
    point.mkdir()
    token = "CHUNKSHIFT-LEASE-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = mount_attempted = mounted = False
    rows = []
    unmount_attempted = False
    try:
        build_log=evidence/"build.log"
        try:
            with build_log.open("x",encoding="utf-8") as log:
                subprocess.run(["dotnet","build",str(LAB/"ChunkShift.Repository.CrashLab.csproj"),"-c","Release","--disable-build-servers"],
                               cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        except subprocess.CalledProcessError:
            print(build_log.read_text(encoding="utf-8",errors="replace"),file=sys.stderr,flush=True)
            raise
        with image.open("xb") as stream:
            stream.truncate(SIZE)
        loop_attempted = True
        loop = run("sudo","losetup","--find","--show","--nooverlap",image)
        identity = owned_loop(loop,image)
        linear = f"0 {SECTORS} linear {identity} 0"
        mapper_attempted = True
        run("sudo","dmsetup","create",name,"--uuid",token,"--table",linear)
        created = True
        device = owned_mapper(name,token)
        require(int(run("sudo","blockdev","--getsize64",device)) == SIZE,"mapper extent")
        table(name,linear)
        run("sudo","mkfs.ext4","-F","-q","-b",str(BLOCK),"-m","0","-J","size=4",
            "-O","^fast_commit","-e","remount-ro","-E","lazy_itable_init=0,lazy_journal_init=0",device)
        mount_attempted = True
        mount_rw(point,device)
        mounted = True
        qualify_mount(point,device,name,token,evidence,"ledger")
        run("sudo","chown",f"{os.getuid()}:{os.getgid()}","--",point)
        anchor_identity=Identity(bytes.fromhex("cd"*32),ledger_id)
        anchors=[encode_anchor(AnchorRecord(anchor_identity,encode_history(ledger_id,records[:n])[1]))
                 for n in range(3)]
        # The isolated subreaper must not adopt compiler/MSBuild servers or
        # preparation helpers. Activate only after all build/mount setup.
        assert_no_children(evidence,"before-subreaper")
        enable_subreaper()
        assert_no_children(evidence,"after-subreaper")
        for mode in modes:
            assert_no_children(evidence,mode+"-before")
            rows.append(run_case(mode,point,device,source,data,anchors,evidence))
            require(source.read_bytes()==data,"fixture changed")
        unmount_attempted = True
        observed_unmount(point,device)
        mounted = mount_attempted = False
    finally:
        try:
            require(not mount_attempted or mounted,"ambiguous mount; retain fixture")
            if mounted:
                require(not unmount_attempted,"ambiguous unmount; retain fixture, no retry")
                require(owned_mapper(name,token) == device,"cleanup mapper changed")
                observed_unmount(point,device)
            require(not os.path.ismount(point),"mount active")
            require(not loop_attempted or loop is not None,"ambiguous loop; retain fixture")
            require(not mapper_attempted or created,"ambiguous mapper; retain fixture")
            if created:
                owned_mapper(name,token)
                run("sudo","dmsetup","remove",name)
            if loop is not None:
                owned_loop(loop,image)
                run("sudo","losetup","--detach",loop)
                require(not run("sudo","losetup","--associated",image),"loop still associated")
            image.unlink(missing_ok=True)
            point.rmdir()
            work.rmdir()
            (evidence/"cases.jsonl").write_text("".join(json.dumps(dict(r,cleanup="confirmed"))+"\n" for r in rows),
                                               encoding="utf-8")
        finally:
            with (evidence/"sha256.txt").open("x",encoding="utf-8") as out:
                for p in sorted(evidence.iterdir()):
                    if p.is_file() and p.name != "sha256.txt":
                        out.write(f"{digest(p)}  {p.name}\n")
    require(len(rows)==len(modes),"incomplete case matrix")
    print(f"{qualification}: {len(rows)}/{len(modes)} PASS; process-only capability")


if __name__ == "__main__":
    main()
