"""Hosted-only pre-install anchor process cuts; shared qualified mount harness."""
from run_anchor_lease_lifetime import run_matrix
from anchor_install_cut_cases import case
from anchor_install_cut_oracle import MODES


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-anchor-preinstall-evidence",
               qualification="anchor-preinstall-process-only")
