#!/usr/bin/env python3
"""Compare every bounded model edge to a separately expressed oracle."""
import argparse
from collections import Counter, deque
from dataclasses import asdict
from hashlib import sha256, file_digest
import json
from pathlib import Path
import platform
import subprocess

import resource_fencing as candidate
import resource_fencing_oracle as oracle

QUALIFICATION="RESOURCE_SIDE_FENCING_CONTRACT_ONLY"
NONCLAIMS=dict(authority="NONE",ack_status="UNKNOWN",production_admitted=False)
EXPECTED_MUTATIONS={"ACTIVATED":88,"CONFLICT":5376,"DENIED":660,
    "INCOMPLETE_OR_REUSED":496,"MODEL_COMMITTED":88,"PREPARED":68,
    "RECONCILE_REQUIRED":33408,"STALE":19296,"UNKNOWN":88}
EXPECTED_READS={"BINDING_CONFLICT":16472,"HISTORICAL_COMMIT":232,"UNKNOWN":12672}


def wire(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def plain(state):
    return json.loads(wire(asdict(state)))


def state_id(value):
    return sha256(wire(value)).hexdigest()


def actual(s,mode,arg):
    if mode=="activate":
        return candidate.activate(s,arg)
    if mode=="prepare":
        return candidate.prepare(s,arg)
    r=candidate.Request(**arg)
    if mode=="reconcile":
        return s,candidate.reconcile(s,r)
    if mode=="not-dispatched":
        return candidate.not_dispatched(s,r)
    return candidate.publish(s,r,mode=="lost-after")


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    initial=candidate.State()
    assert plain(initial)==oracle.initial()
    queue=deque([initial])
    seen={state_id(plain(initial)):plain(initial)}
    counts=Counter()
    mutation=Counter()
    reads=Counter()
    actions=tuple(oracle.actions())
    assert len(actions)==580 and len(tuple(oracle.requests()))==144
    with (out/"states.jsonl").open("xb") as states,(out/"edges.jsonl").open("xb") as edges:
        while queue:
            s=queue.popleft()
            before=plain(s)
            source=state_id(before)
            oracle.invariant(before)
            states.write(wire(dict(id=source,state=before,**NONCLAIMS))+b"\n")
            for mode,arg in actions:
                expected,label=oracle.expected(before,mode,arg)
                target,status=actual(s,mode,arg)
                after=plain(target)
                assert (after,status)==(expected,label),(source,mode,arg,status,label)
                oracle.invariant(after)
                dest=state_id(after)
                if dest not in seen:
                    seen[dest]=after
                    queue.append(target)
                else:
                    assert seen[dest]==after
                if mode=="reconcile":
                    reads[status]+=1
                    assert dest==source
                elif mode=="not-dispatched":
                    assert dest==source and status=="UNKNOWN"
                else:
                    mutation[status]+=1
                counts[mode]+=1
                edges.write(wire(dict(source=source,target=dest,mode=mode,input=arg,
                                      status=status,**NONCLAIMS))+b"\n")
    expected_counts={"activate":408,"prepare":408,"normal":29376,
                     "lost-after":29376,"not-dispatched":29376,"reconcile":29376}
    assert len(seen)==204 and counts==expected_counts
    assert mutation==EXPECTED_MUTATIONS and reads==EXPECTED_READS
    summary=dict(commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
        machine=platform.machine(),system=platform.system(),qualification=QUALIFICATION,
        states=len(seen),edges=sum(counts.values()),request_space=144,mode_counts=dict(counts),
        mutation_outcomes=dict(mutation),reconcile_outcomes=dict(reads),
        atomicity_assumed=True,authenticated_owner_assumed=True,complete_view_assumed=True,
        physical_durability=False,independent_rollback_protection=False,
        lease_lifetime_qualified=False,production_fencing=False,**NONCLAIMS)
    (out/"summary.json").write_bytes(wire(summary)+b"\n")
    with (out/"sha256.txt").open("x",encoding="ascii",newline="\n") as f:
        for name in ("edges.jsonl","states.jsonl","summary.json"):
            with (out/name).open("rb") as source:
                digest=file_digest(source,"sha256").hexdigest()
            f.write(digest+"  "+name+"\n")
    print(json.dumps(summary,sort_keys=True))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    run(p.parse_args().output)
