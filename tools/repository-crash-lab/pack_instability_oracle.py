"""Independent bounded transition and observer outcome contract."""
import stat
from integrated_crash_oracle import require,sha,fixture_witness

CASES=("control","in-place","identical-replace","different-replace","remove")
MODES=tuple(s+"-"+m for s in ("sha256","blake3") for m in CASES)


def candidate(mode,raw,fixture,suite):
    require(mode in CASES,"unknown Pack instability")
    fixture_witness(raw,fixture,suite)
    if mode=="remove":
        return None,None
    if mode in ("in-place","different-replace"):
        altered=raw[:16]+bytes([raw[16]^1])+raw[17:]
        new_fixture=dict(fixture,pack_id=altered[16:48].hex(),sha256=sha(altered))
        fixture_witness(altered,new_fixture,suite)
        require(new_fixture["pack_id"]!=fixture["pack_id"],"alternate identity not distinct")
        return altered,new_fixture
    return raw,fixture


def capture_check(state,images):
    require(state["peer"] is None and state["peer_name"] is None and
            set(state["members"])==set(images),"wrong fixture inventory")
    for n,data in images.items():
        m=state["members"][n]
        require(stat.S_ISREG(m["mode"]) and m["nlink"]==1 and
                m["inode"][0]==state["directory"]["inode"][0] and
                m["size"]==len(data) and m["sha256"]==sha(data),"wrong fixture metadata or bytes")


def transition(mode,before,changed,first,second):
    require(mode in CASES,"unknown Pack instability")
    capture_check(before,first);capture_check(changed,second)
    require(before["directory"]["inode"]==changed["directory"]["inode"] and
            all(before["directory"][k]==changed["directory"][k] for k in ("mode","uid","gid","nlink")) and
            all(before["members"][n]==changed["members"][n] and first[n]==second[n]
                for n in ("anchor.lab","intent.lab")),"history or namespace identity changed")
    old=before["members"]["pack.lab"]
    new=changed["members"].get("pack.lab")
    if mode=="remove":
        require(new is None and "pack.lab" not in second,"Pack removal absent")
    else:
        require(new is not None and
                all(old[k]==new[k] for k in ("mode","uid","gid","nlink","size")),"wrong replacement metadata")
        require((old["inode"]==new["inode"])==(mode in ("control","in-place")),
                "wrong Pack inode transition")
        require((first["pack.lab"]==second["pack.lab"])==(mode in ("control","identical-replace")),
                "wrong Pack byte transition")
        if mode in ("in-place","different-replace"):
            a,b=first["pack.lab"],second["pack.lab"]
            require(len(a)==len(b)==65850 and a[:16]==b[:16] and a[16]^1==b[16] and a[17:]==b[17:],
                    "unexpected mutation outside PackId")
    if mode=="control":
        require(before==changed and first==second,"control changed")
    elif mode=="in-place":
        require(before["directory"]==changed["directory"],"in-place changed directory")
    return dict(mode=mode,byte_equal=new is not None and first["pack.lab"]==second["pack.lab"],
                inode_equal=new is not None and old["inode"]==new["inode"],present=new is not None)


def second_diagnostic(marker,pid,lease,receipt,images,state):
    require(marker==dict(kind="second-pack-snapshot-diagnostic",pid=pid,lease_fd=lease,
                names=sorted(images),files={n:dict(bytes=len(data),sha256=sha(data),
                    inode=state["members"][n]["inode"]) for n,data in images.items()},
                verifier=receipt,authority="NONE"),"second actual snapshot diagnostic differs")


def refusal(code,out,err,emitted):
    require(code==1 and out=="" and not emitted and
            err.startswith("Traceback (most recent call last):") and
            err.endswith("ValueError: unstable integrated snapshot\n") and
            "in main" in err and "actual Pack verifier failed" not in err,
            "wrong instability refusal")
