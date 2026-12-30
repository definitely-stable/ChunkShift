#!/bin/bash
# Laboratory-only disposable trees. Run from a full Linux checkout.
set -euo pipefail
if [[ $# != 2 ]]; then
  echo "usage: bash hygiene.sh /path/to/nuget/mirror /path/to/new/output" >&2
  exit 2
fi
feed=$(realpath -e "$1")
mkdir "$2"
run=$(realpath -e "$2")
lab=$(dirname "$(realpath -e "$0")")
cd "$(git -C "$lab" rev-parse --show-toplevel)"
export TMPDIR="$run/tmp" DOTNET_PROCESSOR_COUNT=4
export NUGET_PACKAGES="$run/packages" DOTNET_CLI_HOME="$run/home"
mkdir "$TMPDIR" "$run/tools" "$NUGET_PACKAGES" "$DOTNET_CLI_HOME"
dotnet --info > "$run/dotnet.txt"
uname -a > "$run/host.txt"
lscpu >> "$run/host.txt"
base=10fcd1943385071b347a17b9b0734129f56fb0f3
tools="$base"
git archive "$tools" -- benchmarks/core012/{pack,hygiene}.py benchmarks/scripts/core012_scanner_variants.py | tar -xf - -C "$run/tools"
for lane in none full prefix mutant; do
  out="$run/$lane"
  tree="$out/tree"
  mkdir -p "$tree"
  git archive "$base" -- global.json Directory.Build.props Directory.Packages.props README.md .editorconfig LICENSE src/ChunkShift tests/.editorconfig tests/ChunkShift.Tests tests/vectors | tar -xf - -C "$tree"
  cp "$lab/VerifyIntegrityHygieneTests.cs.in" "$tree/tests/ChunkShift.Tests/Manifest/VerifyIntegrityHygieneTests.cs"
  python3 -I -B - "$run" "$lane" <<'PY'
from pathlib import Path
import difflib, json, sys
run, lane = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0,str(run/'tools/benchmarks/core012'))
import pack, hygiene
out=run/lane
root=out/'tree'
probe=root/hygiene.VERIFIER
if pack.sha(probe)!='56bdc639dd51bda9c9c9c432ab87677e15d974440e0bf2b11e52027873df883b' or b'\r' in probe.read_bytes():
    raise ValueError('Verifier pin drift')
before=probe.read_text()
meta=pack.variants.generate(root,'old','scalar','none')
pack.pin_packages(root,'3.0.2')
if lane!='none':
    hygiene.apply(root,'full' if lane=='full' else 'touched')
if lane=='mutant':
    s=probe.read_text()
    line='probe.AsSpan(0, 1).Clear();'
    if s.count(line)!=1: raise ValueError('EOF anchor drift')
    probe.write_text(s.replace(line,'// Negative control omits the probe wipe.'))
(out/'verifier.diff').write_text(''.join(difflib.unified_diff(before.splitlines(True),probe.read_text().splitlines(True))))
meta['baseSha256']=pack.variants.sha(before)
meta['policy']=lane
meta['verifierSha256']=pack.sha(probe)
meta['kernelSha256']=pack.sha(root/pack.variants.KERNEL)
(out/'source.json').write_text(json.dumps(meta,indent=2))
PY
  (
    cd "$tree"
    project=tests/ChunkShift.Tests
    config="$lab/../../../tools/release-compat/NuGet.Isolated.config"
    sha256sum Directory.Packages.props "$project"/Manifest/VerifyIntegrity{Hygiene,Buffer}Tests.cs src/ChunkShift/Manifest/CsmIntegrityVerifier.cs src/ChunkShift/Chunking/{ChunkingKernel,ChunkBoundaryState}.cs > "$out/inputs.txt"
    dotnet restore "$project" --source "$feed" --configfile "$config" -m:1 -nr:false --disable-build-servers > "$out/restore.log"
    dotnet build "$project" -c Release --no-restore -m:1 -nr:false --disable-build-servers > "$out/build.log"
    export CHUNKSHIFT_HYGIENE_POLICY="$lane"
    if [[ "$lane" == mutant ]]; then export CHUNKSHIFT_HYGIENE_POLICY=prefix; fi
    for tfm in net8.0 net10.0; do
      rc=0
      dotnet test "$project" -c Release -f "$tfm" --no-restore --no-build -m:1 -nr:false --disable-build-servers \
        --filter "FullyQualifiedName~VerifyIntegrityHygieneTests|FullyQualifiedName~VerifyIntegrityBufferTests" \
        --logger "trx;LogFileName=$tfm.trx" --results-directory "$out" > "$out/$tfm.log" 2>&1 || rc=$?
      echo "$rc" > "$out/$tfm.rc"
      python3 -I -B - "$out/$tfm.trx" "$lane" "$rc" <<'PY'
import json,sys,xml.etree.ElementTree as ET
p,lane,rc=sys.argv[1:]
tests=ET.parse(p).findall('./{*}Results/{*}UnitTestResult')
wants={'empty','tiny','short','trailing','eof-fault','eof-cancel','eof-invalid','grow','reuse-shrink','long'} if lane=='mutant' else set()
seen=set()
fail=set()
prior=0
callbacks=set()
for t in tests:
    if 'VerifyIntegrityHygieneTests' not in t.attrib['testName']:
        assert 'VerifyIntegrityBufferTests' in t.attrib['testName'] and t.attrib['outcome']=='Passed'
        if 'Parallel_ThrowingAbortCallback_' in t.attrib['testName']:
            callbacks.add(t.attrib['testName'].split('.')[-1])
        prior+=1
        continue
    line,=[v for v in t.findtext('./{*}Output/{*}StdOut','').splitlines() if v.startswith('HYGIENE ')]
    row=json.loads(line.removeprefix('HYGIENE '))
    name=row['scenario']
    assert name not in seen and row['policy']==('prefix' if lane=='mutant' else lane)
    seen.add(name)
    if t.attrib['outcome']=='Failed':
        assert 'HYGIENE_PREFIX '+name in t.findtext('./{*}Output/{*}ErrorInfo/{*}Message','')
        fail.add(name)
    else:
        assert t.attrib['outcome']=='Passed'
assert callbacks=={'Parallel_ThrowingAbortCallback_PreservesInvalidManifestError','Parallel_ThrowingAbortCallback_PreservesPositionedReadError'}
assert len(seen)==28 and prior==40 and fail==wants and int(rc)==int(bool(wants)),(seen,prior,fail,rc)
print(p, len(seen), prior, sorted(fail))
PY
    done
  )
done
