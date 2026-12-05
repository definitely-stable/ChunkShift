"""Fresh integrated read-only observation, scoped to one owned hosted fixture."""
import fcntl
import json
import os
from pathlib import Path
import queue
import stat
import subprocess
import sys
import threading

from integrated_crash_oracle import require,sha
from private_anchor_io import (Identity, MAX_BYTES, RECORD_BYTES, READ_FLAGS, inode,
                               open_dir, owned, read_at, observation)
from lease_lifetime_cases import contend,fd_observation,assert_no_children,assert_only_owned_child
from integrated_pack_observation import Descriptor,PackRead,Verification,MAX_PACK_BYTES,observe
from intent_model import Binding
from run import ROOT,DLL

# Default entrypoint unchanged; the dedicated process-cut adapter selects
# exactly the existing canonical preparation basename.
PACK_NAME="pack.lab"


def names_at(lease):
    with owned(open_dir(".",dir_fd=lease)) as listing:
        require(inode(os.fstat(listing))==inode(os.fstat(lease)),"listing inode differs")
        names=[]
        with os.scandir(listing) as entries:
            for entry in entries:
                require(len(names)<3 and entry.name in ("anchor.lab","intent.lab",PACK_NAME),
                        "unexpected integrated namespace member")
                names.append("pack.lab" if entry.name==PACK_NAME else entry.name)
    return sorted(names)


def stamp(st):
    return (inode(st),st.st_mode,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def fd_fields(info):
    return {line.split(":",1)[0]:line.split(":",1)[1].strip()
            for line in info.splitlines() if ":" in line}


def verify_fd(fd,path,lease,evidence,label):
    parent=inode(os.fstat(lease))
    ident=inode(os.fstat(fd))
    # Compare actual mount IDs, not merely st_dev. Bind the child's fdinfo
    # to the observer's retained Pack and directory descriptors.
    parent_info=Path(f"/proc/self/fdinfo/{lease}").read_text(encoding="utf-8")
    retained_info=Path(f"/proc/self/fdinfo/{fd}").read_text(encoding="utf-8")
    (evidence/(label+"-retained-pack-fdinfo.txt")).write_text(retained_info,encoding="utf-8")
    lease_fields,retained_fields=fd_fields(parent_info),fd_fields(retained_info)
    retained_flags=int(retained_fields["flags"],8)
    require(retained_flags & os.O_CLOEXEC and retained_flags & os.O_ACCMODE==os.O_RDONLY and
            int(retained_fields["ino"])==ident[1] and int(lease_fields["ino"])==parent[1] and
            retained_fields["mnt_id"]==lease_fields["mnt_id"] and
            int(retained_fields["mnt_id"])>0 and retained_fields["pos"]=="0",
            "retained Pack and lease provenance differs")
    with subprocess.Popen(["dotnet",str(DLL),"pack-observation-fd",str(fd)],cwd=ROOT,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          text=True,encoding="utf-8",close_fds=True,pass_fds=(fd,)) as child:
        messages=queue.Queue()
        thread=threading.Thread(target=lambda:messages.put(child.stdout.readline()),daemon=True)
        thread.start()
        try:
            line=messages.get(timeout=60)
            thread.join(timeout=5)
            require(not thread.is_alive() and child.poll() is None,"verifier not parked")
            (evidence/(label+"-ready.json")).write_text(line,encoding="utf-8")
            marker=json.loads(line)
            proc=Path(f"/proc/{child.pid}/fd")
            info=(Path(f"/proc/{child.pid}/fdinfo")/str(fd)).read_text(encoding="utf-8")
            (evidence/(label+"-pack-fdinfo.txt")).write_text(info,encoding="utf-8")
            fields=fd_fields(info)
            flags=int(fields["flags"],8)
            mount=int(fields["mnt_id"])
            require(marker==dict(kind="pack-verifier-ready",pid=child.pid,fd=fd,
                    inode=ident[1],major=os.major(ident[0]),minor=os.minor(ident[0]),mount=mount)
                    and inode((proc/str(fd)).stat())==ident and os.readlink(proc/str(fd))==str(path/PACK_NAME)
                    and flags & os.O_CLOEXEC and flags & os.O_ACCMODE==os.O_RDONLY
                    and fields["mnt_id"]==retained_fields["mnt_id"]
                    and fields["ino"]==retained_fields["ino"] and fields["pos"]==retained_fields["pos"],
                    "inherited verifier descriptor differs")
            # No directory lease inherited by the verifier (the observer
            # remains the sole lease holder). Capture actual fd inventory.
            inventory={}
            for entry in proc.iterdir():
                try:
                    value=entry.stat()
                    inventory[entry.name]=dict(inode=list(inode(value)),target=os.readlink(entry))
                    require(inode(value)!=parent,"verifier inherited directory lease")
                except FileNotFoundError:
                    # Runtime threads may open/close unrelated descriptors.
                    require(entry.name!=str(fd),"verifier lost inherited Pack fd")
            require(str(fd) in inventory,"missing verifier fd inventory")
            (evidence/(label+"-fd-inventory.json")).write_text(json.dumps(inventory),encoding="utf-8")
            observed,cloexec=fd_observation(os.getpid(),lease,path,evidence,label+"-lease")
            require(tuple(observed)==parent and cloexec,"lease differs during verifier")
            contend(path,evidence,label+"-held","blocked")
            (evidence/(label+"-release.txt")).write_bytes(b"verify\n")
            tail,err=child.communicate("verify\n",timeout=60)
            (evidence/(label+".stdout")).write_text(tail,encoding="utf-8")
            (evidence/(label+".stderr")).write_text(err,encoding="utf-8")
            require(child.returncode==0 and err=="","actual Pack verifier failed")
            row=json.loads(tail)
            require(row["kind"]=="pack-verified" and row["pid"]==child.pid and row["fd"]==fd and
                    row["inode"]==ident[1] and row["major"]==os.major(ident[0]) and
                    row["minor"]==os.minor(ident[0]) and row["mount"]==mount and
                    row["reader_closed"] is True,"actual verifier identity differs")
            return row
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=30)
            thread.join(timeout=5)
            # Preserve original output even if the handshake failed, rather
            # than losing the only verifier diagnostic on a failed case.
            if not (evidence/(label+".stderr")).exists():
                (evidence/(label+".stderr")).write_text(child.stderr.read(),encoding="utf-8")
            if not thread.is_alive() and not (evidence/(label+"-ready.json")).exists():
                try:
                    pending=messages.get_nowait()
                except queue.Empty:
                    pending=""
                (evidence/(label+"-ready.json")).write_text(pending,encoding="utf-8")


