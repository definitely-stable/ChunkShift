"""Verify seven explicitly selected hosted receipts. Never start a measurement."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sys
import tempfile

from audit import audit, require, schedule
from lane import FILES, MATRIX, SECTIONS, assignment, differential, digests, sha
from run import APP, REPO, SEEDS, definitions, dependencies, state


def read(path):
    return json.loads(path.read_bytes())


def worker_identity(meta):
    """Match run.py build flags and executable layout without running a recorded command."""
    windows = meta['rid'].startswith('win-')
    path = PureWindowsPath if windows else PurePosixPath
    cmd = meta['build']
    require(isinstance(cmd, list) and len(cmd) >= 10, 'Missing build identity')
    project = path(cmd[2])
    artifacts = project / 'obj' / 'isolated'
    require(project.is_absolute() and project.parts[-2:] == ('tools', 'repository-pack-v1-bench') and
            cmd[0] == 'dotnet' and cmd[3:10] == ['-c', 'Release', '-m:1', '--disable-build-servers',
                '-p:TreatWarningsAsErrors=true', '--artifacts-path', str(artifacts)], 'Wrong Release build')
    if meta['engine'] == 'jit':
        name = APP + '.dll'
        worker = ['dotnet', str(artifacts / 'bin' / APP / 'release' / name)]
        hashes = meta['binary_sha256']
        require(cmd[1] == 'build' and len(cmd) == 10 and
                {APP + '.deps.json', APP + '.runtimeconfig.json'} <= hashes.keys(), 'Wrong JIT build')
        require(all(hashes.get(k + '.dll') == meta['binary_corpus'][k]
                    for k in ('ChunkShift', 'ChunkShift.Repository', 'Blake3', 'ZstdSharp')),
                'Worker and corpus assemblies differ')
    else:
        name = APP + ('.exe' if windows else '')
        flags = ['-r', meta['rid'], '--self-contained', 'true', '-p:PublishAot=true', '-p:PublishTrimmed=true',
                 '-p:ILLinkTreatWarningsAsErrors=true', '-p:IlcTreatWarningsAsErrors=true', '-o']
        require(cmd[1] == 'publish' and len(cmd) >= 20 and cmd[10:19] == flags and
                (not cmd[20:] or (not windows and cmd[20:] == ['-p:CppCompilerAndLinker=gcc'])),
                'Wrong NativeAOT build')
        native = path(cmd[19])
        require(native.is_absolute() and native.name == 'native', 'Unexpected publish output')
        worker = [str(native / name)]
    require(meta['worker'] == worker and name in meta['binary_sha256'] and
            meta['seeds'] == SEEDS, 'Missing worker digest or wrong worker or seeds')


def witnesses(path):
    """Only deterministic logical inputs and query results are comparable across encoders."""
    fixed, fresh = {}, {}
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            spec, data = row['spec'], row['data']
            if spec[0] == 'prepare':
                for sample in data['Workloads']['Inputs']:
                    name = sample['Name']
                    group = fresh if name == 'real-dotnet-bins' else fixed
                    group['input', name, sample['Suite']] = tuple(sample[k] for k in
                        ('PayloadSha256', 'SequenceSha256', 'MapSha256', 'Count', 'Bytes'))
            elif spec[0] in ('size', 'path'):
                name = spec[2]
                group = fresh if name == 'real-dotnet-bins' else fixed
                # audit() already checked every observation with the same schedule key.
                probe = data['Path']['Reads'][0]
                group[spec[0], name] = (probe['ProbeSha256'], probe['Requested'])
    return fixed, fresh


def reference():
    original = REPO / 'docs/research/results/data/REPO-PACK-001-20261230-002/jit'
    manifest = original / 'manifest.json'
    raw = original / 'raw.jsonl.gz'
    require(sha(manifest) == '87b8ec6fecea89a7c58d12923592fd56d365b1936341521b236b26ee65c641f3' and
            sha(raw) == read(manifest)['raw_sha256'], 'Historical schedule drift')
    return witnesses(raw)[0]


def verify_measure(out, digest, expected, slot, attempt, fixed):
    path = out / 'receipt.json'
    require(sha(path) == digest, 'Measurement receipt digest')
    receipt = read(path)
    require(receipt['status'] == 'passed' and receipt['stage'] == 'audited' and
            receipt['cell'] is None and 'error' not in receipt and 'returncode' not in receipt and
            receipt['completed'] == sum(1 for _ in schedule(SECTIONS, 'full')), 'Incomplete measurement')
    require(receipt['files'].keys() == set(FILES) and receipt['files'] == digests(out), 'Measurement files')
    meta = read(out / 'manifest.json')
    job = assignment(meta, expected['dispatch'], expected['first_serial'], slot, attempt, expected['head'])
    require(meta['hosted'] == receipt['hosted'] == job and meta['run_id'] == receipt['run_id'] and
            meta['started'] == receipt['started'] and '--hosted' in meta['command'], 'Measurement assignment')
    clocks = [datetime.fromisoformat(t) for t in (meta['started'], meta['finished'], receipt['finished'])]
    require(all(t.tzinfo == timezone.utc for t in clocks) and clocks == sorted(clocks), 'Measurement clocks')
    require(meta['definitions'] == definitions() and meta['providers'] == dependencies() and
            meta['tiered_compilation'] == 0 and meta['project_target'] == 'net10.0' and
            re.fullmatch(r'11\.0\.[0-9]+', meta['sdk']) and re.fullmatch(r'3\.14\.[0-9]+', meta['python']),
            'Measurement source or toolchain')
    files = meta['binary_corpus']
    require(set(files) == {'ChunkShift', 'ChunkShift.Repository', 'ChunkShift.Repository.CompressionLab',
                           'Blake3', 'ZstdSharp'} and meta['binary_sha256'] and
            all(re.fullmatch('[a-f0-9]{64}', h) for h in [*files.values(), *meta['binary_sha256'].values()]),
            'Missing assembly digests')
    worker_identity(meta)
    with tempfile.TemporaryDirectory() as temp:
        dest = Path(temp) / 'summary.json'
        summary = audit(out, dest)
        # Recompute under this checkout. Only the line endings can differ across hosts.
        require(dest.read_text() == (out / 'summary.json').read_text(), 'Summary mismatch')
    host = summary['host']
    require(re.fullmatch(r'\.NET 10\.0\.[0-9]+', host['Runtime']), 'Measurement runtime')
    observed, fresh = witnesses(out / meta['raw_file'])
    require(observed == fixed, 'Fixed input, map or request schedule drift')
    return meta['run_id'], tuple(sorted(files.items())), fresh


def verify(root, selection):
    head, dirty = state()
    require(head == selection['head'] and not dirty, 'Use the clean measured checkout')
    dispatch, first = selection['dispatch'], selection['first_serial']
    chosen = selection['selected']
    require(isinstance(chosen, list) and len(chosen) == len(MATRIX) + 1, 'Expected exactly seven receipts')
    fixed = reference()
    groups = {}
    ids = []
    for slot, pick in enumerate(chosen):
        attempt, digest = pick['attempt'], pick['sha256']
        # Check before interpolating an attempt into the trusted artifact names.
        differential.serial(first, str(slot), attempt)
        require(re.fullmatch('[a-f0-9]{64}', digest), 'Invalid receipt digest')
        if slot == len(MATRIX):
            out = root / f'pack-v1-differential-attempt-{attempt}'
            with redirect_stdout(sys.stderr):
                differential.verify(out, digest)
            start = read(out / 'start.json')
            require((start['dispatch'], start['first_serial'], start['attempt'], start['head']) ==
                    (dispatch, first, attempt, head), 'Wrong differential attempt')
            ids.append(start['run_id'])
        else:
            image, _, engine = MATRIX[slot]
            out = root / f'pack-v1-{image}-{engine}-attempt-{attempt}'
            run_id, binaries, fresh = verify_measure(out, digest, selection, slot, attempt, fixed)
            require(groups.setdefault(binaries, fresh) == fresh, 'Same assemblies yielded different inputs')
            ids.append(run_id)
    require(len(set(ids)) == len(ids), 'Duplicate RunId')
    return dict(dispatch=dispatch, head=head, run_ids=ids, distinct_binary_sets=len(groups))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifacts', type=Path)
    parser.add_argument('selection', type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.artifacts, read(args.selection)), indent=2))
