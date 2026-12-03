"""Independent, ordered per-fd observer read witness for one native data EIO."""
import ast
import re
from integrated_crash_oracle import require, sha

ROLES = ("anchor.lab", "intent.lab")
LIMITS = (160, 4096*192)
SIZES = (160, 192)


# strace -x: printable ASCII and C escapes, never an abbreviated buffer.
C_STRING = re.compile(r'"(?:[\x20-\x21\x23-\x5b\x5d-\x7e]|\\(?:x[0-9a-fA-F]{2}|[0-7]{1,3}|[abfnrtv"\\]))*"')


def buffer_bytes(text):
    require(len(text) <= 4096 and C_STRING.fullmatch(text) is not None,
            "invalid or truncated strace byte string")
    try:
        data = ast.literal_eval("b" + text)
    except (ValueError, SyntaxError) as exc:
        raise ValueError("invalid strace byte escape") from exc
    require(type(data) is bytes, "unexpected trace buffer")
    return data


def witness(traces, parent, target, fault, images, *, checkpoint_line=None,
            result_line=None, pipes=None, second_images=None, unstable=False,
            namespace_change=None):
    require(target in ROLES and type(fault) is bool and type(unstable) is bool, "unknown boundary")
    require(not unstable or (not fault and checkpoint_line is not None and second_images is not None),
            "unstable mode requires completed reads and checkpoint")
    namespaces={"missing-anchor":{"intent.lab"},
                "missing-ledger":{"anchor.lab"},
                "residual-temp":{"anchor.lab","intent.lab","anchor-1.tmp"}}
    require(namespace_change is None or (namespace_change in namespaces and unstable),
            "unknown namespace boundary")
    if namespace_change is None:
        require(second_images is None or (unstable and type(second_images) is dict and
                set(second_images)==set(ROLES) and all(type(second_images[n]) is bytes and
                0<len(second_images[n])<=LIMITS[i] for i,n in enumerate(ROLES))),
                "invalid second snapshot fixture")
    else:
        require(type(second_images) is dict and set(second_images)==namespaces[namespace_change] and
                all(second_images[n]==images[n] for n in ROLES if n in second_images) and
                ("anchor-1.tmp" not in second_images or
                 (type(second_images["anchor-1.tmp"]) is bytes and len(second_images["anchor-1.tmp"])==160)),
                "invalid namespace fixture")
    require((checkpoint_line is None and result_line is None and pipes is None) or
            (type(checkpoint_line) is str and type(result_line) is str and type(pipes) is dict),
            "incomplete checkpoint evidence")
    require(type(images) is dict and set(images)==set(ROLES) and
            all(type(images[n]) is bytes and len(images[n])==SIZES[i]
                for i,n in enumerate(ROLES)), "unexpected fixture bytes")
    names = ROLES + ("anchor-0.tmp","anchor-1.tmp")
    paths = [str(parent)+"/"+n for n in names]
    limits = LIMITS + (160,160)
    def relevant_line(s):
        return (any("<"+p+">" in s for p in paths) or
                any('"'+p+'"' in s for p in paths) or
                ("<"+str(parent)+">" in s and
                 any('"'+n+'"' in s for n in names)))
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
    offset=0
    for raw in traces[owner].splitlines(keepends=True):
        if relevant_line(raw):
            require(lock_line.end() <= offset < close_line[0].start(),
                    "target operation outside lease")
        offset += len(raw)
    # Reject any target-tagged syscall except exact opens, reads and closes.
    plan = list(range(2))*2 if not fault else (
        ([0,1] if checkpoint_line is not None else []) + list(range(ROLES.index(target)+1)))
    if namespace_change=="residual-temp":
        plan.append(3)
    if checkpoint_line is not None:
        # Bind every stdio syscall of the observer PID to supervisor-owned
        # pipe inodes. No extra output before release or extra command read.
        require(set(pipes)=={"stdin","stdout"} and
                all(type(p) is int and p>0 for p in pipes.values()) and
                pipes["stdin"]!=pipes["stdout"], "invalid pipe identity")
        require(checkpoint_line.endswith("\n") and
                (result_line=="" if fault or unstable else result_line.endswith("\n") and bool(result_line.strip())),
                "invalid checkpoint/result line")
        raw_lines = traces[owner].splitlines()
        target_indices = [i for i,s in enumerate(raw_lines) if relevant_line(s)]
        require(len(target_indices)>=9, "first snapshot not complete")
        lo,hi=target_indices[7],target_indices[8]
        writes=[]
        releases=[]
        for i,s in enumerate(raw_lines):
            if re.match(r"^\d+\.\d+\s+write\(1(?:<|,)",s):
                m=re.fullmatch(r'\d+\.\d+\s+write\(1<pipe:\['+str(pipes["stdout"])+
                               r'\]>, (.*), (\d+)\)\s+= (\d+)',s)
                require(m is not None, "wrong stdout pipe or incomplete write")
                payload=buffer_bytes(m[1])
                require(int(m[2])==int(m[3])==len(payload),"short stdout write")
                writes.append((i,payload))
            if re.match(r"^\d+\.\d+\s+read\(0(?:<|,)",s):
                m=re.fullmatch(r'\d+\.\d+\s+read\(0<pipe:\['+str(pipes["stdin"])+
                               r'\]>, (.*), 64\)\s+= 9',s)
                require(m is not None and buffer_bytes(m[1])==b"continue\n",
                        "wrong release pipe, payload or extent")
                releases.append(i)
        want=[checkpoint_line.encode("utf-8")]
        if not fault and not unstable:
            want.append(result_line.encode("utf-8"))
        require([v for _,v in writes]==want and len(releases)==1 and
                lo<writes[0][0]<releases[0]<hi, "unexpected stdout or checkpoint ordering")
        if not fault and not unstable:
            close_index=next(i for i,s in enumerate(raw_lines) if s==close_line[0].group())
            require(close_index<writes[1][0], "result published before lease close")
    i = 0
    events = []
    for index, role in enumerate(plan):
        name, path = names[role], paths[role]
        require(i<len(lines), "missing target open")
        opening = r'openat\('+re.escape(lease_tag)+r', "'+re.escape(name)+r'", O_RDONLY\|O_NONBLOCK\|O_NOFOLLOW\|O_CLOEXEC\)\s+= '
        if namespace_change is not None and index>=2 and name not in second_images:
            require(re.fullmatch(opening+r"-1 ENOENT \(No such file or directory\)",lines[i])
                    is not None,"missing member not witnessed by exact ENOENT")
            i+=1
            events.append(dict(name=name,errno=2,bytes=0,sha256=None))
            continue
        m = re.fullmatch(opening+r'(\d+)<'+re.escape(path)+r'>', lines[i])
        require(m is not None and int(m[1])>2 and m[1]!=lease[0],
                "wrong target open or parent fd")
        fd = re.escape(m[1]+"<"+path+">")
        i += 1
        failed = fault and name == target and (checkpoint_line is None or index>=2)
        payload = second_images[name] if unstable and index>=2 else images[name]
        size = len(payload)
        expected = "-1 EIO (Input/output error)" if failed else str(size)
        require(i<len(lines),"missing first read")
        read = re.fullmatch(r"read\("+fd+r", (.*), "+
                            str(limits[role]+1)+r"\)\s+= "+re.escape(expected),lines[i])
        require(read is not None, "wrong first read, extent or errno")
        if failed:
            require(re.fullmatch(r"0x[0-9a-fA-F]+",read[1]) is not None,
                    "failed read unexpectedly returned bytes")
        else:
            require(buffer_bytes(read[1])==payload,"read payload differs")
        i += 1
        if not failed:
            require(i<len(lines) and re.fullmatch(r'read\('+fd+r', "", '+
                    str(limits[role]+1-size)+r'\)\s+= 0', lines[i]) is not None,
                    "missing exact EOF")
            i += 1
        require(i<len(lines) and re.fullmatch(r"close\("+fd+r"\)\s+= 0",lines[i]) is not None,
                "missing checked reader close")
        i += 1
        events.append(dict(name=name,errno=5 if failed else 0,bytes=0 if failed else size,
                           sha256=None if failed else sha(payload)))
    require(i==len(lines),"unexpected target operation or retry")
    return dict(pid=int(owner),lease_fd=int(lease[0]),events=events,
                errno=5 if fault else 0,lease_closed=True)


def geometry_name(target_label, phase, role):
    require(target_label in ("anchor", "intent") and
            phase in ("prepared", "control", "fault", "active") and role in ROLES,
            "unknown geometry evidence identity")
    # Supervisor artifacts never occupy the observer's label-*.bin namespace.
    return f"geometry-{target_label}-{phase}-{role}-fiemap.bin"


def check_emitted(evidence, label, fault):
    require(type(fault) is bool, "unknown observer boundary")
    emitted = {p.name for p in evidence.glob(label+"-*.bin")}
    expected = set() if fault else {label+"-anchor.bin", label+"-ledger.bin"}
    require(emitted == expected,
            f"observer image namespace differs: expected {sorted(expected)}, got {sorted(emitted)}")


def check_result(code, stdout, stderr, fault):
    if fault:
        require(code==1 and stdout=="" and stderr.startswith("Traceback (most recent call last):")
                and stderr.splitlines()[-1]=="OSError: [Errno 5] Input/output error",
                "unexpected native refusal")
    else:
        require(code==0 and stderr=="","control failed")
