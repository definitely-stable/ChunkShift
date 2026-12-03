"""Physical positive/absence matrix oracle, independent of model classifier."""
from integrated_crash_oracle import require,sha

SUITES=("sha256","blake3")
CASES={
    "no-intent-absent":(0,False,False,"NO_INTENT_OBSERVED"),
    "no-intent-present":(0,True,True,"UNREGISTERED_PACK"),
    "intent-absent":(1,False,False,"INTENT_PACK_ABSENT"),
    "intent-present":(1,True,True,"INTENT_PACK_EXACT"),
    "prepared-absent":(2,False,False,"PREPARED_PACK_MISSING"),
    "prepared-present":(2,True,True,"PREPARED_PACK_EXACT_REVIEW"),
    "prepared-unowned":(2,True,False,"PACK_UNOWNED"),
}
MODES=tuple(s+"-"+m for s in SUITES for m in CASES)


def verifier_receipt(marker,row,pid,fd,ident,mount,raw,suite,fixture):
    import os
    dev,ino=ident
    common=dict(pid=pid,fd=fd,inode=ino,major=os.major(dev),minor=os.minor(dev),mount=mount)
    require(type(pid) is int and pid>0 and type(fd) is int and fd>2 and type(mount) is int and mount>0,
            "invalid verifier identity")
    require(marker==dict(kind="pack-verifier-ready",**common),"verifier marker differs")
    require(row==dict(kind="pack-verified",**common,pack_id=fixture["pack_id"],
                      digest=sha(raw),length=len(raw),suite=2 if suite=="sha256" else 1,
                      frames=2,reader_closed=True),"verifier result differs")


def verify_inventory(inventory,receipt,directory_identity,pack_identity,path):
    """Reparse the archived inventory independently of the observer."""
    require(type(inventory) is dict and bool(inventory),"missing verifier fd inventory")
    for key,item in inventory.items():
        require(type(key) is str and key.isascii() and key.isdecimal() and
                key==str(int(key)) and type(item) is dict and
                set(item)=={"inode","target"} and type(item["inode"]) is list and
                len(item["inode"])==2 and all(type(v) is int and v>=0 for v in item["inode"]) and
                type(item["target"]) is str and bool(item["target"]),
                "invalid verifier fd inventory entry")
        require(item["inode"]!=directory_identity and item["target"]!=str(path),
                "verifier inherited directory lease")
    require(inventory.get(str(receipt["fd"]))==dict(inode=pack_identity,
                target=str(path/"pack.lab")),"inherited Pack inventory differs")


def verify(mode,row,before,after,fixture,raw):
    suite,case=mode.split("-",1)
    count,present,owned,verdict=CASES[case]
    require(suite in SUITES and before==after,"fixture changed")
    names=["anchor.lab","intent.lab"]+(["pack.lab"] if present else [])
    require(set(before["members"])==set(names) and row["names"]==names and
            row["directory_inode"]==before["directory"]["inode"] and row["pair"]=="EXACT_OBSERVED_ONLY"
            and row["verdict"]==verdict and row["authority"]=="NONE"
            and row["stable_twice"] is True and row["lease_closed"] is True
            and row["cloexec"] is True and row["contention"]=="blocked" and row["owned"] is owned
            and type(row["pid"]) is int and row["pid"]>0 and row["lease_fd"]>2,
            "integrated observation receipt differs")
    require(before["members"]["anchor.lab"]["size"]==160 and
            before["members"]["intent.lab"]["size"]==192*count,"history extent differs")
    expected={n:dict(bytes=m["size"],sha256=m["sha256"],inode=m["inode"])
              for n,m in before["members"].items()}
    require(row["files"]==expected,"observed images differ")
    require(row["snapshots"]==[dict(phase=phase,names=names,files=expected)
                                for phase in ("first","second")],"separate snapshot receipt differs")
    receipts=row["verifiers"]
    require(type(receipts) is list and len(receipts)==(2 if present else 0),"verifier count differs")
    if present:
        require(receipts[0]["pid"]!=receipts[1]["pid"] and
                all(x["pid"]!=row["pid"] for x in receipts),"fresh verifier PID differs")
        for item in receipts:
            require(item["fd"]!=row["lease_fd"],"aliased lease")
            verifier_receipt(dict(kind="pack-verifier-ready",**{
                k:item[k] for k in ("pid","fd","inode","major","minor","mount")}),
                item,item["pid"],item["fd"],expected["pack.lab"]["inode"],item["mount"],raw,suite,fixture)
        require(receipts[0]["mount"]==receipts[1]["mount"],"mount differs")
    return verdict
