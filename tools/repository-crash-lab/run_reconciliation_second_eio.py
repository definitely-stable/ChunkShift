"""Hosted-only second snapshot matrix entrypoint."""
from run_reconciliation_read_eio import main

if __name__=="__main__":
    main(second_snapshot=True)
