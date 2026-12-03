"""Late native EIO: successful verifier, failed read on same retained FD."""
import re
from integrated_crash_oracle import require
from pack_native_eio_oracle import TARGETS
from reconciliation_read_eio_oracle import buffer_bytes


def retained_plan(calls,tag,mode):
    require(mode in TARGETS,"unknown retained fault")
    results=[]
    for c in calls:
        m=re.fullmatch(r"read\("+re.escape(tag)+r", (.*), 65536\)\s+= (\d+|-1 EIO \(Input/output error\))",c)
        require(m is not None,"wrong retained read or errno")
        if m[2].startswith("-1"):
            require(re.fullmatch(r"0x[0-9a-fA-F]+",m[1]) is not None,"invalid EIO buffer")
            results.append(-1)
        else:
            require(m[1].startswith('"') and 0<int(m[2])<=65536,"invalid retained positive read")
            results.append(int(m[2]))
    allowed={"native-header":[[-1]],"native-payload":[[-1],[8192,-1]],
             "native-tail":[[65536,-1]]}
    require(results in allowed[mode],"wrong retained EIO boundary or retry")
    offset=0;rows=[]
    for v in results:
        rows.append(dict(offset=offset,requested=65536,returned=v,errno=5 if v<0 else 0))
        if v>0:offset+=v
    require(offset<=TARGETS[mode]<offset+65536,"retained EIO misses target")
    return rows


def checkpoint_io(root,checkpoint,*,pid,lease,fd,verifier_pid,child_exit,seek,close,lease_close,fault):
    marker=checkpoint["marker"];pipes=checkpoint["pipes"];line=checkpoint["line"]
    require(marker["kind"]=="verified-before-retained-read" and
            marker["pid"]==pid and marker["lease_fd"]==lease and marker["pack_fd"]==fd and
            marker["verifier"]["pid"]==verifier_pid and marker["verifier"]["fd"]==fd and
            marker["authority"]=="NONE","checkpoint identity differs")
    t,u=checkpoint_pipe_io(root,checkpoint,lease_close=lease_close,fault=fault)
    require(child_exit<t<u<seek<close<lease_close,"checkpoint not between verifier exit and retained seek")
    return t


def checkpoint_pipe_io(root,checkpoint,*,lease_close,fault):
    marker=checkpoint["marker"];pipes=checkpoint["pipes"];line=checkpoint["line"]
    require(set(pipes)=={"stdin","stdout"} and all(type(v) is int and v>0 for v in pipes.values())
            and pipes["stdin"]!=pipes["stdout"],"wrong checkpoint pipes")
    require(type(line) is str and line.endswith("\n"),"missing checkpoint line")
    import json
    require(json.loads(line)==marker,"checkpoint payload differs")
    writes=[(t,c) for t,c in root if re.match(r"write\(1(?:<|,)",c)]
    reads=[(t,c) for t,c in root if re.match(r"read\(0(?:<|,)",c)]
    require(len(reads)==1 and len(writes)==(1 if fault else 2),"unexpected checkpoint or result I/O")
    t,c=writes[0]
    m=re.fullmatch(r'write\(1<pipe:\['+str(pipes["stdout"])+r'\]>, (.*), (\d+)\)\s+= (\d+)',c)
    require(m is not None and int(m[2])==int(m[3])==len(line.encode()) and
            buffer_bytes(m[1])==line.encode(),"wrong checkpoint write")
    u,c=reads[0]
    m=re.fullmatch(r'read\(0<pipe:\['+str(pipes["stdin"])+r'\]>, (.*), 64\)\s+= 9',c)
    require(m is not None and buffer_bytes(m[1])==b"continue\n","wrong checkpoint release")
    require(t<u<lease_close,"checkpoint pipe order")
    if not fault:
        require(writes[1][0]>lease_close and writes[1][1].startswith(f'write(1<pipe:[{pipes["stdout"]}]>,'),
                "result emitted before release or to wrong pipe")
    return t,u


def check_refusal(code,out,err,emitted):
    require(code==1 and out=="" and not emitted and
            err.startswith("Traceback (most recent call last):") and
            err.splitlines()[-1]=="OSError: [Errno 5] Input/output error" and
            "in read_pack" in err and "os.read(fd," in err,
            "wrong retained native refusal")
