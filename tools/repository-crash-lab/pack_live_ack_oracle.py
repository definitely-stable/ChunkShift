"""Bounded live ACK positive contract; not recovery or publication authority."""
import os
import re
import stat
from integrated_crash_oracle import NAME,require,sha,check_marker
from pack_process_cut_oracle import fdinfo,check_worker_inventory,check_held_after_kill
from pack_lease_trace_oracle import events

MODES=("sha256-live-ack","blake3-live-ack")
STAGES=("virgin","bootstrap","intent","created","prepared-park","prepared-return","ack","released")
COUNTS=(None,0,1,1,1,1,2,2)


def stage_check(state,images,expected,directory):
    require(state["peer"] is None and state["peer_name"] is None and
            state["directory"]["inode"]==directory and set(state["members"])==set(expected)==set(images),
            "wrong live physical namespace")
    for n,data in expected.items():
        m=state["members"][n]
        require(images[n]==data and m["sha256"]==sha(data) and m["size"]==len(data) and
                stat.S_ISREG(m["mode"]) and m["nlink"]==1 and m["inode"][0]==directory[0],
                "live physical bytes or metadata differ")


def stage_images(stage,ledger,anchors,raw):
    require(stage in STAGES,"unknown live stage")
    count=COUNTS[STAGES.index(stage)]
    if count is None:
        return {}
    result={"anchor.lab":anchors[count],"intent.lab":ledger[:192*count]}
    if stage=="created":
        result[NAME]=b""
    elif stage in ("prepared-park","prepared-return","ack","released"):
        result[NAME]=raw
    return result


def idle_worker(inventory,lease,path,state):
    # Ledger worker has finished its command and must retain only the lease
    # among fixture descriptors. Do not equate unrelated runtime FDs with aliases.
    directory=state["directory"]["inode"]
    identities={tuple(directory),*(tuple(m["inode"]) for m in state["members"].values())}
    relevant={k:v for k,v in inventory.items() if tuple(v["inode"]) in identities or
              v["target"]==str(path) or v["target"].startswith(str(path)+"/")}
    require(set(relevant)=={str(lease)},"idle ledger worker retained fixture handles")
    row=relevant[str(lease)];info=fdinfo(row["fdinfo"])
    require(row["inode"]==directory and row["target"]==str(path) and stat.S_ISDIR(row["mode"]) and
            info["ino"]==directory[1] and info["flags"]&os.O_CLOEXEC and
            info["flags"]&os.O_DIRECTORY and info["flags"]&os.O_ACCMODE==os.O_RDONLY and
            len(info["locks"])==1 and re.search(r"\bFLOCK\s+ADVISORY\s+WRITE\b",info["locks"][0]),
            "idle ledger lease differs")
    return info["mount"]


def check_preparation(markers,receipt,pid,path,states,raw,created_fds,prepared_fds):
    require(type(pid) is int and pid>0 and len(markers)==2,"wrong preparation identity")
    for m,boundary in zip(markers,("CreateExclusive:after","Prepared")):
        check_marker(boundary,m)
        require(m["pid"]==pid and m["path"]==str(path/NAME) and m["pack_sha256"]==sha(raw),
                "live checkpoint identity differs")
    require(receipt==dict(kind="complete",state="ExperimentalPackPrepared",sha256=sha(raw),
                writer_closed=True,reader_closed=True,parent_closed=True),"wrong live preparation completion")
    old=states["created"]["members"][NAME];new=states["prepared-park"]["members"][NAME]
    require(old["inode"]==new["inode"] and old["size"]==0 and new["size"]==len(raw) and
            created_fds["writer_present"] is True and created_fds["writer_fd"] is not None and
            prepared_fds["writer_present"] is False and prepared_fds["parent_fd"] is None and
            created_fds["owner_inode"]==prepared_fds["owner_inode"]==old["inode"][1] and
            created_fds["lease_fd"]==prepared_fds["lease_fd"] and created_fds["mount"]==prepared_fds["mount"],
            "live preparation lost writer identity")
    return old["inode"][1]


def verify_history(history,receipts,states,ledger,anchors,pid):
    require(len(history)==len(receipts)==3 and type(pid) is int and pid>0,"wrong live ACK count")
    for n,stage in enumerate(("bootstrap","intent","ack")):
        steps=["OPEN_PARENT","CHECK_CURRENT","CREATE_TEMP","WRITE_TEMP","FLUSH_TEMP","CLOSE_TEMP",
               "VERIFY_TEMP","RECHECK_CURRENT","INSTALL_EXCLUSIVE" if n==0 else "REPLACE_CURRENT",
               "FLUSH_PARENT","VERIFY_CURRENT","VERIFY_LEDGER","CLOSE_PARENT","RETURN_ACK"]
        require(history[n]==dict(count=n,steps=steps,sha256=sha(anchors[n]),
                 inode=states[stage]["members"]["anchor.lab"]["inode"]),"wrong actual ACK history")
        require(receipts[n]==dict(command="create" if n==0 else f"append-{n}",pid=pid,count=n,
                    state="Observed",observed_bytes=192*n,owned=True,writer_closed=True,
                    reader_closed=True,parent_closed=True,sha256=sha(ledger[:192*n])),
                    "wrong live ledger receipt")
    require(len({tuple(states[s]["members"]["intent.lab"]["inode"]) for s in STAGES[1:]})==1,
            "ledger inode replaced")
    for s in ("created","prepared-park","prepared-return"):
        require(all(states[s]["members"][n]==states["intent"]["members"][n]
                    for n in ("anchor.lab","intent.lab")),"history advanced during preparation")
    require(states["prepared-park"]==states["prepared-return"] and
            states["ack"]["members"][NAME]==states["prepared-return"]["members"][NAME] and
            states["ack"]==states["released"],"Pack changed across ACK or lease release")
    require(states["bootstrap"]["members"]["anchor.lab"]["inode"]!=states["intent"]["members"]["anchor.lab"]["inode"] and
            states["intent"]["members"]["anchor.lab"]["inode"]!=states["ack"]["members"]["anchor.lab"]["inode"],
            "anchor not replaced")


def root_lease(trace,path,lease):
    # Independently check the controller's actual lease open, acquisition and
    # checked close. This bounded witness is not a full descendant OFD replay.
    seq=events(trace);tag=f"{lease}<{path}>"
    opens=[t for t,c in seq if c.startswith("openat(") and c.endswith("= "+tag)]
    locks=[(t,c) for t,c in seq if c.startswith("flock(") and f"<{path}>" in c]
    closes=[t for t,c in seq if c==f"close({tag}) = 0"]
    require(len(opens)==len(locks)==len(closes)==1 and
            locks[0][1]==f"flock({tag}, LOCK_EX|LOCK_NB) = 0" and
            opens[0]<locks[0][0]<closes[0],"wrong live controller lease lifetime")
    from pack_fd_lifecycle import protect,number
    for t,c in seq:
        if opens[0]<t<=closes[0]:
            protect(c,lease,tag,allowed_fcntl=("F_GETFD","F_GETFL"))
            if number(c,"close")==lease:
                require(t==closes[0] and c==f"close({tag}) = 0","early controller lease close")
    return dict(continuous=True,lease_fd=lease)
