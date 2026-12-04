"""Independent expected process cuts, no live ACK or adoption."""
import re
from integrated_crash_oracle import NAME,check_candidate,check_marker,require,sha

CASES={
    "before-create":("CreateExclusive:before","absent","INTENT_PACK_ABSENT"),
    "after-create":("CreateExclusive:after","prefix","REFUSED_EMPTY"),
    "partial-write":("WriteVerifiedObject:partial","prefix","REFUSED_PREFIX"),
    "after-close":("CloseWriter:after","exact","INTENT_PACK_EXACT"),
    "prepared":("Prepared","exact","INTENT_PACK_EXACT"),
}
MODES=tuple(s+"-"+n for s in ("sha256","blake3") for n in CASES)


def check_cut(name,marker,actual,raw,exitcode,tail):
    boundary,kind,verdict=CASES[name]
    check_marker(boundary,marker)
    require(exitcode==-9 and tail=="" and marker["pack_sha256"]==sha(raw),
            "not a killed preparation at exact boundary")
    require(check_candidate(boundary,actual,raw)==kind,"unexpected actual cut bytes")
    return verdict


def logical_capture(state):
    require(set(state["members"]) in ({"anchor.lab","intent.lab"},
            {"anchor.lab","intent.lab",NAME}),"unexpected physical preparation namespace")
    return dict(state,members={("pack.lab" if n==NAME else n):v for n,v in state["members"].items()})


def project(traces,path):
    """Project only one canonical basename; retain original trace separately.

    No operation, FD, result, timestamp, or payload is changed. Rewrite the
    exact path annotations and the relative open argument of this candidate.
    A real pack.lab pathname or open is explicitly rejected.
    """
    prefix=str(path)+"/"
    real=prefix+NAME
    alias=prefix+"pack.lab"
    result={}
    for task,text in traces.items():
        lines=[]
        for line in text.splitlines():
            require(alias not in line and not re.search(
                r'openat\(\d+<'+re.escape(str(path))+r'>, "pack\.lab",',line),
                "unexpected physical pack.lab alias")
            line=line.replace("<"+real+">","<"+alias+">").replace('"'+real+'"','"'+alias+'"')
            line=re.sub(r'(openat\(\d+<'+re.escape(str(path))+r'>, )"'+re.escape(NAME)+r'"',
                        r'\1"pack.lab"',line)
            lines.append(line)
        result[task]="\n".join(lines)
    return result