def read_pack(lease,path,evidence,label,owner,*,owned_provider=None):
    try:
        fd=os.open(PACK_NAME,READ_FLAGS,dir_fd=lease)
    except FileNotFoundError:
        return (None,None),PackRead(observation(None),Verification.NOT_ATTEMPTED,None,False),None
    with owned(fd):
        st=os.fstat(fd)
        ident=inode(st)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
                st.st_dev==os.fstat(lease).st_dev and 0<st.st_size<=MAX_PACK_BYTES,
                "unexpected Pack type, link, mount or extent")
        row=verify_fd(fd,path,lease,evidence,label)
        # Re-read from the same still-held file description after the
        # verifier closes its inherited copy; no pathname reopen.
        os.lseek(fd,0,os.SEEK_SET)
        data=bytearray()
        while len(data)<=MAX_PACK_BYTES:
            part=os.read(fd,min(65536,MAX_PACK_BYTES+1-len(data)))
            if not part:
                break
            data.extend(part)
        require(len(data)==st.st_size and stamp(os.fstat(fd))==stamp(st) and
                stamp(os.stat(PACK_NAME,dir_fd=lease,follow_symlinks=False))==stamp(st),
                "Pack changed during verification")
        descriptor=Descriptor(row["pack_id"],row["digest"],row["length"],row["suite"],row["frames"])
        require(row["digest"]==sha(data) and row["length"]==len(data),"verifier bytes differ")
        raw=bytes(data)
        pack=PackRead(observation(raw),Verification.VERIFIED,descriptor,ident==owner)
    if owned_provider is None:
        assert_no_children(evidence,label+"-after-verifier")
    else:
        assert_only_owned_child(evidence,label+"-after-verifier",owned_provider)
    return (raw,ident),pack,row


