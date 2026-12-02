"""Independent, ordered per-fd observer read witness for one native data EIO."""
import re
from integrated_crash_oracle import require

ROLES = ("anchor.lab", "intent.lab")
LIMITS = (160, 4096*192)
SIZES = (160, 192)


def witness(traces, parent, target, fault):
    require(target in ROLES and type(fault) is bool, "unknown boundary")
    paths = [str(parent)+"/"+n for n in ROLES]
    def relevant_line(s):
        return (any("<"+p+">" in s for p in paths) or
                ("<"+str(parent)+">" in s and
                 any('"'+n+'"' in s for n in ROLES)))
    lines = []
    owners = []
    for pid, trace in traces.items():
        relevant = [re.sub(r"^\d+\.\d+\s+", "", s.strip())
                    for s in trace.splitlines()
                    if relevant_line(s)]
        if relevant:
            owners.append(pid)
            lines.extend(relevant)
    require(len(owners) == 1, "wrong target trace owner")
    owner = owners[0]
    parent_tag = re.escape(str(parent))
    lease = re.findall(r"^\d+\.\d+\s+flock\((\d+)<"+parent_tag+
                       r">, LOCK_EX\|LOCK_NB\)\s+= 0$", traces[owner], re.M)
    require(len(lease)==1 and len(re.findall(r"^\d+\.\d+\s+flock\([^\n]*<"+parent_tag+r">", traces[owner], re.M))==1,
            "missing or repeated exclusive observer flock")
    lease_tag = lease[0]+"<"+str(parent)+">"
    lock_line = re.search(r"^\d+\.\d+\s+flock\("+re.escape(lease_tag)+
                          r", LOCK_EX\|LOCK_NB\)\s+= 0$", traces[owner], re.M)
    close_line = list(re.finditer(r"^\d+\.\d+\s+close\("+re.escape(lease_tag)+
                                r"\)\s+= 0$", traces[owner], re.M))
    require(len(close_line)==1 and lock_line.start()<close_line[0].start(),
            "observer lease close differs")
    for raw in traces[owner].splitlines():
        if relevant_line(raw):
            # exact target operations must occur between lock and checked close.
            stamp = raw.split()[0]
            require(lock_line.group().split()[0] <= stamp <= close_line[0].group().split()[0],
                    "target operation outside lease")
    # Reject any target-tagged syscall except exact opens, reads and closes.
    plan = list(range(2))*2 if not fault else list(range(ROLES.index(target)+1))
    i = 0
    events = []
    for role in plan:
        name, path = ROLES[role], paths[role]
        require(i<len(lines), "missing target open")
        m = re.fullmatch(r'openat\('+re.escape(lease_tag)+r', "'+re.escape(name)+
                         r'", O_RDONLY\|O_NONBLOCK\|O_NOFOLLOW\|O_CLOEXEC\)\s+= (\d+)<'+
                         re.escape(path)+r'>', lines[i])
        require(m is not None, "wrong target open or parent fd")
        fd = re.escape(m[1]+"<"+path+">")
        i += 1
        failed = fault and name == target
        expected = "-1 EIO (Input/output error)" if failed else str(SIZES[role])
        require(i<len(lines) and re.fullmatch(r"read\("+fd+r", .*, "+
                str(LIMITS[role]+1)+r"\)\s+= "+re.escape(expected),lines[i]) is not None,
                "wrong first read, extent or errno")
        i += 1
        if not failed:
            require(i<len(lines) and re.fullmatch(r'read\('+fd+r', "", '+
                    str(LIMITS[role]+1-SIZES[role])+r'\)\s+= 0', lines[i]) is not None,
                    "missing exact EOF")
            i += 1
        require(i<len(lines) and re.fullmatch(r"close\("+fd+r"\)\s+= 0",lines[i]) is not None,
                "missing checked reader close")
        i += 1
        events.append(dict(name=name,errno=5 if failed else 0,bytes=0 if failed else SIZES[role]))
    require(i==len(lines),"unexpected target operation or retry")
    return dict(pid=int(owner),lease_fd=int(lease[0]),events=events,
                errno=5 if fault else 0,lease_closed=True)


def check_result(code, stdout, stderr, fault):
    if fault:
        require(code==1 and stdout=="" and stderr.startswith("Traceback (most recent call last):")
                and stderr.splitlines()[-1]=="OSError: [Errno 5] Input/output error",
                "unexpected native refusal")
    else:
        require(code==0 and stderr=="","control failed")
