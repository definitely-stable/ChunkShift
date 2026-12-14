"""Frozen paired experiment population; no backend imports."""
from protected_ref_plan import req, command, NONCLAIMS as BASE_NONCLAIMS
from resource_fencing_oracle import initial, expected, invariant

QUALIFICATION = "SQLITE_FULL_EXTRA_IO_ORDERING_ONLY"
NONCLAIMS = dict(BASE_NONCLAIMS, native_io_fault_qualified=False,
                 device_persistence_qualified=False, windows_ordering_qualified=False)
MODES = ("FULL", "EXTRA")
COMMITS = ("ACTIVATED", "PREPARED", "MODEL_COMMITTED")


def plan():
    a = req()
    aa = command("activate", "A")
    ab = command("activate", "B")
    pa = command("prepare", "gA")
    pb = command("prepare", "gB")
    ca = command("normal", a)
    b = req(op="opB", ref="gA", revision=1, candidate="gB")
    ready = [aa, pa]
    published = [*ready, ca]
    return [
        ("activate-first", [], aa),
        ("activate-same", [aa], aa),
        ("activate-other", [aa], ab),
        ("prepare", [aa], pa),
        ("publish-first", ready, ca),
        ("publish-second", [*published, pb], command("normal", b)),
        ("stale", [*ready, ab], ca),
        ("wrong-ref", ready, command("normal", dict(a, expected_ref="gB"))),
        ("wrong-revision", ready, command("normal", dict(a, expected_revision=1))),
        ("wrong-parent", [*ready, pb, ca], command("normal", b)),
        ("duplicate-op", published, command("normal", dict(a, owner="B"))),
        ("history", published, command("reconcile", a)),
        ("binding-conflict", published, command("reconcile", dict(a, owner="B"))),
        ("absent", ready, command("reconcile", a)),
    ]


def prediction(setup, cmd):
    state = initial()
    for entry in setup:
        state, status = expected(state, entry["mode"], entry["arg"])
        assert status in COMMITS
    target, status = expected(state, cmd["mode"], cmd["arg"])
    invariant(state)
    invariant(target)
    return state, target, status


def markers(cmd, status):
    out = ["entry"]
    if cmd["mode"] != "reconcile":
        out += ["before-begin", "locked"]
    if status in COMMITS:
        if cmd["mode"] == "activate":
            out += ["after-grant"]
        elif cmd["mode"] == "normal":
            out += ["after-ref", "after-record"]
        out += ["before-commit", "after-commit"]
    return out + ["returned"]
