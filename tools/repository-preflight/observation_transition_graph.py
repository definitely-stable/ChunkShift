"""Finite single-writer operation/fault graph, not filesystem reachability.

A virgin private namespace, cooperative exclusive lease and one independently
bound candidate are modeled. Stop-before/after do not claim persistence.
A fresh observer may verify complete owned bytes even when no preparation
ACK returned. Prior ACK provenance is retained in the graph, never supplied
to observe(). No repair, resume, adoption or publication edges.
"""
import argparse
from collections import Counter, deque
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
import re
import subprocess

from anchor_storage_model import sequence
from observation_state_space import (Case, SUITES, canonical, evaluate, expected,
                                     require, sha)

VERSION="observation-transition-v1"
QUALIFICATION="GENERATIVE_TRANSITION_MODEL_ONLY"
# Explicit program independent of the Session implementation. The anchor
# sequence is cross-checked against the accepted WriteAttempt contract.
ANCHOR_STEPS=("OPEN_PARENT","CHECK_CURRENT","CREATE_TEMP","WRITE_TEMP","FLUSH_TEMP",
              "CLOSE_TEMP","VERIFY_TEMP","RECHECK_CURRENT","INSTALL",
              "FLUSH_PARENT","VERIFY_CURRENT","VERIFY_LEDGER","CLOSE_PARENT","RETURN_ACK")
PACK_STEPS=("CREATE","WRITE_PREFIX","WRITE_REST","FLUSH","CLOSE_WRITER",
            "VERIFY","CLOSE_READER","FLUSH_PARENT","CLOSE_PARENT","RETURN_PREPARED")
HISTORY=("empty","intent","prepared")
EFFECTS=("ok","stop-before","stop-after","short-write")
MAX_STATES=256
MAX_EDGES=256


def operations():
    out=[]
    for n in range(3):
        if n==2:
            out.extend("pack."+step for step in PACK_STEPS)
        out.append(f"ledger.{n}.CREATE" if n==0 else f"ledger.{n}.APPEND")
        out.extend(f"anchor.{n}."+(
            "INSTALL_EXCLUSIVE" if step=="INSTALL" and n==0 else
            "REPLACE_CURRENT" if step=="INSTALL" else step) for step in ANCHOR_STEPS)
    out.append("controller.FINISH")
    return tuple(out)


OPS=operations()


@dataclass(frozen=True)
class State:
    pc: int=0
    anchor: str="missing"
    ledger: str="missing"
    temporary: str="missing"
    pack: str="absent"
    ack_count: int=-1
    preparation_returned: bool=False
    terminal: str="live"  # live | stopped | completed

    def __post_init__(self):
        require(type(self.pc) is int and 0<=self.pc<=len(OPS) and
                self.anchor in ("missing",*HISTORY) and
                self.ledger in ("missing","incomplete",*HISTORY) and
                self.temporary in ("missing","empty","partial","full") and
                self.pack in ("absent","empty","prefix","full") and
                type(self.ack_count) is int and -1<=self.ack_count<=2 and
                type(self.preparation_returned) is bool and
                self.terminal in ("live","stopped","completed") and
                (self.pc==len(OPS))==(self.terminal=="completed"),"invalid graph state")


def possible(s):
    if s.terminal!="live":
        return ()
    op=OPS[s.pc]
    if op=="controller.FINISH":
        return ("ok","stop-before")
    if op.startswith("ledger.") and op.endswith(".APPEND") or op.endswith(".WRITE_TEMP") or op=="pack.WRITE_REST":
        return EFFECTS
    return EFFECTS[:3]


