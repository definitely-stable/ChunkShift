"""Observe an actual .prepare orphan without renaming or adopting it."""
import integrated_pack_observer as observer
from integrated_crash_oracle import NAME

if __name__=="__main__":
    observer.PACK_NAME=NAME
    observer.main()
