"""Exact namespace membership transition and refusal; lab only."""
import json
from integrated_crash_oracle import require,sha

MODES=("control","missing-anchor","missing-ledger","residual-temp")
ROLES=("anchor.lab","intent.lab")
NAMES={"control":set(ROLES),"missing-anchor":{"intent.lab"},
       "missing-ledger":{"anchor.lab"},"residual-temp":set(ROLES)|{"anchor-1.tmp"}}


def transition(mode,before,changed,first,second):
    require(mode in MODES and set(first)==set(ROLES) and set(second)==NAMES[mode],
            "unexpected namespace transition")
    require(set(before["members"])==set(first) and set(changed["members"])==set(second) and
            before["directory"]["inode"]==changed["directory"]["inode"] and
            before["peer"] is None and changed["peer"] is None,"namespace identity differs")
    for state,images in ((before,first),(changed,second)):
        for n,v in images.items():
            entry=state["members"][n]
            require(entry["size"]==len(v) and entry["sha256"]==sha(v) and entry["nlink"]==1 and
                    entry["inode"][0]==state["directory"]["inode"][0],"member identity or payload differs")
    for n in set(first)&set(second):
        require(first[n]==second[n] and before["members"][n]==changed["members"][n],
                "surviving member changed")
    if mode=="control":
        require(before==changed,"control changed")
    if mode=="residual-temp":
        temp=changed["members"]["anchor-1.tmp"]
        require(len(second["anchor-1.tmp"])==160 and
                all(temp["inode"]!=changed["members"][n]["inode"] for n in ROLES),
                "temporary inode or extent differs")


def result(mode,code,stdout,stderr,emitted,changed,after):
    require(mode in MODES and changed==after,"observer changed namespace")
    if mode=="control":
        require(code==0 and stderr=="" and emitted=={"anchor","ledger"},"control failed")
        row=json.loads(stdout)
        require(row["verdict"]=="EXACT_OBSERVED_ONLY" and row["authority"]=="NONE" and
                row["stable_twice"] is True and row["lease_closed"] is True and
                row["directory_inode"]==after["directory"]["inode"] and row["cloexec"] is True and
                row["names"]==list(ROLES) and row["temp_name"] is None and row["contention"]=="blocked",
                "wrong control result")
        return row
    require(code==1 and stdout=="" and not emitted and
            stderr.startswith("Traceback (most recent call last):") and
            stderr.splitlines()[-1]=="ValueError: unstable snapshot","wrong namespace refusal")
    return None
