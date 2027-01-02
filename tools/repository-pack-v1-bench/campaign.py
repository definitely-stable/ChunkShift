"""Verify seven explicitly selected hosted receipts. Never start a measurement."""
import argparse
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import re
import tempfile

from audit import audit, require, schedule
from lane import FILES, MATRIX, SECTIONS, assignment, differential, digests, sha
from run import definitions, dependencies, state


def read(path):
    return json.loads(path.read_bytes())


def verify_measure(out, digest, expected, slot, attempt):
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
    with tempfile.TemporaryDirectory() as temp:
        dest = Path(temp) / 'summary.json'
        summary = audit(out, dest)
        # Recompute under this checkout. Only the line endings can differ across hosts.
        require(dest.read_text() == (out / 'summary.json').read_text(), 'Summary mismatch')
    host = summary['host']
    require(re.fullmatch(r'\.NET 10\.0\.[0-9]+', host['Runtime']), 'Measurement runtime')
    # The locked workloads have already been checked by audit. Never pool
    # newly built binaries across different assembly digests.
    with gzip.open(out / meta['raw_file'], 'rt', encoding='utf-8') as stream:
        samples = json.loads(next(stream))['data']['Workloads']['Inputs']
    fresh = {row['Suite']: row for row in samples if row['Name'] == 'real-dotnet-bins'}
    return meta['run_id'], tuple(sorted(files.items())), fresh


def verify(root, selection):
    head, dirty = state()
    require(head == selection['head'] and not dirty, 'Use the clean measured checkout')
    dispatch, first = selection['dispatch'], selection['first_serial']
    chosen = selection['selected']
    require(isinstance(chosen, list) and len(chosen) == len(MATRIX) + 1, 'Expected exactly seven receipts')
    groups = {}
    ids = []
    for slot, pick in enumerate(chosen):
        attempt, digest = pick['attempt'], pick['sha256']
        # Check before interpolating an attempt into the trusted artifact names.
        differential.serial(first, str(slot), attempt)
        require(re.fullmatch('[a-f0-9]{64}', digest), 'Invalid receipt digest')
        if slot == len(MATRIX):
            out = root / f'pack-v1-differential-attempt-{attempt}'
            differential.verify(out, digest)
            start = read(out / 'start.json')
            require((start['dispatch'], start['first_serial'], start['attempt'], start['head']) ==
                    (dispatch, first, attempt, head), 'Wrong differential attempt')
            ids.append(start['run_id'])
        else:
            image, _, engine = MATRIX[slot]
            out = root / f'pack-v1-{image}-{engine}-attempt-{attempt}'
            run_id, binaries, fresh = verify_measure(out, digest, selection, slot, attempt)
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
