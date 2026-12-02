"""Exact outcomes for controlled physical observer fixtures, not a recovery oracle."""
import json
from integrated_crash_oracle import require

VERDICTS = {
    "control-exact": "EXACT_OBSERVED_ONLY",
    "missing-anchor": "MISSING_ANCHOR",
    "missing-ledger": "MISSING_LEDGER",
    "residual-temp": "RESIDUAL_TEMP",
    "corrupt-anchor": "INVALID_ANCHOR",
    "foreign-anchor": "INVALID_ANCHOR",
    "corrupt-ledger": "INVALID_LEDGER",
    "partial-ledger": "INCOMPLETE_LEDGER",
    "ledger-behind": "LEDGER_BEHIND",
    "ledger-ahead": "UNANCHORED_EXTENSION",
    "tip-conflict": "TIP_CONFLICT",
}
ERRORS = {
    "unknown-name": "ValueError: unexpected namespace member",
    "two-temps": "ValueError: ambiguous temporary names",
    "wrong-inode": "ValueError: wrong namespace",
    "held-lease": "BlockingIOError: [Errno 11] Resource temporarily unavailable",
    "symlink-anchor": "OSError: [Errno 40] Too many levels of symbolic links: 'anchor.lab'",
    "hardlink-anchor": "ValueError: unexpected file type, link, mount or extent",
    "fifo-anchor": "ValueError: unexpected file type, link, mount or extent",
    "oversized-anchor": "ValueError: unexpected file type, link, mount or extent",
    "oversized-ledger": "ValueError: unexpected file type, link, mount or extent",
}
MODES = tuple(VERDICTS) + tuple(ERRORS)


def verify(mode, code, stdout, stderr, before, after, *, emitted):
    require(mode in MODES and before == after, "fixture changed or unknown mode")
    require(type(code) is int and type(stdout) is str and type(stderr) is str,
            "invalid process receipt")
    if mode in ERRORS:
        lines = stderr.splitlines()
        require(code == 1 and stdout == "" and not emitted and
                bool(lines) and lines[0] == "Traceback (most recent call last):" and
                lines[-1] == ERRORS[mode], "wrong physical refusal")
        return None
    require(code == 0 and stderr == "", "observer unexpectedly failed")
    row = json.loads(stdout)
    require(row["verdict"] == VERDICTS[mode] and row["authority"] == "NONE" and
            row["stable_twice"] is True and row["lease_closed"] is True and
            row["cloexec"] is True and row["contention"] == "blocked" and
            type(row["pid"]) is int and row["pid"] > 0 and
            type(row["lease_fd"]) is int and row["lease_fd"] > 2 and
            row["directory_inode"] == before["directory"]["inode"] and
            row["names"] == sorted(before["members"]), "invalid observer receipt")
    expected = {}
    for role, name in (("anchor", "anchor.lab"), ("ledger", "intent.lab"),
                       ("temp", "anchor-1.tmp")):
        entry = before["members"].get(name)
        expected[role] = None if entry is None else dict(
            bytes=entry["size"], sha256=entry["sha256"], inode=entry["inode"])
    require(row["files"] == expected and set(emitted) ==
            {role for role, entry in expected.items() if entry is not None} and
            row["temp_name"] == ("anchor-1.tmp" if expected["temp"] else None),
            "image receipt differs")
    return row
