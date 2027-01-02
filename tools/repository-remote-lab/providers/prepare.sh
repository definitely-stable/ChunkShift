#!/usr/bin/env bash
# Install outside the checkout. The probe itself needs no public network access.
set -euo pipefail
umask 077
if [[ $# != 1 || $1 != /* || $(uname -sm) != 'Linux x86_64' ]]; then
  echo 'usage on Linux x64: bash prepare.sh /short/new/private/directory' >&2
  exit 2
fi
target=$(realpath -m "$1")
cd "$(dirname "$0")"
source_dir=$PWD
if [[ $target/ == "$(git rev-parse --show-toplevel)/"* || -e $target || -L $target ]]; then
  echo 'Choose a new tools directory outside this checkout' >&2
  exit 2
fi
mkdir -m 700 "$target"
cd "$target"
mkdir home tmp bin
export HOME=$target/home TMPDIR=$target/tmp XDG_CACHE_HOME=$target/home/cache XDG_CONFIG_HOME=$target/home/config
export NPM_CONFIG_USERCONFIG=/dev/null NPM_CONFIG_CACHE=$HOME/npm PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1
cp "$source_dir"/package{,-lock}.json .
npm ci --ignore-scripts --no-audit --no-fund --registry=https://registry.npmjs.org
python3 -m pip --isolated install --index-url https://pypi.org/simple --no-cache-dir --no-input \
  --target site --only-binary=:all: --require-hashes -r "$source_dir/requirements.lock"
curl -q -fsSL --proto '=https' --proto-redir '=https' --max-filesize 60000000 --max-time 120 \
  https://github.com/seaweedfs/seaweedfs/releases/download/4.60/linux_amd64.tar.gz -o tmp/weed.tar.gz
echo 'd1c8c636b15d227ef60415f4814586cd534b841b1685215a3ea4a6dc40573650  tmp/weed.tar.gz' | sha256sum --check
tar -xzf tmp/weed.tar.gz -C bin --no-same-owner weed
echo 'b4734c8bd2fe437b103e814c6b55110809aab4d3582c6a8fdb8d918777e7c67a  bin/weed' | sha256sum --check
echo '2fd184b4c58d85c1379668be2e3bd8531ef4ea37a455cc1c56e293974618169e  node_modules/@cloudflare/workerd-linux-64/bin/workerd' | sha256sum --check
