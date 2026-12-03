"""Hosted-only absent-to-present Pack matrix."""
from functools import partial
from run_anchor_lease_lifetime import run_matrix
from run_integrated_pack_instability import case
from pack_appearance_oracle import MODES

if __name__=="__main__":
    run_matrix(MODES,partial(case,appearance=True),evidence_name="repository-integrated-pack-appearance-evidence",
               qualification="integrated-pack-appearance-only")