def transition(s,effect):
    require(type(s) is State and effect in possible(s),"inadmissible graph transition")
    op=OPS[s.pc]
    if effect=="stop-before":
        return replace(s,terminal="stopped")
    if op=="controller.FINISH":
        require(s.ack_count==2 and s.preparation_returned,"incomplete protocol")
        return replace(s,pc=s.pc+1,terminal="completed")
    # Apply the modeled visible effect without granting an ACK on failure.
    parts=op.split(".");step=parts[-1]
    result=s
    if parts[0]=="ledger":
        n=int(parts[1])
        require(s.ack_count==n-1 and s.anchor==("missing" if n==0 else HISTORY[n-1])
                and s.ledger==s.anchor and s.temporary=="missing" and
                (n!=2 or s.preparation_returned),"ledger admission")
        result=replace(s,ledger="incomplete" if effect=="short-write" else HISTORY[n])
    elif parts[0]=="anchor":
        n=int(parts[1])
        require(s.ledger==HISTORY[n] and s.ack_count==n-1,"anchor admission")
        if step=="CREATE_TEMP":
            require(s.temporary=="missing","temp already exists")
            result=replace(s,temporary="empty")
        elif step=="WRITE_TEMP":
            require(s.temporary=="empty","temp not empty")
            result=replace(s,temporary="partial" if effect=="short-write" else "full")
        elif step in ("INSTALL_EXCLUSIVE","REPLACE_CURRENT"):
            require(s.temporary=="full" and s.anchor==("missing" if n==0 else HISTORY[n-1]),
                    "install precondition")
            result=replace(s,anchor=HISTORY[n],temporary="missing")
        elif step=="RETURN_ACK":
            require(s.anchor==HISTORY[n] and s.temporary=="missing","ACK precondition")
            if effect=="ok":
                result=replace(s,ack_count=n)
    elif parts[0]=="pack":
        require(s.ack_count==1 and s.anchor==s.ledger=="intent" and s.temporary=="missing",
                "preparation admission")
        if step=="CREATE":
            require(s.pack=="absent","pack already exists")
            result=replace(s,pack="empty")
        elif step=="WRITE_PREFIX":
            require(s.pack=="empty","pack not empty")
            result=replace(s,pack="prefix")
        elif step=="WRITE_REST":
            require(s.pack=="prefix","pack prefix absent")
            result=replace(s,pack="prefix" if effect=="short-write" else "full")
        elif step=="RETURN_PREPARED":
            require(s.pack=="full","incomplete preparation")
            if effect=="ok":
                result=replace(s,preparation_returned=True)
    else:
        raise ValueError("unknown operation")
    if effect=="ok":
        return replace(result,pc=s.pc+1)
    return replace(result,terminal="stopped")


def project(s,suite):
    require(s.terminal!="live","cannot observe active writer in fresh lease")
    return Case(suite,s.anchor,s.ledger,"missing" if s.temporary=="missing" else "residual",
                "stable",{"absent":"absent","empty":"empty-rejected","prefix":"prefix-rejected",
                          "full":"exact"}[s.pack])


def invariant(s):
    require(s.ack_count<0 or (s.anchor in HISTORY and HISTORY.index(s.anchor)>=s.ack_count),
            "ACK ahead of installed anchor")
    require(not s.preparation_returned or s.pack=="full","prepared return without full Pack")
    require(s.ack_count!=2 or (s.preparation_returned and s.anchor==s.ledger=="prepared"
                               and s.temporary=="missing"),"Prepared ACK without exact history")
    if s.terminal=="live":
        require(s.ledger!="incomplete" and s.temporary!="partial","short write continued")


def explore():
    """BFS insertion order and first parent give shortest replay certificates."""
    root=State();nodes=[root];ids={root:0};parents=[None];edges=[];todo=deque([0])
    while todo:
        i=todo.popleft();s=nodes[i];invariant(s)
        for effect in possible(s):
            t=transition(s,effect);invariant(t)
            op=OPS[s.pc]
            if t not in ids:
                ids[t]=len(nodes);nodes.append(t);parents.append((i,effect));todo.append(ids[t])
            edges.append(dict(source=i,target=ids[t],operation=op,effect=effect))
            require(len(nodes)<=MAX_STATES and len(edges)<=MAX_EDGES,"graph bound exceeded")
    return nodes,edges,parents


