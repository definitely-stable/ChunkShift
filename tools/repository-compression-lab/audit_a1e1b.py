"""Independent physical raw/CSCLAB02 oracle. Real images remain on runner."""
import hashlib
import struct
from audit_a1d import inspect, require
from audit_a1b import crc32c

MIB=1048576

def sha(b):
    return hashlib.sha256(b).hexdigest()


def raw_image(path,suite):
    require(236<=path.stat().st_size<=40*MIB,"raw physical cap")
    b=path.read_bytes()
    require(b[:8]==b"CSRAWPK0" and struct.unpack_from("<4H",b,8)==
            (1,64,2 if suite=="sha256" else 1,0) and not any(b[48:64]),"raw header")
    footer=len(b)-104
    trailer=len(b)-40
    magic,off,length,version,flags,physical,crc,reserved=struct.unpack_from("<8sQIHHQII",b,trailer)
    require((magic,off,length,version,flags,physical,reserved)==
            (b"CSRAWTR0",footer,64,1,0,len(b),0) and crc==crc32c(b[trailer:trailer+32]),"raw trailer")
    magic,count,flags,payload,ds,db,hs,hb,reserved=struct.unpack_from("<8sII6Q",b,footer)
    require(magic==b"CSRAWFT0" and flags==reserved==0 and 0<count<=8192 and
            ds==64+payload and db==32*count and hs==ds+db and hb==36*count and hs+hb==footer,
            "raw footer")
    keys=[None]*count
    prior=None
    for i in range(count):
        k,ordinal=struct.unpack_from("<32sI",b,hs+36*i)
        require(ordinal<count and keys[ordinal] is None and (prior is None or prior<k),"raw sorted index")
        keys[ordinal]=k.hex()
        prior=k
    data={}
    at=64
    for i,k in enumerate(keys):
        offset,stored,raw,crc,encoding,flags=struct.unpack_from("<QQQIHH",b,ds+32*i)
        require(offset==at and 0<stored==raw<=262144 and at+stored<=ds and encoding==flags==0,"raw frame")
        chunk=b[at:at+stored]
        require(crc32c(chunk)==crc and (suite!="sha256" or sha(chunk)==k),"raw frame digest")
        data[k]=chunk
        at+=stored
    require(at==ds and len(data)==count,"raw coverage")
    return len(b),keys,data,sha(b)


def source_bytes(plan,path):
    expected={}
    with path.open("rb") as source:
        for f in plan["Frames"]:
            source.seek(f["Offset"])
            data=source.read(f["Length"])
            require(len(data)==f["Length"] and sha(data)==f["Sha256"] and f["Key"] not in expected,"source slice")
            expected[f["Key"]]=data
    return expected


def group_keys(groups):
    return [[m[0] for m in g["members"]] for g in groups]


def greedy(keys,data,lane):
    bound=MIB if lane=="C3" else 262144
    groups=[]
    pending=[]
    size=0
    for k in keys:
        n=len(data[k])
        if pending and (lane=="C1" or n>bound-size):
            groups.append(pending);pending=[];size=0
        pending.append(k);size+=n
    if pending:groups.append(pending)
    return groups


