"""Independent fixed physical matrix and stage ordering oracle."""
import re
from integrated_crash_oracle import require
from pack_lease_trace_oracle import events

SUITES = ("sha256", "blake3")
# observed history, Pack present, external checkpoint count, foreign repo,
# actual lease gap, expected issue, expected validation, issue refusal.
CASES = {
    "abort-review": (1, False, 1, False, False, True, True, None),
    "reconcile-review": (1, True, 1, False, False, True, True, None),
    "prepared-review": (2, True, 2, False, False, True, True, None),
    "missing-checkpoint": (2, True, None, False, False, False, False,
                           "missing independent checkpoint"),
    "older-checkpoint": (2, True, 1, False, False, False, False,
                         "observed current differs from trusted checkpoint"),
    "rollback-pair": (1, True, 2, False, False, False, False,
                      "observed current differs from trusted checkpoint"),
    "foreign-repository": (2, True, 2, True, False, False, False,
                            "checkpoint binding mismatch"),
    "lease-gap": (2, True, 2, False, True, True, False, None),
}
MODES = tuple(s+"-"+m for s in SUITES for m in CASES)


def scope_for(count, present):
    return "REVIEW_PREPARED" if count == 2 else (
        "REVIEW_RECONCILE" if present else "REVIEW_ABORT")


def verify_outcome(mode, row, digest):
    suite, name = mode.split("-", 1)
    count, present, cp_count, foreign, gap, issued, validated, refusal = CASES[name]
    require(suite in SUITES and row["checkpoint_sha256"] == digest and
            row["gap"] is gap and row["revision"] == 0 and row["authority"] == "NONE",
            "source receipt differs")
    i, c = row["issued"], row["consumed"]
    require(type(i["lease_id"]) is str and re.fullmatch(r"[0-9a-f]{64}", i["lease_id"]) and
            type(c["lease_id"]) is str and re.fullmatch(r"[0-9a-f]{64}", c["lease_id"]) and
            (i["lease_id"] != c["lease_id"]) is gap, "lease epoch receipt differs")
    require(i == dict(issued=issued, error=refusal,
                      state="pending" if issued else "closed", lease_id=i["lease_id"],
                      ordinal=1, scope=scope_for(count, present)), "issue outcome differs")
    require(c == dict(validated=validated, error=None if validated else
                      "foreign, reused or wrong-scope proposal",
                      replay_denied=True, reissue_denied=True, state="closed",
                      lease_id=c["lease_id"], ordinal=2,
                      authority="NONE", ack_status="UNKNOWN"), "consume outcome differs")


def verify_stages(traces, row, path, evidence, label):
    """Check actual marker writes against physical read/lease boundaries.

    The accepted full fd lifecycle oracle separately checks every Pack read,
    inherited verifier, contender, and lock transition.
    """
    root = events(traces[str(row["pid"])])
    tag = f'{row["lease_fd"]}<{path}>'
    pack = str(path/"pack.lab")
    locks = [t for t,c in root if c.startswith(f"flock({tag},")]
    lease_close = [t for t,c in root if re.fullmatch(
        re.escape(f"close({tag})")+r"\s+= 0", c)]
    listings = [t for t,c in root if c.startswith(f'openat({tag}, ".", ')]
    opens = [t for t,c in root if c.startswith(f'openat({tag}, "pack.lab", ')]
    require(len(lease_close)==1 and len(listings)==len(opens)==2 and
            len(locks)==(3 if row["gap"] else 1), "stage trace inventory differs")
    if row["verifiers"]:
        ends = [t for t,c in root if re.fullmatch(
            r"close\(\d+<"+re.escape(pack)+r">\)\s+= 0", c)]
        require(len(ends)==2 and opens[0]<ends[0]<listings[1] and
                opens[1]<ends[1]<lease_close[0], "Pack snapshot close differs")
    else:
        ends = opens
    times = {}
    for phase in ("issue", "consume") + (("revoke",) if row["gap"] else ()):
        p = evidence/(label+"-"+phase+".json")
        writes = [t for t,c in root if c.startswith("write(") and f"<{p}>" in c
                  and re.search(r"\s+= "+str(p.stat().st_size)+r"$", c)]
        require(len(writes)==1, "missing or repeated stage write")
        times[phase]=writes[0]
    require(locks[0]<listings[0]<ends[0]<times["issue"]<listings[1] and
            listings[1]<ends[1]<times["consume"]<lease_close[0],
            "proposal outside snapshot/lease lifetime")
    if row["gap"]:
        require(times["issue"]<times["revoke"]<locks[1]<locks[2]<listings[1],
                "revoke did not precede actual unlock/relock")
    return dict(issue_before_second=True, consume_before_close=True,
                revoke_before_gap=row["gap"], continuous=not row["gap"])
