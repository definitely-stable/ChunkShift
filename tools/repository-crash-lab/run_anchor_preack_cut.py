"""Hosted-only process cuts after parent fsync/readback/close and before ACK."""
from run_anchor_lease_lifetime import run_matrix
from anchor_install_cut_cases import case
from anchor_install_cut_oracle import ACK_MODES


if __name__=="__main__":
    run_matrix(ACK_MODES,case,evidence_name="repository-anchor-preack-evidence",
               qualification="anchor-preack-process-only")
