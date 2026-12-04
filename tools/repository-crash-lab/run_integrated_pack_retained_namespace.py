"""Hosted-only retained Pack namespace matrix."""
from functools import partial
from run_anchor_lease_lifetime import run_matrix
from run_integrated_pack_instability import case
from pack_retained_namespace_oracle import MODES

if __name__=="__main__":
    run_matrix(MODES,partial(case,retained=True,namespace=True),evidence_name="repository-integrated-pack-retained-namespace-evidence",
               qualification="integrated-pack-retained-namespace-only")
