#!/usr/bin/env bash
# Offline replay of three frozen snapshots, independent of git history.
set -euo pipefail
umask 077
ulimit -t 48
ulimit -v 393216
unset PYTHONHOME PYTHONPATH
export PYTHONHASHSEED=987
python=${PYTHON:-python3}
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
data="$here/../../docs/research/results/data"
one="$data/REPO-VERIFY-001-20270101-001/results.json"
two="$data/REPO-VERIFY-001-20270101-002/results.json"
three="$data/REPO-VERIFY-001-20270101-003/results.json"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

# Check all raw records and reconstruction inputs before applying any patch.
sha256sum --check <<EOF
089d702b16a360c2b6484756278277f4bd8f4cf8a1922229246772ca05684944  $one
f2dee6726ba468b4ef8cc6c03d03fde2841b9a5bf127841e7851a3cceb8f4a6e  $two
5ccf6f19cc41486bb87f0847331c5806fc303cf02d673b39bc334150227af7de  $three
58b97a48dd95020902e4876b082aa90bf7069616cbe29b50fa47b7678bed9281  $here/restore-v1.diff
8d81ccf958ceed91940bda397f1fbf8b48adcead5c5cdb2be43815e37297927f  $here/restore-v2.diff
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

restore_snapshot() {
    local source="$1" destination="$2" patch="$3" capture="$4"
    mkdir -- "$destination"
    cp -- "$source"/{README.md,checker.py,machine.py,oracle.py,run.py,test_checker.py} "$destination/"
    git -C "$destination" apply --no-index --unidiff-zero -p0 "$patch"
    check_sources "$destination" "$capture"
}

replay_snapshot() {
    "$python" -B -S "$1/test_checker.py"
    "$python" -B -S "$1/run.py" verify "$2"
}

check_sources "$here" "$three"
restore_snapshot "$here" "$work/v2" "$here/restore-v2.diff" "$two"
restore_snapshot "$work/v2" "$work/v1" "$here/restore-v1.diff" "$one"
replay_snapshot "$work/v1" "$one"
replay_snapshot "$work/v2" "$two"
replay_snapshot "$here" "$three"
