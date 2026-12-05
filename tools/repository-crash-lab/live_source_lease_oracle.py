"""Frozen live-source/lease matrix and independent application/syscall oracle."""
import json
import re
from integrated_crash_oracle import require, sha
from pack_lease_trace_oracle import events
from recovery_source_oracle import scope_for, verify_stages

SUITES = ("sha256", "blake3")
# Observed record count, Pack present, expected source count, issue, validate,
# transport attempts, terminal refusal. Source history is provisioned separately.
CASES = {
    "abort-review": (1, False, 1, True, True, 3, None),
    "reconcile-review": (1, True, 1, True, True, 3, None),
    "prepared-review": (2, True, 2, True, True, 3, None),
    "older": (2, True, 1, False, False, 1, "observed current differs from trusted checkpoint"),
    "lease-gap": (2, True, 2, True, False, 1, "foreign or reused provider proposal"),
    "advance-before": (2, True, 2, True, False, 2, "provider changed before validation"),
    "advance-final": (2, True, 2, True, False, 3, "provider changed during validation"),
    "stop-before": (2, True, 2, True, False, 2, "host unavailable"),
    "stop-final": (2, True, 2, True, False, 3, "host unavailable"),
    "replay": (2, True, 2, True, False, 2, "provider challenge or epoch mismatch"),
    "restart": (2, True, 2, True, False, 2, "provider challenge or epoch mismatch"),
    "stop-issue": (2, True, 2, False, False, 1, "host unavailable"),
}
MODES = tuple(s+"-"+n for s in SUITES for n in CASES)


