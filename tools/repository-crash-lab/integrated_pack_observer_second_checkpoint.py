"""Hosted-only checkpoint after the entire first snapshot, before the next."""
import json
import os
import integrated_pack_observer as observer
from integrated_crash_oracle import require,sha


def main(*,witness_second=False,first_absent=False):
    require(type(witness_second) is bool and type(first_absent) is bool and
            (not first_absent or witness_second),"invalid diagnostic mode")
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    original=observer.snapshot
    seen=False

    def snapshot(lease,path,evidence,label,owner):
        nonlocal seen
        result=original(lease,path,evidence,label,owner)
        if not seen:
            require(label.endswith("-first"),"wrong checkpoint phase")
            seen=True
            names,values,_,receipt=result
            if first_absent:
                require(names==["anchor.lab","intent.lab"] and receipt is None and
                        values["pack.lab"]==(None,None) and
                        all(values[n][0] is not None for n in names),"wrong absent first snapshot")
            else:
                require(names==["anchor.lab","intent.lab","pack.lab"] and receipt is not None and
                        all(data is not None for data,_ in values.values()),"incomplete first snapshot")
            marker=dict(kind="first-pack-snapshot-complete",pid=os.getpid(),lease_fd=lease,
                        names=names,files={n:dict(bytes=len(data),sha256=sha(data),inode=list(ident))
                            for n,(data,ident) in values.items() if data is not None},verifier=receipt,authority="NONE")
            line=(json.dumps(marker,separators=(",",":"))+"\n").encode()
            require(len(line)<4096 and os.write(1,line)==len(line),"checkpoint write failed")
            require(os.read(0,64)==b"continue\n","wrong checkpoint release")
        elif witness_second:
            require(label.endswith("-second"),"unexpected diagnostic phase")
            names,values,pack,receipt=result
            # This diagnostic is not an exported observation or authority.
            marker=dict(kind="second-pack-snapshot-diagnostic",pid=os.getpid(),lease_fd=lease,
                        names=names,files={n:dict(bytes=len(data),sha256=sha(data),inode=list(ident))
                            for n,(data,ident) in values.items() if data is not None},
                        verifier=receipt,authority="NONE")
            if first_absent:
                require(owner[1]==0 and pack.owned is False,"unexpected ownership")
                marker["owned"]=pack.owned
                marker["expected_owner_inode"]=owner[1]
            with (evidence/("checkpoint-"+label+"-observed.json")).open("x") as out:
                json.dump(marker,out)
        return result

    observer.snapshot=snapshot
    observer.main()
    require(seen,"checkpoint not reached")


if __name__=="__main__":
    main()