def audit(plan,source_path,root,doc,suite):
    require(doc["phase"]=="A1E1B_PHYSICAL_LIFECYCLE_ONLY" and doc["suite"]==suite,"result identity")
    expected=source_bytes(plan,source_path)
    keys=list(expected)
    live={f["Key"] for f in plan["Frames"] if f["Live"]}
    live_bytes=sum(len(expected[k]) for k in live)
    raw_size,raw_keys,raw_data,raw_sha=raw_image(root/"source.raw",suite)
    require(raw_keys==keys and raw_data==expected and raw_size==plan["RawPhysicalBytes"],"old raw source")
    del raw_data
    names={"source.raw"}
    hashes={"source.raw":raw_sha}
    rows=doc["rows"]
    require(len(rows)==12 and [(r["lane"],r["policy"]) for r in rows]==
            [(l,p) for l in ("C0","C1","C2","C3") for p in ("R","H","K")],"policy matrix")
    for lane in ("C0","C1","C2","C3"):
        old_size=0
        groups=[]
        if lane!="C0":
            name=lane+"-source.cslab2"
            names.add(name)
            old,groups,old_keys,old_data=inspect(root/name,suite,lane)
            require(old_keys==keys and old_data==expected and group_keys(groups)==greedy(keys,expected,lane),"old compressed source")
            old_size=old["Physical"]
            hashes[name]=old["Sha256"]
            del old_data
        compressed=0<old_size<raw_size
        for row in [r for r in rows if r["lane"]==lane]:
            policy=row["policy"]
            desired=list(k for k in keys if k in live)
            touched=[g for g in groups if any(m[0] in live for m in g["members"])]
            if compressed and policy=="K":
                desired=[m[0] for g in touched for m in g["members"]]
            retained={k:expected[k] for k in desired}
            retained_bytes=sum(map(len,retained.values()))
            raw_name=lane+"-"+policy+".raw" if desired else None
            raw_bytes=0
            if raw_name:
                names.add(raw_name)
                raw_bytes,rk,rd,rh=raw_image(root/raw_name,suite)
                require(rk==desired and rd==retained and raw_bytes==retained_bytes+168+68*len(desired),"matched raw comparator")
                hashes[raw_name]=rh
                del rd
            has_comp=bool(desired) and lane!="C0" and (compressed or policy=="R")
            comp_name=lane+"-"+policy+".cslab2" if has_comp else None
            copied=[]
            rewrite=[]
            comp_bytes=0
            if has_comp:
                names.add(comp_name)
                dm,dg,dk,dc=inspect(root/comp_name,suite,lane)
                require(dk==desired and dc==retained,"compressed destination")
                comp_bytes=dm["Physical"]
                hashes[comp_name]=dm["Sha256"]
                del dc
                if policy=="R":
                    require(group_keys(dg)==greedy(desired,expected,lane),"rewrite regrouping")
                    if compressed:rewrite=touched
                else:
                    require(len(dg)==len(touched),"hybrid group count")
                    for g,d in zip(touched,dg):
                        old_keys=[m[0] for m in g["members"]]
                        selected=[k for k in old_keys if k in live]
                        copy=policy=="K" or selected==old_keys
                        require([m[0] for m in d["members"]]==(old_keys if copy else selected),"destination group members")
                        if copy:
                            require(all(d[k]==g[k] for k in ("encoded","raw","encoding","crc","members")),"copy byte identity")
                            copied.append(g)
                        else:rewrite.append(g)
            rewrite_input=sum(len(expected[m[0]]) for g in rewrite for m in g["members"] if m[0] in live)
            fetch=sum(len(g["encoded"]) for g in rewrite)
            decode=sum(g["raw"] for g in rewrite)
            rewritten=len(rewrite)
            if has_comp and policy=="R" and not compressed:
                fetch=decode=rewrite_input=retained_bytes
                rewritten=len(desired)
            choose=0<comp_bytes<raw_bytes
            actual=dict(lane=lane,policy=policy,source_kind="compressed" if compressed else "raw",
                source_raw_bytes=raw_size,source_candidate_bytes=old_size,
                source_chosen_bytes=old_size if compressed else raw_size,
                live_chunks=len(live),live_bytes=live_bytes,retained_chunks=len(desired),retained_bytes=retained_bytes,
                dead_bytes=retained_bytes-live_bytes,raw_file=raw_name,raw_bytes=raw_bytes,
                candidate_file=comp_name,candidate_bytes=comp_bytes,
                chosen="none" if not desired else "compressed" if choose else "raw",
                chosen_bytes=comp_bytes if choose else raw_bytes,copied_groups=len(copied),
                copied_bytes=sum(len(g["encoded"]) for g in copied),rewritten_groups=rewritten,
                rewrite_fetched=fetch,rewrite_decoded=decode,rewrite_input=rewrite_input,
                raw_comparator_input=retained_bytes)
            require(row==actual,"independent physical ledger "+lane+"-"+policy)
            require(policy=="K" or actual["dead_bytes"]==0,"exact policy retains dead")
            require(actual["chosen_bytes"]<=raw_bytes,"chosen expansion")
    require({p.name for p in root.iterdir()}==names,"physical image inventory")
    return dict(rows=rows,image_sha256=hashes,images=len(names))
