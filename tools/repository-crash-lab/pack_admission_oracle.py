"""Independent bounded physical admission contract, before full reader."""
import re
import os
import stat
from integrated_crash_oracle import require,sha

MAX=4*1024*1024
CASES=("exact","symlink","dangling-symlink","hardlink","fifo","directory","empty","oversized")
MODES=tuple(s+"-"+n for s in ("sha256","blake3") for n in CASES)
ELOOP="OSError: [Errno 40] Too many levels of symbolic links: 'pack.lab'"
ADMISSION="ValueError: unexpected Pack type, link, mount or extent"
TYPES={"hardlink":"S_IFREG","fifo":"S_IFIFO","directory":"S_IFDIR",
       "empty":"S_IFREG","oversized":"S_IFREG"}


def check_fixture(name,before,after,raw):
    require(name in CASES[1:] and before==after,"wrong or changed admission fixture")
    require(set(before["members"])=={"anchor.lab","intent.lab","pack.lab"},"wrong fixture names")
    m=before["members"]["pack.lab"]; peer=before["peer"]; parent=before["directory"]
    require(m["inode"][0]==parent["inode"][0],"different fixture device")
    if name in ("symlink","dangling-symlink"):
        require(stat.S_ISLNK(m["mode"]) and m["nlink"]==1 and
                m["target"]=="../"+before["peer_name"],"wrong symlink fixture")
        if name=="symlink":
            require(peer is not None and stat.S_ISREG(peer["mode"]) and peer["nlink"]==1 and
                    peer["sha256"]==sha(raw) and peer["size"]==len(raw) and
                    m["inode"]!=peer["inode"],"wrong symlink peer")
        else:
            require(peer is None,"dangling peer unexpectedly exists")
    elif name=="hardlink":
        require(peer==m and stat.S_ISREG(m["mode"]) and m["nlink"]==2 and
                m["size"]==len(raw) and m["sha256"]==sha(raw),"wrong hardlink fixture")
    elif name=="fifo":
        require(peer is None and stat.S_ISFIFO(m["mode"]) and m["nlink"]==1,"wrong FIFO fixture")
    elif name=="directory":
        require(peer is None and stat.S_ISDIR(m["mode"]) and m["entries"]==[],"wrong directory fixture")
    else:
        size=0 if name=="empty" else MAX+1
        require(peer is None and stat.S_ISREG(m["mode"]) and m["nlink"]==1 and
                m["size"]==size and m["sha256"]==sha(bytes(size)),"wrong extent fixture")
    return m


def stat_witness(call,name,m):
    require(name in TYPES and re.search(r"\s+= 0$",call),"missing successful descriptor stat")
    # Full stat fields from strace -e abbrev=!fstat,newfstatat,statx.
    # Do not accept a generic abbreviated type check instead of the inode,
    # nlink and extent of the actual opened object.
    def field(key):
        matches=re.findall(r"\b"+key+r"=(\d+)(?:,|})",call)
        require(len(matches)==1,"missing or ambiguous stat field "+key)
        return int(matches[0])
    typ=re.findall(r"\bst_mode=(S_IF[A-Z]+)(?:\||,)",call)
    dev=re.findall(r"\bst_dev=makedev\((0x[0-9a-f]+|\d+), (0x[0-9a-f]+|\d+)\)",call)
    require(typ==[TYPES[name]] and len(dev)==1 and
            tuple(int(x,0) for x in dev[0])==(os.major(m["inode"][0]),os.minor(m["inode"][0])) and
            field("st_ino")==m["inode"][1] and field("st_nlink")==m["nlink"] and
            field("st_size")==m["size"],"descriptor stat differs from controlled fixture")


def check_refusal(name,code,out,err,emitted,proof,m):
    require(name in CASES[1:] and code==1 and out=="" and not emitted,"admission emitted or succeeded")
    expected=ELOOP if name in ("symlink","dangling-symlink") else ADMISSION
    lines=err.splitlines()
    require(bool(lines) and lines[0]=="Traceback (most recent call last):" and
            lines[-1]==expected and "in read_pack" in err,"wrong admission refusal")
    require(proof["continuous"] is True and len(proof["phases"])==1,"wrong admission lease proof")
    phase=proof["phases"][0]
    require(phase["admission"]==name and phase["reads"]==[],"wrong admission phase")
    if name in ("symlink","dangling-symlink"):
        require(phase["open_errno"]=="ELOOP" and phase["checked_closes"]==0,"wrong symlink refusal")
    else:
        require(phase["checked_closes"]==1,"missing admitted-object close")
        stat_witness(phase["stat"],name,m)
    return "REFUSED"
