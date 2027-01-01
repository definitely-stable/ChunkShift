#!/usr/bin/env bash
# Offline replay of both frozen snapshots, independent of git history.
set -euo pipefail
umask 077
ulimit -t 48
ulimit -v 393216
unset PYTHONHOME PYTHONPATH
export PYTHONHASHSEED=987
python=${PYTHON:-python3}
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
data="$here/../../docs/research/results/data"
previous="$data/REPO-VERIFY-001-20270101-001/results.json"
current="$data/REPO-VERIFY-001-20270101-002/results.json"
patch="$here/restore-v1.diff"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

# Check both raw records and the reconstruction input before applying it.
sha256sum --check <<EOF
089d702b16a360c2b6484756278277f4bd8f4cf8a1922229246772ca05684944  $previous
f2dee6726ba468b4ef8cc6c03d03fde2841b9a5bf127841e7851a3cceb8f4a6e  $current
58b97a48dd95020902e4876b082aa90bf7069616cbe29b50fa47b7678bed9281  $patch
EOF

check_sources() {
    "$python" -I -S -B - "$1" "$2" <<'PY'
from hashlib import file_digest
import json
from pathlib import Path
import sys

folder, record = map(Path, sys.argv[1:])
manifest = json.loads(record.read_text(encoding="utf-8"))["definition"]["sourcesSha256"]
for name, expected in manifest.items():
    with (folder / name).open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != expected:
            raise SystemExit(f"source mismatch in {folder / name}")
PY
}

check_sources "$here" "$current"
cp -- "$here"/{README.md,checker.py,machine.py,oracle.py,run.py,test_checker.py} "$work/"
git -C "$work" apply --no-index --unidiff-zero -p0 "$patch"
check_sources "$work" "$previous"

"$python" -B -S "$work/test_checker.py"
"$python" -B -S "$work/run.py" verify "$previous"
"$python" -B -S "$here/test_checker.py"
"$python" -B -S "$here/run.py" verify "$current"