def shortest(parents,i):
    require(type(i) is int and 0<=i<len(parents),"unknown node")
    path=[]
    while parents[i] is not None:
        i,effect=parents[i];path.append(effect)
    return list(reversed(path))


def replay(effects):
    require(type(effects) is list and len(effects)<=len(OPS),"invalid replay length")
    s=State()
    for effect in effects:
        s=transition(s,effect)
    return s


def node_row(i,s,parents):
    path=shortest(parents,i)
    require(replay(path)==s,"shortest path replay differs")
    observations=[]
    if s.terminal!="live":
        for suite in SUITES:
            c=project(s,suite);row=evaluate(c)
            require(row["passed"] and row["actual"][2]=="NONE","projection differs: "+c.key)
            observations.append(dict(suite=suite,case=c.key,result=row["actual"]))
    return dict(id=i,state=asdict(s),replay=path,observations=observations)


def provenance(nodes,parents):
    # These are actual graph paths corresponding to physically accepted cuts,
    # not proof that other paths are physically reachable.
    index={op:i for i,op in enumerate(OPS)}
    targets={
        "before-append":("ledger.2.APPEND","stop-before"),
        "ledger-ahead":("anchor.2.CREATE_TEMP","stop-before"),
        "before-ack":("anchor.2.RETURN_ACK","stop-before"),
        "after-ack":("controller.FINISH","stop-before"),
    }
    ids={s:i for i,s in enumerate(nodes)};rows=[]
    for name,(op,effect) in targets.items():
        path=["ok"]*index[op]+[effect];s=replay(path);i=ids[s]
        require(s.terminal=="stopped" and len(shortest(parents,i))==len(path),"cut path missing")
        rows.append(dict(cut=name,node=i,replay=path,ack_count=s.ack_count,
                         observations=[dict(suite=suite,case=project(s,suite).key,
                                            result=list(expected(project(s,suite)))) for suite in SUITES],
                         physical_reference="PR571:7404232638"))
    before,after=rows[2:]
    require(before["observations"]==after["observations"] and
            before["ack_count"]==1 and after["ack_count"]==2,"ACK equivalence lost")
    return rows


def independent_prefix(pc):
    """Reference prefix milestones: no calls to transition or replay."""
    done=OPS[:pc]
    ledger="missing";anchor="missing";temp="missing";pack="absent";ack=-1;prepared=False
    for n,h in enumerate(HISTORY):
        if (f"ledger.{n}.CREATE" if n==0 else f"ledger.{n}.APPEND") in done:ledger=h
        if f"anchor.{n}.CREATE_TEMP" in done:temp="empty"
        if f"anchor.{n}.WRITE_TEMP" in done:temp="full"
        if (f"anchor.{n}.INSTALL_EXCLUSIVE" if n==0 else f"anchor.{n}.REPLACE_CURRENT") in done:
            anchor=h;temp="missing"
        if f"anchor.{n}.RETURN_ACK" in done:ack=n
    for op,value in (("pack.CREATE","empty"),("pack.WRITE_PREFIX","prefix"),("pack.WRITE_REST","full")):
        if op in done:pack=value
    prepared="pack.RETURN_PREPARED" in done
    return State(pc,anchor,ledger,temp,pack,ack,prepared,"completed" if pc==len(OPS) else "live")


