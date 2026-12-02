"""Hosted process-only matrix, fresh observer after accepted cut supervision."""
import json
import subprocess
import sys

from anchor_install_cut_cases import case
from lease_lifetime_cases import assert_no_children, contend
from reconciliation_process_oracle import ALL_MODES, verify_observation
from integrated_crash_oracle import require
from run import ROOT, LAB
from run_anchor_lease_lifetime import run_matrix


def observe_case(mode, point, device, source, data, anchors, evidence):
    row = case(mode, point, device, source, data, anchors, evidence)
    # case has reaped both participants and proved the original lease released.
    path = point / mode
    label = mode + "-observer"
    dev, ino = row["directory_inode"]
    result = subprocess.run(
        [sys.executable, "-B", str(LAB / "reconciliation_observer.py"),
         str(path), str(evidence), label, str(dev), str(ino), "cd"*32, "ab"*32],
        cwd=ROOT, capture_output=True, text=True, timeout=90, close_fds=True)
    (evidence / (label+".stderr")).write_text(result.stderr, encoding="utf-8")
    (evidence / (label+".json")).write_text(result.stdout, encoding="utf-8")
    require(result.returncode == 0 and result.stderr == "", "observer failed: "+result.stderr)
    receipt = json.loads(result.stdout)
    images = {}
    for role in ("anchor", "ledger", "temp"):
        original = evidence / (mode+"-"+role+".bin")
        fresh = evidence / (label+"-"+role+".bin")
        require(original.exists() == fresh.exists(), "image presence changed")
        images[role] = original.read_bytes() if original.exists() else None
        if original.exists():
            require(fresh.read_bytes() == images[role], "fresh read differs")
    verify_observation(row, receipt, images)
    assert_no_children(evidence, label+"-after")
    row["observer_final_contention"] = contend(path, evidence, label+"-final", "acquired")
    row["observer"] = receipt
    return row


if __name__ == "__main__":
    run_matrix(ALL_MODES, observe_case, evidence_name="repository-reconciliation-process-evidence",
               qualification="reconciliation-process-observation-only")
