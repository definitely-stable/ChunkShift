"""Independent bounded live ACK cut states, no reconstruction of lost ACK."""
import os
import re
import stat
from integrated_crash_oracle import NAME,require,sha
from pack_live_ack_oracle import MODES as POSITIVE_MODES,STAGES,stage_check,stage_images,check_preparation,idle_worker
from pack_process_cut_oracle import fdinfo
from pack_observation_oracle import verifier_receipt

CASES=("before-append","ledger-ahead","before-ack","after-ack")
MODES=tuple(s+"-"+n for s in ("sha256","blake3") for n in CASES)
COUNTS={"before-append":(1,1),"ledger-ahead":(1,2),"before-ack":(2,2),"after-ack":(2,2)}
STEPS=("OPEN_PARENT","CHECK_CURRENT","CREATE_TEMP","WRITE_TEMP","FLUSH_TEMP","CLOSE_TEMP",
       "VERIFY_TEMP","RECHECK_CURRENT","REPLACE_CURRENT","FLUSH_PARENT","VERIFY_CURRENT",
       "VERIFY_LEDGER","CLOSE_PARENT","RETURN_ACK")

def selected_cut(mode):
    require(type(mode) is str and (mode in POSITIVE_MODES or mode in MODES),"unknown live mode")
    return mode.split("-",1)[1] if mode in MODES else None


def expected_images(cut,ledger,anchors,raw):
    require(cut in CASES,"unknown ACK cut")
    a,l=COUNTS[cut]
    return {"anchor.lab":anchors[a],"intent.lab":ledger[:192*l],NAME:raw}


def cut_state(cut,state,states,ledger,anchors,raw,directory,images):
    stage_check(state,images,expected_images(cut,ledger,anchors,raw),directory)
    base=states["prepared-return"]
    require(state["members"][NAME]==base["members"][NAME] and
            state["members"]["intent.lab"]["inode"]==base["members"]["intent.lab"]["inode"],
            "Pack or ledger inode changed across cut")
    if cut=="before-append":
        require(state==base,"before-append changed fixture")
    elif cut=="ledger-ahead":
        require(state["members"]["anchor.lab"]==base["members"]["anchor.lab"],
                "anchor advanced before install")
    else:
        require(state["members"]["anchor.lab"]["inode"]!=base["members"]["anchor.lab"]["inode"],
                "new anchor not installed")
        if cut=="after-ack":
            require(state==states["ack"],"after-ACK state differs")


def verify_cut_marker(m,ledger,anchors,raw,path):
    cut=m["cut"];require(cut in CASES and selected_cut(m["mode"])==cut,"wrong cut mode")
    a,l=COUNTS[cut];returned=cut=="after-ack";pending=cut in ("ledger-ahead","before-ack")
    require(m["authority"]=="NONE" and m["acknowledged"] is returned and
            m["count"]==(2 if returned else 1) and m["stopped"] is pending and
            len({m["pid"],m["ledger_pid"],m["preparation_pid"]})==3 and m["lease_fd"]>2,
            "wrong cut ACK lifecycle")
    want_stage="CREATE_TEMP" if cut=="ledger-ahead" else "RETURN_ACK"
    want_steps=STEPS[:2] if cut=="ledger-ahead" else STEPS[:-1] if cut=="before-ack" else STEPS
    require(m["stage"]==want_stage and m["completed"]==list(want_steps) and
            (m["parent_fd"] is not None)==(cut=="ledger-ahead") and
            (m["parent_fd"] is None or m["parent_fd"]!=m["lease_fd"]),
            "wrong cut boundary")
    stages=STAGES[:7] if returned else STAGES[:6]
    require(list(m["states"])==list(stages) and len(m["history"])==m["count"]+1 and
            len(m["receipts"])==l+1,"wrong live cut history extent")
    for n,h in enumerate(m["history"]):
        stage=("bootstrap","intent","ack")[n]
        steps=list(STEPS)
        if n==0:steps[8]="INSTALL_EXCLUSIVE"
        require(h==dict(count=n,steps=steps,sha256=sha(anchors[n]),
                       inode=m["states"][stage]["members"]["anchor.lab"]["inode"]),"wrong historical ACK")
    for n,r in enumerate(m["receipts"]):
        require(r==dict(command="create" if n==0 else f"append-{n}",pid=m["ledger_pid"],count=n,
                state="Observed",observed_bytes=192*n,owned=True,writer_closed=True,reader_closed=True,
                parent_closed=True,sha256=sha(ledger[:192*n])),"wrong cut ledger receipt")
    require(check_preparation(m["markers"],m["preparation"],m["preparation_pid"],path,
            m["states"],raw,*m["preparation_fds"])==m["owner_inode"],"cut owner differs")
    for stage in ("created","prepared-park","prepared-return"):
        require(all(m["states"][stage]["members"][n]==m["states"]["intent"]["members"][n]
                    for n in ("anchor.lab","intent.lab")),"history advanced during preparation")
    require(m["states"]["prepared-park"]==m["states"]["prepared-return"],"preparation return changed state")
    return dict(anchor_count=a,ledger_count=l,acknowledged=returned)


def check_controller_inventory(m,inventory,path,state):
    lease=m["lease_fd"];parent=m["parent_fd"]
    if parent is None:
        return idle_worker(inventory,lease,path,state)
    require(type(parent) is int and parent>2 and parent!=lease,"invalid cut operation parent FD")
    key=str(parent);require(key in inventory,"missing cut operation parent FD")
    row=inventory[key];info=fdinfo(row["fdinfo"])
    require(row["target"]==str(path) and row["inode"]==state["directory"]["inode"] and
            stat.S_ISDIR(row["mode"]) and info["flags"]&os.O_DIRECTORY and
            info["flags"]&os.O_CLOEXEC and info["flags"]&os.O_ACCMODE==os.O_RDONLY and
            info["ino"]==row["inode"][1] and not info["locks"],"wrong cut operation parent")
    mount=idle_worker({k:v for k,v in inventory.items() if k!=key},lease,path,state)
    require(info["mount"]==mount,"cut parent mount differs")
    return mount


def verify_ahead_observation(row,before,after,fixture,raw,suite):
    require(before==after and row["directory_inode"]==before["directory"]["inode"] and
            row["names"]==["anchor.lab","intent.lab","pack.lab"] and row["pair"]=="UNANCHORED_EXTENSION" and
            row["verdict"]=="PAIR_NOT_EXACT" and row["authority"]=="NONE" and row["owned"] is True and
            row["stable_twice"] is True and row["lease_closed"] is True and row["cloexec"] is True and
            row["contention"]=="blocked" and before["members"]["intent.lab"]["size"]==384,
            "wrong ahead observation")
    expected={n:dict(bytes=m["size"],sha256=m["sha256"],inode=m["inode"])
              for n,m in before["members"].items()}
    require(row["files"]==expected and row["snapshots"]==[
            dict(phase=p,names=row["names"],files=expected) for p in ("first","second")],
            "ahead snapshot differs")
    v=row["verifiers"]
    require(len(v)==2 and len({row["pid"],v[0]["pid"],v[1]["pid"]})==3 and v[0]["mount"]==v[1]["mount"],
            "ahead verifier history differs")
    for item in v:
        require(item["fd"]!=row["lease_fd"],"ahead verifier aliased lease")
        verifier_receipt(dict(kind="pack-verifier-ready",**{
            k:item[k] for k in ("pid","fd","inode","major","minor","mount")}),
            item,item["pid"],item["fd"],expected["pack.lab"]["inode"],item["mount"],raw,suite,fixture)