def verify_graph(nodes,edges,parents):
    # Independent reference per operation prefix plus the explicit fault
    # table. Complete edge inventory is checked, not just emitted nodes.
    require(len(OPS)==56,"operation inventory changed")
    for n in range(3):
        actual=tuple(op.split(".")[-1] for op in OPS if op.startswith(f"anchor.{n}."))
        require(actual==tuple(step.name for step in sequence(n==0)),"anchor step drift")
    ids={s:i for i,s in enumerate(nodes)}
    require(len(ids)==len(nodes)==len(parents) and nodes[0]==State() and parents[0] is None,
            "node inventory differs")
    want=set();want_nodes={State()}
    for pc,op in enumerate(OPS):
        s=independent_prefix(pc);after=independent_prefix(pc+1)
        variants={"ok":after,"stop-before":replace(s,terminal="stopped")}
        if op!="controller.FINISH":
            variants["stop-after"]=replace(after,pc=pc,ack_count=s.ack_count,
                                          preparation_returned=s.preparation_returned,terminal="stopped")
        if op in ("ledger.1.APPEND","ledger.2.APPEND"):
            variants["short-write"]=replace(s,ledger="incomplete",terminal="stopped")
        elif op.endswith(".WRITE_TEMP"):
            variants["short-write"]=replace(s,temporary="partial",terminal="stopped")
        elif op=="pack.WRITE_REST":
            variants["short-write"]=replace(s,terminal="stopped")
        want_nodes.update(variants.values())
        for effect,t in variants.items():
            require(s in ids and t in ids,"missing reachable node")
            want.add((ids[s],ids[t],op,effect))
    got={(e["source"],e["target"],e["operation"],e["effect"]) for e in edges}
    require(set(nodes)==want_nodes and len(got)==len(edges) and got==want,"graph coverage differs")
    # Recompute shortest distances independently from the recorded edges.
    distance={0:0};queue=deque([0]);adj={}
    for e in edges:adj.setdefault(e["source"],[]).append(e["target"])
    while queue:
        i=queue.popleft()
        for j in adj.get(i,()):
            if j not in distance:distance[j]=distance[i]+1;queue.append(j)
    require(len(distance)==len(nodes),"unreachable node")
    for i,s in enumerate(nodes):
        path=shortest(parents,i)
        require(len(path)==distance[i] and replay(path)==s,"nonminimal replay certificate")
        require((i in adj)==(s.terminal=="live"),"terminal continuation")
    return dict(nodes=len(nodes),edges=len(edges),live=sum(s.terminal=="live" for s in nodes),
                stopped=sum(s.terminal=="stopped" for s in nodes),
                completed=sum(s.terminal=="completed" for s in nodes),max_depth=max(distance.values()),
                effects=dict(Counter(e["effect"] for e in edges)))


def build():
    nodes,edges,parents=explore();coverage=verify_graph(nodes,edges,parents)
    rows=[node_row(i,s,parents) for i,s in enumerate(nodes)]
    cuts=provenance(nodes,parents)
    projections=Counter(o["result"][1] for r in rows for o in r["observations"])
    summary=dict(**coverage,operations=len(OPS),projections=sum(projections.values()),
                 unique_cases=len({o["case"] for r in rows for o in r["observations"]}),
                 verdicts=dict(projections),physical_witnesses=len(cuts),authority="NONE")
    return rows,edges,cuts,summary


def write_evidence(output,commit):
    require(re.fullmatch(r"[0-9a-f]{40}",commit) is not None,"invalid commit")
    output.mkdir()
    rows,edges,cuts,summary=build()
    data={"nodes.jsonl":b"".join(canonical(r) for r in rows),
          "edges.jsonl":b"".join(canonical(e) for e in edges),
          "witnesses.json":canonical(cuts),
          "operations.json":canonical(list(OPS))}
    for n,b in data.items():
        with (output/n).open("xb") as stream:stream.write(b)
    summary.update(version=VERSION,commit=commit,qualification=QUALIFICATION,
                   hashes={n:sha(b) for n,b in data.items()},physical_replay=False)
    with (output/"summary.json").open("xb") as stream:stream.write(canonical(summary))
    print(json.dumps(summary,sort_keys=True))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output",type=Path);group.add_argument("--replay")
    args=parser.parse_args()
    if args.replay is not None:
        effects=json.loads(args.replay);s=replay(effects)
        print(json.dumps(dict(state=asdict(s),observations=[
            dict(case=project(s,suite).key,result=evaluate(project(s,suite))["actual"])
            for suite in SUITES] if s.terminal!="live" else []),sort_keys=True))
    else:
        write_evidence(args.output,subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip())


if __name__=="__main__":
    main()
