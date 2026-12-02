"""Hosted-only anchor journal EIO lab; separate temporary and parent barrier matrices."""
import json
import stat
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from directory_eio_oracle import BLOCK, SIZE, SECTORS, journal_extents, journal_table, journal_bytes
from run_directory_eio import mount_rw, qualify_mount, observed_unmount
from run_ext4_read_eio import switch
from run_integrated_fsync_eio import switch_live
from integrated_crash_oracle import require, sha
from anchor_temp_eio_oracle import marker_check,result_check,trace_check
from run import ROOT, LAB, digest
from private_anchor_io import inode,owned,open_dir,read_at,RECORD_BYTES,MAX_BYTES
from lease_lifetime_cases import enable_subreaper,assert_no_children,fd_observation,contend
sys.path.insert(0,str(ROOT/"tools/repository-preflight"))
from intent_model import Binding,Kind,Record
from intent_framing import encode_history
from anchor_framing import Identity,Record as AnchorRecord,encode as encode_anchor


def traced(point,device,source,fixture,anchors,evidence,label,fault,arm,*,parent_barrier=False):
    path=point/label
    prefix=evidence/(label+"-trace")
    command=["strace","-ff","-ttt","-yy","-s","4096","-qq",
             "-e","trace=openat,close,write,read,fsync,fdatasync,pwrite64,renameat,renameat2,flock",
             "-o",str(prefix),sys.executable,"-B",str(LAB/"anchor_temp_eio_controller.py"),
             str(point),label,str(source),str(device.stat().st_rdev)]
    if parent_barrier:
        command.append("--parent-barrier")
    with (evidence/(label+".stderr")).open("x",encoding="utf-8") as stderr:
        with subprocess.Popen(command,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=stderr,text=True,encoding="utf-8",start_new_session=True,
                              env=dict(os.environ,LC_ALL="C")) as child:
            q=queue.Queue()
            reader=threading.Thread(target=lambda:q.put(child.stdout.readline()),daemon=True)
            reader.start()
            try:
                line=q.get(timeout=90)
                reader.join(timeout=5)
                require(not reader.is_alive() and child.poll() is None,"controller not parked")
                (evidence/(label+"-checkpoint.json")).write_text(line,encoding="utf-8")
                marker=json.loads(line)
                marker_check(marker,label,fixture,parent_barrier=parent_barrier)
                pid=marker["pid"]; worker=marker["worker_pid"]
                status=Path(f"/proc/{pid}/status").read_text()
                wstatus=Path(f"/proc/{worker}/status").read_text()
                require(os.getpgid(pid)==os.getpgid(worker)==child.pid and
                        any(l.split()==["TracerPid:",str(child.pid)] for l in status.splitlines()) and
                        any(l.split()==["PPid:",str(pid)] for l in wstatus.splitlines()),
                        "wrong owned tracee/worker")
                ci,_=fd_observation(pid,marker["lease_fd"],path,evidence,label+"-controller")
                wi,clo=fd_observation(worker,marker["lease_fd"],path,evidence,label+"-worker")
                parent_ref=Path(f"/proc/{pid}/fd/{marker['parent_fd']}")
                pi=list(inode(parent_ref.stat()))
                require(ci==wi==pi==list(inode(path.stat())) and clo and
                        os.readlink(parent_ref)==str(path),"lease or operation parent differs")
                (evidence/(label+"-identity.json")).write_text(json.dumps(dict(
                    controller_pid=pid,worker_pid=worker,tracer_pid=child.pid,
                    controller_inode=ci,worker_inode=wi,parent_inode=pi,
                    worker_cloexec=clo)),encoding="utf-8")
                contend(path,evidence,label+"-initial","blocked")
                with owned(open_dir(path)) as fd:
                    before,prior_inode=read_at(fd,"anchor.lab",RECORD_BYTES)
                    ledger,_=read_at(fd,"intent.lab",MAX_BYTES)
                    pending,pending_inode=read_at(fd,"anchor-1.tmp",RECORD_BYTES,missing=True)
                require(before==anchors[0] and ledger==fixture[:192] and
                        sorted(p.name for p in path.iterdir())==
                        (["anchor-1.tmp","anchor.lab","intent.lab"] if parent_barrier else ["anchor.lab","intent.lab"]),
                        "prior anchor/ledger differs")
                require(pending==(anchors[1] if parent_barrier else None),"pre-install temporary bytes differ")
                if parent_barrier:
                    require(pending_inode is not None and prior_inode!=pending_inode and
                            prior_inode[0]==pending_inode[0]==pi[0],"pre-install inode differs")
                    (evidence/(label+"-before-temp.bin")).write_bytes(pending)
                    (evidence/(label+"-before-inodes.json")).write_text(json.dumps(dict(
                        prior=list(prior_inode),temporary=list(pending_inode))),encoding="utf-8")
                (evidence/(label+"-prior-anchor.bin")).write_bytes(before)
                (evidence/(label+"-prior-ledger.bin")).write_bytes(ledger)
                arm()
                require(child.poll() is None,"child exited before release")
                child.stdin.write("continue\n");child.stdin.flush()
                stdout,_=child.communicate(timeout=90)
                (evidence/(label+"-result.json")).write_text(stdout,encoding="utf-8")
                require(child.returncode==0,"controller failed: "+(evidence/(label+".stderr")).read_text(encoding="utf-8",errors="replace")[-4000:])
                row=json.loads(stdout);result_check(row,label,fixture,parent_barrier=parent_barrier)
                syscalls=trace_check(Path(str(prefix)+"."+str(pid)).read_text(),path,
                                     marker["parent_fd"],marker["lease_fd"],fault,parent_barrier=parent_barrier)
            finally:
                if child.poll() is None:
                    os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=30)
                reader.join(timeout=5)
    assert_no_children(evidence,label+"-after")
    contend(path,evidence,label+"-final","acquired")
    temp_fault=fault and not parent_barrier
    with owned(open_dir(path)) as fd:
        current,installed_inode=read_at(fd,"anchor.lab",RECORD_BYTES)
        after,_=read_at(fd,"intent.lab",MAX_BYTES)
        temp=os.stat("anchor-1.tmp",dir_fd=fd,follow_symlinks=False) if temp_fault else None
    names=sorted(p.name for p in path.iterdir())
    require(current==anchors[0 if temp_fault else 1] and after==fixture[:192] and
            names==(["anchor-1.tmp","anchor.lab","intent.lab"] if temp_fault else ["anchor.lab","intent.lab"]),
            "post-operation namespace differs")
    if temp_fault:
        require(stat.S_ISREG(temp.st_mode) and temp.st_nlink==1 and
                temp.st_dev==path.stat().st_dev and temp.st_size==160,"fault temp metadata differs")
    (evidence/(label+"-after-anchor.bin")).write_bytes(current)
    (evidence/(label+"-after-ledger.bin")).write_bytes(after)
    output=dict(marker=marker,result=row,syscalls=syscalls,names=names,
                temp_size=temp.st_size if temp_fault else None,authority="NONE",outcome="pass")
    if parent_barrier:
        require(installed_inode==pending_inode and installed_inode!=prior_inode,"installed inode differs")
        output["inodes"]=dict(prior=list(prior_inode),temporary=list(pending_inode),installed=list(installed_inode))
        (evidence/(label+"-after-inodes.json")).write_text(json.dumps(output["inodes"]),encoding="utf-8")
    return output


