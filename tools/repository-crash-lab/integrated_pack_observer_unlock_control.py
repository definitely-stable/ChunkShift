"""Hosted-only physical regression control; its diagnostic is never accepted."""
from integrated_pack_observer import main

if __name__=="__main__":
    main(unlock_control=True)
