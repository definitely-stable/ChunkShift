"""Independent expected transition and refusal for unstable observer fixtures."""
import json
from integrated_crash_oracle import require,sha

MODES=("control","anchor-bytes","anchor-inode","joint-advance")
ROLES=("anchor.lab","intent.lab")


def transition(mode, before, changed, first, second):
    require(mode in MODES and set(first)==set(second)==set(ROLES),"unknown mutation")
    require(before["directory"]["inode"]==changed["directory"]["inode"] and
            set(before["members"])==set(changed["members"])==set(ROLES) and
            before["peer"] is None and changed["peer"] is None,"namespace changed")
    for n in ROLES:
        for state,images in ((before,first),(changed,second)):
            row=state["members"][n]
            require(row["size"]==len(images[n]) and row["sha256"]==sha(images[n]) and
                    row["nlink"]==1,"mutation payload differs")
    a,l=ROLES
    same={n:before["members"][n]["inode"]==changed["members"][n]["inode"] for n in ROLES}
    if mode=="control":
        require(before==changed and first==second,"control changed")
    elif mode=="anchor-bytes":
        require(all(same.values()) and first[a]!=second[a] and first[l]==second[l] and
                before["members"][l]==changed["members"][l],"wrong content transition")
    elif mode=="anchor-inode":
        require(not same[a] and same[l] and first==second and
                before["members"][l]==changed["members"][l],"wrong identity transition")
    else:
        require(all(same.values()) and first[a]!=second[a] and first[l]!=second[l] and
                len(second[l])==384 and second[l][:192]==first[l],"wrong joint advance")


def result(mode,code,stdout,stderr,emitted,changed,after):
    require(mode in MODES and changed==after,"observer changed fixture")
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
            stderr.splitlines()[-1]=="ValueError: unstable snapshot","wrong unstable refusal")
    return None
