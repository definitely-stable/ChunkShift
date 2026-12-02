"""Hosted-only post-install, pre-parent-fsync process cuts."""
from run_anchor_lease_lifetime import run_matrix
from anchor_install_cut_cases import case
from anchor_install_cut_oracle import POST_MODES


if __name__=="__main__":
    run_matrix(POST_MODES,case,evidence_name="repository-anchor-postinstall-evidence",
               qualification="anchor-postinstall-process-only")
