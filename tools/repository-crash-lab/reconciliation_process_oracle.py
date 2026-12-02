"""Independent receipt constraints for the six qualified process cut shapes."""
from anchor_install_cut_oracle import MODES, POST_MODES, ACK_MODES, target, verify, valid_inode
from integrated_crash_oracle import require, sha

ALL_MODES = MODES + POST_MODES + ACK_MODES


def expected_verdict(mode):
    count = target(mode)
    if mode in MODES:
        return "RESIDUAL_TEMP" if count else "MISSING_ANCHOR"
    return "EXACT_OBSERVED_ONLY"


def verify_observation(row, receipt, images):
    verify(row)  # all previous process cut gates remain mandatory
    mode = row["mode"]
    require(type(receipt["pid"]) is int and receipt["pid"] > 0 and
            type(receipt["lease_fd"]) is int and receipt["lease_fd"] > 2 and
            receipt["directory_inode"] == row["directory_inode"] and
            receipt["cloexec"] is True and receipt["stable_twice"] is True and
            receipt["lease_closed"] is True and receipt["contention"] == "blocked",
            "observer identity or lease differs")
    require(receipt["names"] == row["names"] and
            receipt["temp_name"] == (f"anchor-{target(mode)}.tmp" if mode in MODES else None) and
            receipt["verdict"] == expected_verdict(mode) and receipt["authority"] == "NONE",
            "observer classification differs")
    require(set(images) == set(receipt["files"]) == {"anchor", "ledger", "temp"},
            "unexpected file roles")
    for role, data in images.items():
        file = receipt["files"][role]
        if data is None:
            require(file is None, "missing file differs")
        else:
            require(type(file) is dict and file["bytes"] == len(data) and
                    file["sha256"] == sha(data) and valid_inode(file["inode"]) and
                    file["inode"][0] == row["directory_inode"][0], "observed image differs")
    if mode not in MODES:
        require(receipt["files"]["anchor"]["inode"] == row["installed_inode"],
                "installed identity changed")