def snapshot(lease,path,evidence,label,owner,*,owned_provider=None):
    names=names_at(lease)
    anchor=read_at(lease,"anchor.lab",RECORD_BYTES,missing=True)
    ledger=read_at(lease,"intent.lab",MAX_BYTES,missing=True)
    # Preserve the original invocation and zero-child invariant for every
    # existing caller. Only the dedicated live-source composition supplies
    # the exact owned Popen object.
    if owned_provider is None:
        physical,pack,receipt=read_pack(lease,path,evidence,label,owner)
    else:
        physical,pack,receipt=read_pack(lease,path,evidence,label,owner,
                                       owned_provider=owned_provider)
    values={"anchor.lab":anchor,"intent.lab":ledger,"pack.lab":physical}
    require(names==sorted(n for n,v in values.items() if v[0] is not None),"namespace membership changed")
    return names,values,pack,receipt


def main(*, unlock_control=False):
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    path,evidence,label,dev,ino,repo,lid,tx,pack_id,digest,length,owner_ino=sys.argv[1:]
    path,evidence=Path(path),Path(evidence)
    expected=int(dev),int(ino)
    owner=int(dev),int(owner_ino)
    identity=Identity(bytes.fromhex(repo),bytes.fromhex(lid))
    binding=Binding(tx,pack_id,digest,int(length))
    with owned(open_dir(path)) as lease:
        require(inode(os.fstat(lease))==expected,"wrong namespace")
        fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        observed,cloexec=fd_observation(os.getpid(),lease,path,evidence,label)
        require(tuple(observed)==expected and cloexec,"observer lease differs")
        contend(path,evidence,label+"-held","blocked")
        first=snapshot(lease,path,evidence,label+"-first",owner)
        # Negative control only: this deliberately violates the lease contract
        # while leaving every fixture byte intact. Normal entrypoint never enables it.
        if unlock_control:
            fcntl.flock(lease,fcntl.LOCK_UN)
            fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        second=snapshot(lease,path,evidence,label+"-second",owner)
        require(first[:3]==second[:3] and inode(os.fstat(lease))==inode(path.stat())==expected,
                "unstable integrated snapshot")
        # Archive the actual separately read snapshot bytes, not a copied
        # first snapshot. These are supervisor evidence, not publication.
        snapshots=[]
        for phase,snap in (("first",first),("second",second)):
            observed_files={}
            for n,(data,ident) in snap[1].items():
                if data is not None:
                    with (evidence/(f"snapshot-{label}-{phase}-{n}.bin")).open("xb") as out:
                        out.write(data)
                    observed_files[n]=dict(bytes=len(data),sha256=sha(data),inode=list(ident))
            snapshots.append(dict(phase=phase,names=snap[0],files=observed_files))
        (evidence/(f"snapshot-{label}.json")).write_text(json.dumps(snapshots),encoding="utf-8")
        names,values,pack,_=first
        verdict=observe(identity,observation(values["anchor.lab"][0]),observation(values["intent.lab"][0]),
                        observation(None),binding,pack,stable_exclusive=True)
        files={}
        for n,(data,ident) in values.items():
            if data is not None:
                with (evidence/(label+"-"+n+".bin")).open("xb") as out:
                    out.write(data)
                files[n]=dict(bytes=len(data),sha256=sha(data),inode=list(ident))
        row=dict(pid=os.getpid(),lease_fd=lease,directory_inode=observed,cloexec=cloexec,
                 names=names,files=files,owned=pack.owned,stable_twice=True,contention="blocked",
                 pair=verdict.pair.name,verdict=verdict.verdict.name,authority=verdict.authority,
                 snapshots=snapshots,verifiers=[s[3] for s in (first,second) if s[3] is not None])
    row["lease_closed"]=True
    print(json.dumps(row))


if __name__=="__main__":
    main()
