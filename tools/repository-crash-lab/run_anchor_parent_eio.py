"""Hosted-only separate anchor parent barrier EIO matrix."""
from run_anchor_temp_eio import main as run_matrix


def main():
    run_matrix(parent_barrier=True)


if __name__=="__main__":
    main()