def case(root,evidence,source,fixture,anchors,*,parent_barrier=False):
    suite="anchor"
    work = Path(tempfile.mkdtemp(prefix="chunkshift-anchor-temp-eio-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    token = "CHUNKSHIFT-ATEMP-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = False
    mount_attempted = mounted = False
    transition = active_fault = False
    observed = None
    unmount_attempted=False
    subreaper_active=False
    try:
        with image.open("xb") as stream:
            stream.truncate(SIZE)
        loop_attempted = True
        loop = run("sudo", "losetup", "--find", "--show", "--nooverlap", image)
        identity = owned_loop(loop, image)
        linear = f"0 {SECTORS} linear {identity} 0"
        mapper_attempted = True
        run("sudo", "dmsetup", "create", name, "--uuid", token, "--table", linear)
        created = True
        device = owned_mapper(name, token)
        require(int(run("sudo", "blockdev", "--getsize64", device)) == SIZE, "mapper extent")
        table(name, linear)
        require(not os.path.ismount(point), "unexpected mount")
        run("sudo", "mkfs.ext4", "-F", "-q", "-b", str(BLOCK), "-m", "0",
            "-J", "size=4", "-O", "^fast_commit", "-e", "remount-ro",
            "-E", "lazy_itable_init=0,lazy_journal_init=0", device)
        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        qualify_mount(point, device, name, token, evidence, suite + "-control")
        run("sudo", "chown", f"{os.getuid()}:{os.getgid()}", "--", point)
        assert_no_children(evidence,"before-subreaper")
        enable_subreaper()
        subreaper_active=True
        assert_no_children(evidence,"after-subreaper")
        control = traced(point,device,source,fixture,anchors,evidence,"control",False,lambda:None,parent_barrier=parent_barrier)
        unmount_attempted=True
        observed_unmount(point, device)
        mounted = mount_attempted = False
        unmount_attempted=False
        header = run("dumpe2fs", "-h", image)
        inode = run("debugfs", "-R", "stat <8>", image)
        (evidence / (suite + "-superblock.txt")).write_text(header + "\n", encoding="utf-8")
        (evidence / (suite + "-journal-inode.txt")).write_text(inode + "\n", encoding="utf-8")
        extents = journal_extents(header, inode)
        before_journal = journal_bytes(image.read_bytes(), extents)
        require(before_journal[:4] == bytes.fromhex("c03b3998"), "journal magic differs")
        fault = journal_table(identity, extents)
        (evidence / (suite + "-journal-before.bin")).write_bytes(before_journal)
        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        qualify_mount(point, device, name, token, evidence, suite + "-fault")
        require(not (point/"fault").exists(),"fault namespace already exists")

        def arm():
            nonlocal transition, active_fault, observed
            (evidence/"fault-planned-table.txt").write_text(fault+"\n",encoding="utf-8")
            transition = True
            observed = switch_live(point, device, name, token, linear, fault)
            transition = False
            active_fault = True
            (evidence/"fault-active-table.txt").write_text(observed+"\n",encoding="utf-8")

        assert_no_children(evidence,"fault-before")
        failed = traced(point,device,source,fixture,anchors,evidence,"fault",True,arm,parent_barrier=parent_barrier)
        require(active_fault and observed is not None, "fault not activated")
        unmount_attempted=True
        options = observed_unmount(point, device)
        mounted = mount_attempted = False
        unmount_attempted=False
        after_journal = journal_bytes(image.read_bytes(), extents)
        (evidence / (suite + "-journal-after.bin")).write_bytes(after_journal)
        transition = True
        restored = switch(point, name, token, fault, linear)
        transition = False
        active_fault = False
        # Never mount/replay the failed filesystem after restoring mapping.
        require(source.read_bytes()==fixture,"source mutated")
        row = dict(suite=suite, source_sha256=sha(fixture), control=control, failure=failed,
                   journal_extents=extents, journal_blocks=sum(n for _, _, n in extents),
                   journal_before_sha256=sha(before_journal), journal_after_sha256=sha(after_journal),
                   linear=linear, fault_table=observed, restored_table=restored,
                   final_mount_options=options, authority="NONE", outcome="pass")
    finally:
        # Even on a trace/marker exception, do not unmount or restore while
        # an unknown controller/worker child may still hold the lease.
        if subreaper_active:
            assert_no_children(evidence,"cleanup-before")
        require(not transition, "ambiguous mapper transition; fixture retained")
        require(not mount_attempted or mounted, "ambiguous mount; fixture retained")
        if mounted:
            require(not unmount_attempted,"ambiguous unmount; retain fixture")
            require(owned_mapper(name, token) == device, "cleanup mapper changed")
            unmount_attempted=True
            observed_unmount(point, device)
            mounted=mount_attempted=False
            unmount_attempted=False
        require(not os.path.ismount(point), "mount still active")
        require(not loop_attempted or loop is not None, "ambiguous loop; fixture retained")
        require(not mapper_attempted or created, "ambiguous mapper; fixture retained")
        if active_fault:
            switch(point, name, token, fault, linear)
            active_fault=False
        require(not loop_attempted or loop is not None,"ambiguous loop; retain fixture")
        require(not mapper_attempted or created,"ambiguous mapper; retain fixture")
        if created:
            owned_mapper(name, token)
            run("sudo", "dmsetup", "remove", name)
        if loop is not None:
            owned_loop(loop, image)
            run("sudo", "losetup", "--detach", loop)
            require(not run("sudo", "losetup", "--associated", image), "loop still associated")
        image.unlink(missing_ok=True)
        point.rmdir()
        work.rmdir()
    row["cleanup"] = "confirmed"
    return row


def main(*,parent_barrier=False):
    require(type(parent_barrier) is bool,"unknown boundary")
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT!=root and ROOT not in root.parents and not run("git","-C",ROOT,"status","--porcelain"),"unsafe checkout")
    require(all(shutil.which(x) for x in ("strace","debugfs","dumpe2fs","mkfs.ext4")),"missing tools")
    boundary="parent" if parent_barrier else "temp"
    evidence=root/f"repository-anchor-{boundary}-eio-evidence"
    evidence.mkdir()
    lid=bytes.fromhex("ab"*32);identity=Identity(bytes.fromhex("cd"*32),lid)
    binding=Binding("01"*32,"02"*32,"03"*32,65850)
    records=(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding))
    fixture,_=encode_history(lid,records)
    anchors=[encode_anchor(AnchorRecord(identity,encode_history(lid,records[:n])[1])) for n in range(3)]
    source=evidence/"fixture.bin";source.write_bytes(fixture)
    (evidence/"manifest.json").write_text(json.dumps(dict(commit=run("git","-C",ROOT,"rev-parse","HEAD"),
        machine=os.uname().machine,kernel=os.uname().release,sdk=run("dotnet","--version"),
        qualification=f"anchor-{boundary}-journal-eio-only",fixture_sha256=sha(fixture))),encoding="utf-8")
    try:
        build_log=evidence/"build.log"
        try:
            with build_log.open("x",encoding="utf-8") as log:
                subprocess.run(["dotnet","build",str(LAB/"ChunkShift.Repository.CrashLab.csproj"),"-c","Release","--disable-build-servers"],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        except subprocess.CalledProcessError:
            print(build_log.read_text(encoding="utf-8",errors="replace"),file=sys.stderr,flush=True)
            raise
        result=case(root,evidence,source,fixture,anchors,parent_barrier=parent_barrier)
        (evidence/"result.json").write_text(json.dumps(result),encoding="utf-8")
        print(f"Anchor {boundary} journal EIO: control/fault PASS; no durability authority")
    finally:
        with (evidence/"sha256.txt").open("x",encoding="utf-8") as out:
            for p in sorted(evidence.iterdir()):
                if p.is_file() and p.name!="sha256.txt":
                    out.write(f"{digest(p)}  {p.name}\n")


if __name__=="__main__":
    main()
