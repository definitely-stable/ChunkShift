"""Independent plain-data specification, no import of candidate."""
from itertools import product

SCOPE="repo/ref/main"


def initial():
    return dict(epoch=0,owner="",ref="g0",revision=0,prepared=[],records=[],grants=[])


def requests():
    for owner,epoch,op,ref,rev,candidate in product(
            ("A","B"),(1,2),("opA","opB"),("g0","gA","gB"),range(3),("gA","gB")):
        yield dict(scope=SCOPE,owner=owner,epoch=epoch,op=op,
                   expected_ref=ref,expected_revision=rev,candidate=candidate)


def actions():
    for owner in ("A","B"):
        yield ("activate",owner)
    for generation in ("gA","gB"):
        yield ("prepare",generation)
    for req in requests():
        for mode in ("normal","lost-after","not-dispatched","reconcile"):
            yield mode,req


def expected(s,mode,arg):
    if mode=="activate":
        if len(s["grants"])==2:
            return s,"DENIED"
        g=dict(scope=SCOPE,owner=arg,epoch=len(s["grants"])+1)
        return dict(s,owner=arg,epoch=g["epoch"],grants=s["grants"]+[g]),"ACTIVATED"
    if mode=="prepare":
        if arg in {p[0] for p in s["prepared"]}:
            return s,"DENIED"
        return dict(s,prepared=sorted(s["prepared"]+[[arg,s["ref"],len(s["records"])]])),"PREPARED"
    index={rec["request"]["op"]:rec["request"] for rec in s["records"]}
    if mode=="not-dispatched":
        return s,"UNKNOWN"
    if mode=="reconcile":
        if arg["op"] not in index:
            return s,"UNKNOWN"
        return s,("HISTORICAL_COMMIT" if index[arg["op"]]==arg else "BINDING_CONFLICT")
    active=s["grants"][-1] if s["grants"] else None
    matching=active==dict(scope=arg["scope"],owner=arg["owner"],epoch=arg["epoch"])
    parent_matches=arg["expected_ref"]==s["ref"] and arg["expected_revision"]==len(index)
    ready={p[0]:(p[1],p[2]) for p in s["prepared"]}
    consumed={rec["request"]["candidate"] for rec in s["records"]}
    usable=(ready.get(arg["candidate"])==(arg["expected_ref"],arg["expected_revision"])
            and arg["candidate"] not in consumed and arg["candidate"]!=s["ref"])
    failures=((arg["op"] in index,"RECONCILE_REQUIRED"),
              (not matching,"STALE"),(not parent_matches,"CONFLICT"),
              (not usable,"INCOMPLETE_OR_REUSED"))
    for fails,label in failures:
        if fails:
            return s,label
    revision=len(index)+1
    return dict(s,ref=arg["candidate"],revision=revision,
                records=s["records"]+[dict(request=arg,revision=revision)]),(
                    "UNKNOWN" if mode=="lost-after" else "MODEL_COMMITTED")


def invariant(s):
    grants=s["grants"]
    assert s["epoch"]==len(grants)<=2
    assert s["owner"]==(grants[-1]["owner"] if grants else "")
    assert grants==[dict(scope=SCOPE,owner=g["owner"],epoch=i)
                    for i,g in enumerate(grants,1)]
    assert all(g["owner"] in ("A","B") for g in grants)
    prepared=s["prepared"]
    assert len({p[0] for p in prepared})==len(prepared)<=2
    assert prepared==sorted(prepared)
    assert all(p[0] in ("gA","gB") and p[1] in ("g0","gA","gB")
               and type(p[2]) is int and 0<=p[2]<=s["revision"] for p in prepared)
    ref="g0"
    refs=[ref]
    op_ids=set()
    last_epoch=0
    for revision,record in enumerate(s["records"],1):
        req=record["request"]
        assert record["revision"]==revision
        assert req["expected_ref"]==ref and req["expected_revision"]==revision-1
        assert [req["candidate"],ref,revision-1] in prepared
        assert req["candidate"] not in refs and req["op"] not in op_ids
        assert last_epoch<=req["epoch"]<=s["epoch"] and req["epoch"]>=1
        assert grants[req["epoch"]-1]==dict(scope=SCOPE,owner=req["owner"],epoch=req["epoch"])
        ref=req["candidate"]
        refs.append(ref)
        op_ids.add(req["op"])
        last_epoch=req["epoch"]
    assert s["ref"]==ref and s["revision"]==len(s["records"])
    assert all(refs[p[2]]==p[1] for p in prepared)
