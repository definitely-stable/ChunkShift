"""Bounded absent-to-present transition; no recovery authority."""
from integrated_crash_oracle import require,sha,fixture_witness
from pack_instability_oracle import capture_check,second_diagnostic

CASES=("absent-control","exact-appear","foreign-appear")
MODES=tuple(s+"-"+m for s in ("sha256","blake3") for m in CASES)


def candidate(mode,raw,fixture,suite):
    require(mode in CASES,"unknown appearance mode")
    fixture_witness(raw,fixture,suite)
    if mode=="absent-control":
        return None,None
    if mode=="exact-appear":
        return raw,fixture
    altered=raw[:16]+bytes([raw[16]^1])+raw[17:]
    f=dict(fixture,pack_id=altered[16:48].hex(),sha256=sha(altered))
    fixture_witness(altered,f,suite)
    require(f["pack_id"]!=fixture["pack_id"],"foreign PackId not distinct")
    return altered,f


def transition(mode,before,changed,first,second,raw,owner_ino):
    require(mode in CASES and owner_ino==0 and set(first)=={"anchor.lab","intent.lab"},
            "invalid absent fixture or ownership expectation")
    capture_check(before,first);capture_check(changed,second)
    require(before["directory"]["inode"]==changed["directory"]["inode"] and
            all(before["directory"][k]==changed["directory"][k] for k in ("mode","uid","gid","nlink")) and
            all(before["members"][n]==changed["members"][n] and first[n]==second[n]
                for n in first),"history or namespace identity changed")
    new=changed["members"].get("pack.lab")
    if mode=="absent-control":
        require(new is None and before==changed and first==second,"absent control changed")
    else:
        require(new is not None and new["inode"][1]>0 and new["inode"][1]!=owner_ino,
                "new object missing or incorrectly owned")
        b=second["pack.lab"]
        if mode=="exact-appear":
            require(b==raw,"exact appearance bytes differ")
        else:
            require(len(raw)==len(b)==65850 and raw[:16]==b[:16] and
                    raw[16]^1==b[16] and raw[17:]==b[17:],"foreign appearance bytes differ")
    return dict(mode=mode,first_present=False,present=new is not None,
                matches_binding=mode=="exact-appear",expected_owner_inode=owner_ino,owned=False)


def diagnostic(marker,pid,lease,receipt,images,state):
    require(marker.get("owned") is False and marker.get("expected_owner_inode")==0,
            "appearance diagnostic granted ownership")
    second_diagnostic({k:v for k,v in marker.items() if k not in ("owned","expected_owner_inode")},
                      pid,lease,receipt,images,state)
