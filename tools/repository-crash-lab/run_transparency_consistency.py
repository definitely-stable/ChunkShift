#!/usr/bin/env python3
"""Archive full proof inputs and verdicts for independent exact-head audit."""
import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"repository-preflight"))
from transparency_tree import root, consistency
from transparency_verifier import (Checkpoint, InvalidProof, as_wire, request,
                                   verify_request, wire, MAX_WIRE)
from transparency_oracle import tree, proof

QUALIFICATION = "TRANSPARENCY_CONSISTENCY_ONLY"
GEOMETRY = ((1,2),(1,128),(2,3),(3,4),(3,5),(7,8),(8,9),(31,65),
            (63,64),(64,65),(65,127),(127,128))


def require(condition,message):
    if not condition:
        raise AssertionError(message)


def write(path,data):
    with path.open("xb") as f:
        f.write(data)


def run(output):
    output.mkdir(parents=True,exist_ok=False)
    counts = Counter()
    fixtures = []
    with (output/"cases.jsonl").open("xb") as evidence:
        def observe(seed,label,trusted,raw,expected):
            try:
                verify_request(trusted,raw)
                actual = True
            except InvalidProof:
                actual = False
            row = dict(seed=seed,label=label,trusted=as_wire(trusted),request_hex=raw.hex(),
                       expected=expected,proof_valid=actual,authority="NONE",ack_status="UNKNOWN",
                       production_admitted=False)
            evidence.write(wire(row)+b"\n")
            require(actual is expected, "proof verdict differs: "+label)
            counts[label] += 1

        for seed in range(2):
            scope = sha256(b"ChunkShift.TransparencyScopeLab.v1\0"+bytes([seed])).hexdigest()
            other = sha256(b"ChunkShift.TransparencyScopeLab.v1\0"+bytes([1-seed])).hexdigest()
            # Second corpus deliberately repeats payloads; order and context
            # still matter. These are synthetic digests, not validated records.
            leaves = tuple(sha256(b"ChunkShift.TransparencyPayloadLab.v1\0"+
                           bytes([seed,i if seed == 0 else i%11])).digest()
                           for i in range(128))
            heads = {n:tree(scope,leaves[:n]) for n in range(1,129)}
            cps = {n:Checkpoint(scope,n,heads[n].digest) for n in heads}
            fixtures.append(dict(seed=seed,scope=scope,leaves=[p.hex() for p in leaves],
                                 roots={str(n):cp.root.hex() for n,cp in cps.items()}))
            for n in range(1,129):
                require(root(scope,leaves[:n]) == cps[n].root,"root oracle differs")
                for m in range(1,n+1):
                    nodes = consistency(scope,leaves[:n],m)
                    require(nodes == proof(heads[n],m),"path oracle differs")
                    observe(seed,"valid-pair",cps[m],request(cps[m],cps[n],nodes),True)

            for m,n in GEOMETRY:
                old,new = cps[m],cps[n]
                path = proof(heads[n],m)
                observe(seed,"truncated",old,request(old,new,path[:-1]),False)
                observe(seed,"extra-node",old,request(old,new,path+(bytes(32),)),False)
                for i,node in enumerate(path):
                    bad = path[:i]+(bytes([node[0]^1])+node[1:],)+path[i+1:]
                    observe(seed,"bit-flip",old,request(old,new,bad),False)
                if path != tuple(reversed(path)):
                    observe(seed,"reordered",old,request(old,new,tuple(reversed(path))),False)
                observe(seed,"new-root",old,request(old,replace(new,root=bytes(32)),path),False)
                observe(seed,"foreign-scope",old,request(old,replace(new,scope=other),path),False)
                observe(seed,"old-root",old,request(replace(old,root=bytes(32)),new,path),False)
                wrong = replace(old,root=bytes(32))
                observe(seed,"trusted-root-altered",wrong,request(wrong,new,path),False)

            old,new = cps[1],cps[2]
            raw = request(old,new,proof(heads[2],1))
            for label,key,value in (
                ("bool-size","size",True),("float-size","size",1.0),
                ("zero-size","size",0),("oversize","size",129),
                ("negative-size","size",-1),("uppercase-root","root",old.root.hex().upper()),
                ("short-root","root","ab"),("zero-scope","scope","00"*32)):
                body = json.loads(raw)
                body["old"][key] = value
                observe(seed,label,old,wire(body),False)
            for label,field,value in (
                ("proof-not-list","proof",{}),("proof-short-node","proof",["00"]),
                ("proof-too-many","proof",["00"*32]*9),("proof-not-string","proof",[1]),
                ("unexpected-field","extra",0)):
                body = json.loads(raw)
                body[field] = value
                observe(seed,label,old,wire(body),False)
            for label,malformed in (
                ("whitespace",raw+b" "),("oversize-wire",b" "*(MAX_WIRE+1)),
                ("malformed-json",b"{"),("non-ascii",b"\xff"),("array",b"[]"),
                ("duplicate-field",b'{"old":null,'+raw[1:])):
                observe(seed,label,old,malformed,False)
            # Valid equal root (already in full grid); same-size fork must
            # fail, as must an old candidate under a retained newer floor.
            observe(seed,"same-size-fork",cps[64],request(cps[64],replace(cps[64],root=bytes(32)),()),False)
            observe(seed,"equal-extra",cps[64],request(cps[64],cps[64],(bytes(32),)),False)
            observe(seed,"rollback",cps[64],request(cps[64],cps[32],()),False)
            fork = list(leaves[:65])
            fork[0] = sha256(b"fork"+bytes([seed])).digest()
            fork = tuple(fork)
            fork_head = tree(scope,fork)
            observe(seed,"changed-prefix",cps[64],request(cps[64],Checkpoint(scope,65,fork_head.digest),
                    proof(fork_head,64)),False)
            # Both anchors can roll back: correctness relative to supplied
            # checkpoint is not freshness relative to the lost trusted floor.
            stale = request(cps[16],cps[32],proof(heads[32],16))
            observe(seed,"retained-floor-denies-old",cps[64],stale,False)
            observe(seed,"joint-rollback-counterexample",cps[16],stale,True)
            # Opaque subtree hashes do not independently authenticate size.
            # The 1->3 proof can also verify with a claimed size four.
            alias = replace(cps[3],size=4)
            require(alias.root != cps[4].root,"size alias control differs")
            observe(seed,"size-alias-counterexample",cps[1],
                    request(cps[1],alias,proof(heads[3],1)),True)
    # Frozen inventory independently derived from the twelve tree geometries.
    expected_counts = {"valid-pair":16512,"joint-rollback-counterexample":2,"size-alias-counterexample":2,"trusted-root-altered":24,"bit-flip":106,"reordered":16,"truncated":24,"extra-node":24,"new-root":24,"foreign-scope":24,"old-root":24,"bool-size":2,"float-size":2,"zero-size":2,"oversize":2,"negative-size":2,"uppercase-root":2,"short-root":2,"zero-scope":2,"proof-not-list":2,"proof-short-node":2,"proof-too-many":2,"proof-not-string":2,"unexpected-field":2,"whitespace":2,"oversize-wire":2,"malformed-json":2,"non-ascii":2,"array":2,"duplicate-field":2,"same-size-fork":2,"equal-extra":2,"rollback":2,"changed-prefix":2,"retained-floor-denies-old":2}
    require(counts == expected_counts and sum(counts.values()) == 16830,
            "frozen observation inventory differs")
    write(output/"fixtures.json",wire(fixtures)+b"\n")
    summary = dict(commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                   machine=os.uname().machine,qualification=QUALIFICATION,corpora=2,max_size=128,
                   counts=dict(counts),observations=sum(counts.values()),valid=16516,
                   denied=sum(counts.values())-16516,authority="NONE",ack_status="UNKNOWN",
                   production_admitted=False,authenticated_checkpoint=False,
                   persistence_qualified=False,global_freshness=False)
    write(output/"summary.json",wire(summary)+b"\n")
    write(output/"sha256.txt","".join(sha256(p.read_bytes()).hexdigest()+"  "+p.name+"\n"
          for p in sorted(output.iterdir())).encode("ascii"))
    print(json.dumps(summary,sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output",required=True,type=Path)
    run(parser.parse_args().output)