def canonical(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def parse(raw):
    require(type(raw) is str and 0 < len(raw) <= 4096, "bad transcript extent")
    v = json.loads(raw)
    require(canonical(v) == raw, "noncanonical transcript")
    return v


def hexid(v):
    return type(v) is str and re.fullmatch(r"[0-9a-f]{64}", v) is not None


def verify_outcome(mode, row, digest):
    suite, name = mode.split("-", 1)
    count, present, cp_count, issued, valid, attempts, error = CASES[name]
    gap = name == "lease-gap"
    i, c = row["issued"], row["consumed"]
    require(suite in SUITES and row["scenario"] == name and row["history_sha256"] == digest and
            row["gap"] is gap and row["revision"] == 0 and row["authority"] == "NONE",
            "source binding differs")
    require(hexid(i["lease_id"]) and hexid(c["lease_id"]) and
            (i["lease_id"] != c["lease_id"]) is gap, "lease identity differs")
    require(i == dict(issued=issued, error=None if issued else error,
                      state="pending" if issued else "closed", lease_id=i["lease_id"],
                      ordinal=1, scope=scope_for(count, present)), "issue receipt differs")
    require(c == dict(validated=valid, error=error if issued else "foreign or reused provider proposal",
                      replay_denied=True, reissue_denied=True, state="closed",
                      lease_id=c["lease_id"], ordinal=2, authority="NONE", ack_status="UNKNOWN"),
            "consume receipt differs")
    require(len(row["provider"]["calls"]) == attempts, "reader attempt inventory differs")


def verify_provider(mode, row, history, newer, binding, identity, suite_id, path):
    """Reconstruct exact request/reply/control inventory from supplied fixture.

    Frame tip is read from the independently generated host history, not
    the observed namespace. Full independent framing audit is a later gate.
    """
    _, name = mode.split("-", 1)
    _, _, cp_count, _, _, attempts, _ = CASES[name]
    calls, sources = row["provider"]["calls"], row["provider"]["sources"]
    require(len(sources) == 1 + (name == "restart"), "host count differs")
    expected = [[] for _ in sources]
    epochs = []
    pids = []
    for k, source in enumerate(sources):
        start = source[0]
        ready = start["ready"]
        epoch, pid = ready["epoch"], ready["pid"]
        require(hexid(epoch) and epoch not in epochs and type(pid) is int and
                pid > 0 and pid != row["pid"] and pid not in pids and
                ready == dict(ready=True, pid=pid, epoch=epoch, generation=1), "host identity differs")
        epochs.append(epoch)
        pids.append(pid)
        inventory = start["fd_inventory"]
        require(type(inventory) is dict and inventory and
                all(type(v) is str and v != str(path) and not v.startswith(str(path)+"/")
                    for v in inventory.values()), "host namespace descriptor")
        require(start == dict(kind="start", ready=ready, parent=row["pid"],
                              repository=identity.repository.hex(), ledger=identity.ledger.hex(),
                              binding=binding.__dict__, suite=suite_id, history=history.hex(),
                              fd_inventory=inventory), "host provisioning differs")
        expected[k].append(start)

    def stop(k):
        expected[k] += [dict(kind="control", request=canonical({"op":"stop"}),
                             response=canonical({"stopped":True})), dict(kind="exit", exitcode=0)]

    stopped = set()
    seen = set()
    first = None
    generation = 1
    current = history
    if name == "stop-issue":
        stop(0)
        stopped.add(0)
    for n, call in enumerate(calls, 1):
        request = parse(call["request"])
        challenge = request.get("challenge")
        require(hexid(challenge) and challenge not in seen and
                request == dict(op="read", challenge=challenge), "challenge inventory differs")
        seen.add(challenge)
        k = int(name == "restart" and n == 2)
        if k:
            stop(0)
            stopped.add(0)
        if (n == 2 and name == "advance-before") or (n == 3 and name == "advance-final"):
            generation = 2
            current = newer
            expected[0].append(dict(kind="control",
                request=canonical(dict(op="advance", expected=1, history=newer.hex())),
                response=canonical(dict(advanced=True, generation=2, count=len(newer)//192))))
        if (n == 2 and name == "stop-before") or (n == 3 and name == "stop-final"):
            stop(0)
            stopped.add(0)
        injected = n == 2 and name == "replay"
        if injected:
            response, error, fd = first, None, None
        elif k in stopped:
            response, error, fd = None, "host unavailable", None
            expected[k].append(dict(kind="read", request=call["request"], response=None, error=error))
        else:
            count = len(current)//192
            require(count >= 1 and len(current) == count*192, "unexpected host history")
            response = canonical(dict(epoch=epochs[k], generation=generation, challenge=challenge,
                checkpoint=dict(repository=identity.repository.hex(), ledger=identity.ledger.hex(),
                    binding=binding.__dict__, suite=suite_id, count=count, tip=current[-32:].hex())))
            error, fd = None, call["fd"]
            require(type(fd) is int and fd > 2 and fd != row["lease_fd"], "bad provider socket descriptor")
            expected[k].append(dict(kind="read", request=call["request"], response=response))
        require(call == dict(request=call["request"], response=response, error=error,
                             fd=fd, epoch=epochs[k], injected=injected), "provider transport differs")
        if n == 1:
            first = response
    for k in range(len(sources)-1, -1, -1):
        if k not in stopped:
            stop(k)
    require(sources == expected, "host event inventory differs")
    return pids


def verify_child_receipts(mode,row,evidence,label,pids):
    """Bind the exact-child inventory to the independently checked host PID.

    No expected child after the stop-issue cut or after the provider stack
    closes. Any unrelated or exited child fails the original/new contracts.
    """
    _,name=mode.split("-",1)
    def read(phase):
        return json.loads((evidence/(label+"-"+phase+"-children.json")).read_text())
    for phase in ("first","second"):
        receipt=read(phase+"-after-verifier")
        if name=="stop-issue":
            require(receipt==dict(no_children=True,children=[]),"unexpected stopped-provider child")
            continue
        pid=pids[0]
        fields=receipt.get("provider",{})
        require(receipt==dict(no_children=False,expected_provider=pid,before=[pid],after=[pid],
                              exited=None,provider=fields,parent=row["pid"]) and
                type(fields) is dict and fields.get("PPid")==str(row["pid"]) and
                fields.get("Tgid")==str(pid) and
                fields.get("State","").split(" ",1)[0] in ("R","S","D","I"),
                "provider child receipt differs")
    require(read("after-provider")==dict(no_children=True,children=[]),
            "provider cleanup left a child")


def verify_provider_stages(traces, row, path, evidence, label, host_script, pids):
    result = verify_stages(traces, row, path, evidence, label)
    root = events(traces[str(row["pid"])])
    tag = f'{row["lease_fd"]}<{path}>'
    locks = [t for t,c in root if c.startswith(f"flock({tag},")]
    close = [t for t,c in root if re.fullmatch(re.escape(f"close({tag})")+r"\s+= 0", c)]
    require(len(close) == 1, "missing lease close")
    def time(phase, content=None):
        p = evidence/(label+"-"+phase+".json")
        if content is not None:
            require(json.loads(p.read_text()) == content, "stage content differs")
        hits = [t for t,c in root if c.startswith("write(") and f"<{p}>" in c
                and re.search(r"\s+= "+str(p.stat().st_size)+r"$", c)]
        require(len(hits) == 1, "missing or repeated provider marker")
        return hits[0]
    issue, consume = time("issue",row["issued"]), time("consume",row["consumed"])
    listings = [t for t,c in root if c.startswith(f'openat({tag}, ".", ')]
    pack = str(path/"pack.lab")
    if row["verifiers"]:
        ends = [t for t,c in root if re.fullmatch(r"close\(\d+<"+re.escape(pack)+r">\)\s+= 0", c)]
    else:
        ends = [t for t,c in root if c.startswith(f'openat({tag}, "pack.lab", ')]
    require(len(ends)==2 and len(listings)==2, "missing physical boundary")
    last = ends[0]
    for n, call in enumerate(row["provider"]["calls"],1):
        begin = time(f"source-{n}-begin",dict(request=call["request"]))
        end = time(f"source-{n}-end",call)
        if n == 1:
            require(last < begin < end < issue, "first provider read outside issue bracket")
        else:
            require(max(last,ends[1],issue) < begin < end < consume, "provider read outside consume bracket")
        if call["fd"] is not None:
            # CPython Connection frames each payload with a four-byte length.
            # Sum actual successful root read/write sizes on the recorded
            # socket within the marker interval; fragmented reads are allowed.
            sizes = {"read":0, "write":0}
            for t,c in root:
                if begin < t < end:
                    m = re.match(r"(read|write)\("+str(call["fd"])+r"(?:<.*>)?, .*\)\s+= (\d+)$",c)
                    if m:
                        sizes[m[1]] += int(m[2])
            require(sizes == dict(write=4+len(call["request"]), read=4+len(call["response"])),
                    "actual provider socket byte extent differs")
        last=end
    transcript = time("provider-transcript",row["provider"])
    require(consume < transcript < close[0], "provider transcript outside lease")
    for pid in pids:
        child=events(traces[str(pid)])
        execs=[t for t,c in child if c.startswith("execve(") and
               '"'+str(host_script)+'"' in c and '"--worker"' in c and c.endswith("= 0")]
        exits=[t for t,c in child if re.fullmatch(r"exit_group\(0\)\s+= \?",c)]
        require(len(execs)==len(exits)==1 and locks[0]<execs[0]<exits[0]<transcript,
                "host process outside native lease")
    return dict(result, provider_reads=len(row["provider"]["calls"]), hosts=len(pids),
                host_exit_before_close=True, source_bracket=True)
