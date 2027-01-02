"""Audit completeness, invariants, provenance and paired samples from run.py."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import median

LOCK = json.loads((Path(__file__).parent / 'corpus-lock.json').read_text())
SUITES = ('blake3', 'sha256')
STRESS = ('tiny-final', 'incompressible', 'low-entropy', 'dense')
BINARIES = ('managed-binary-holdout', 'real-dotnet-bins')
REPLAY = tuple(name for name in LOCK if name not in STRESS + ('mixed',)) + ('real-dotnet-bins',)
MIB = 1024 ** 2
GIB = 1024 ** 3
HOSTED = {'GitHub hosted ubuntu-24.04': 'linux-x64', 'GitHub hosted ubuntu-24.04-arm': 'linux-arm64',
          'GitHub hosted windows-2025': 'win-x64'}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_digests(row, *fields):
    for field in fields:
        require(re.fullmatch('[a-f0-9]{64}', row.get(field, '')), f'Missing or malformed {field}')


def schedule(sections, mode):
    smoke = mode == 'smoke'
    if any(s != 'micro' for s in sections):
        yield ['prepare', 0]
    if 'replay' in sections:
        # Single file-size confirmations. Do not mix their timings into the repeated path data.
        for suite in SUITES:
            for name in BINARIES if smoke else REPLAY:
                for lane in ('p0size', 'rawsize', 'z3size') if smoke else ('p0size', 'rawsize', 'z1size', 'z3size'):
                    yield ['size', 0, name, suite, 64, lane]
    for i in range(1 if smoke else 6):
        if 'micro' in sections:
            yield ['micro', i]
        for suite in SUITES:
            cases = []
            if 'matrix' in sections:
                for target in (32,) if smoke else (16, 32, 64, 128):
                    lanes = ['p0', 'raw', 'z3']
                    if target == 32:
                        lanes += ['rawh', 'z3h']
                    cases.append(('mixed', target, lanes))
            if 'stress' in sections:
                cases.extend((name, 32, ['p0', 'raw', 'z3']) for name in STRESS)
            if 'replay' in sections:
                cases.extend((name, 32, ['rawh', 'z1h', 'z3h']) for name in BINARIES)
            for name, target, lanes in cases:
                for lane in lanes[::-1] if i % 2 else lanes:
                    yield ['path', i, name, suite, target, lane]


def validate_inputs(prepared, sections, mode):
    expected = set()
    if 'matrix' in sections:
        expected.add('mixed')
    if 'stress' in sections:
        expected.update(STRESS)
    if 'replay' in sections:
        expected.update(BINARIES if mode == 'smoke' else REPLAY)
    sources = {}
    for item in prepared['Inputs']:
        name, suite = item['Name'], item['Suite']
        check_digests(item, 'PayloadSha256', 'SequenceSha256', 'MapSha256')
        if name != 'real-dotnet-bins' and mode == 'full':
            lock = LOCK[name]
            require((item['PayloadSha256'], item['Count'], item['Bytes'], item['SequenceSha256']) ==
                    (lock['payload_sha256'], lock['chunks'], lock['length'], lock[suite]), f'Corpus drift in {name}')
        require((name, suite) not in sources and item['Count'] > 0, 'Invalid corpus')
        sources[name, suite] = item
    require(set(sources) == {(name, suite) for name in expected for suite in SUITES}, 'Missing input')
    for name in expected:
        first, second = [sources[name, suite] for suite in SUITES]
        for field in ('Bytes', 'Count', 'PayloadSha256'):
            require(first[field] == second[field], 'Suite geometry drift')
    return sources


def batch_ns(row, hz):
    total = row['Elapsed'] - row['Overhead']
    require(total > 0 and row['Allocated'] >= 0 and row['Repeats'] > 0 and row['Operations'] > 0,
            'Invalid batch')
    return total * 1e9 / hz / row['Repeats'] / row['Operations']


def micro(rows, mode, hz, reverse=False):
    layouts = ('Fixed32', 'Fixed24', 'Direct', 'SoaDirect', 'SoaTwoLevel', 'Materialized')
    counts = [177, 512] if mode == 'smoke' else [20, 177, 256, 512, 1024, 4096, 16384, 65536]
    crcs = ('accelerated', 'portable') if reverse else ('portable', 'accelerated')
    expected = []
    step = -1 if reverse else 1
    for n in counts[::step]:
        for name in layouts[::step]:
            if name in layouts[:2]:
                expected.append(('decode', name, n, 0))
            for op in ('scan', 'scan-keys', 'ordinal', 'lookup'):
                expected.append((op, name, n, 0))
            if name == 'Fixed24':
                expected.extend(('metadata-crc', crc, n, 64 + 60 * n) for crc in crcs)
    for size in (96, 16384, 65536, 262144):
        expected.extend(('tail-crc' if size == 96 else 'frame-crc', crc, 0, size) for crc in crcs)
    digests = {}
    for row, key in zip(rows, expected, strict=True):
        op, variant, n = row['Operation'], row['Variant'], row['Frames']
        domain = row['Bytes'] if op.endswith('-crc') else 0
        require((op, variant, n, domain) == key, 'Micro order')
        if variant in layouts:
            width = dict(Fixed24=60, Fixed32=68, Direct=64, SoaDirect=64, SoaTwoLevel=60, Materialized=68)
            extra = 4 if op == 'scan-keys' and variant not in ('Direct', 'SoaDirect') else 0
            require(row['Bytes'] == (width[variant] + extra) * n, 'Micro layout cost')
        digest, residue = divmod(row['Result'], row['Repeats'])
        require(residue == 0 and digests.setdefault((op, n, domain), digest) == digest, 'Control mismatch')
        yield (op, n, domain, variant), dict(ns=batch_ns(row, hz), alloc=row['Allocated'],
                                             batch_ms=row['Elapsed'] * 1000 / hz)


def measure(row, hz, prefix):
    require(row['Elapsed'] > 0 and min(row['Allocated'], row['Cpu100ns']) >= 0, prefix + ' counters')
    return {prefix + '_s': row['Elapsed'] / hz, prefix + '_cpu_s': row['Cpu100ns'] / 1e7,
            prefix + '_alloc': row['Allocated']}


def check_ranges(counts, stride, probes, touched, total):
    # PathReads charges a header, suffix and complete index once per touched pack.
    # The worker retains the count but not the identities of the touched subset.
    require(type(touched) is int and 1 <= touched <= min(probes, len(counts)) and type(total) is int,
            'Invalid range counts')
    rows, remainder = divmod(total - 168 * touched, stride)
    ordered = sorted(counts)
    require(remainder == 0 and sum(ordered[:touched]) <= rows <= sum(ordered[-touched:]) and
            (touched != 1 or rows in counts) and (touched != len(counts) - 1 or sum(counts) - rows in counts),
            'Impossible open range bytes')


def path_data(result, item, lane, target, mode, host, probes, reverse=False):
    hz = host['Frequency']
    lane = lane.removesuffix('size')
    write = result['Write']
    raw = item['Bytes']
    n = item['Count']
    counts = write['Counts']
    p = len(counts)
    stride = 68 if lane == 'p0' else 60
    index = stride * n
    stored, physical = write['StoredBytes'], write['PhysicalBytes']
    require(counts and all(type(c) is int and 1 <= c <= 65536 for c in counts) and sum(counts) == n and
            physical == 168 * p + stored + index and physical <= p * target * MIB and
            result['SourceSha256'] == item['PayloadSha256'], 'Pack size or digest')
    if item['Name'] == 'dense' and mode == 'full':
        require(counts == [65536, 1], 'Frame ceiling')
    if lane in ('p0', 'raw', 'rawh'):
        require(stored == raw and write['ZstdFrames'] == write['EncodeAttempts'] == 0, 'Raw lane')
    if lane.startswith('z') and item['Name'] == 'mixed':
        require(0 < write['ZstdFrames'] < n, 'Mixed workload must exercise both frame encodings')
    # ZSTD_compressBound(256 KiB) = 263168 B. Geometric growth can
    # retain <2x the current bound and briefly hold both arrays (<3x).
    require(0 <= write['ScratchBytes'] <= min(2 * 263168, write['ScratchPeak']) and
            write['ScratchPeak'] <= 3 * 263168 and len(write['FinalizeTicks']) == p and
            min(write['FinalizeTicks']) > 0 and sum(write['FinalizeTicks']) <= write['Total']['Elapsed'],
            'Writer memory or finalize count')
    frames = write['ZstdFrames']
    require(0 <= frames <= write['EncodeAttempts'] <= n and 0 < stored <= raw and
            (raw - stored >= frames if frames else stored == raw), 'Codec counts')
    stats = dict(packs=p, max_count=max(counts), physical=physical, index=index,
                 zstd=write['ZstdFrames'], stored=stored, write_amp=physical / raw,
                 write_peak=write['PeakWorkingSet'],
                 encoder_scratch=write['ScratchBytes'], scratch_peak=write['ScratchPeak'],
                 encode_attempts=write['EncodeAttempts'],
                 before_rebuild_peak=result['BeforeRebuildPeak'], rebuild_peak=result['RebuildPeak'],
                 process_peak=result['ProcessPeak'], finalize_s=sum(write['FinalizeTicks']) / hz,
                 finalize_alloc=write['FinalizeAllocated'])
    require(min(stats[key] for key in ('write_peak', 'before_rebuild_peak', 'rebuild_peak', 'process_peak')) > 0,
            'Missing process peak')
    if lane != 'p0':
        require(0 < write['WriterMetadataPeak'] <= 16 * MIB, 'Metadata peak')
        stats['metadata_peak'] = write['WriterMetadataPeak']
    if target == 32 and item['Name'] == 'mixed':
        stats.update(measure(result['Ingest'], hz, 'ingest'))
        stats['ingest_gibs'] = raw / GIB / stats['ingest_s']
    stats.update(measure(write['Total'], hz, 'write'))
    stats.update(measure(result['Verify'], hz, 'verify'))
    stats.update(measure(result['Rebuild'], hz, 'rebuild'))
    stats.update(write_gibs=raw / GIB / stats['write_s'], verify_gibs=physical / GIB / stats['verify_s'],
                 rebuild_gibs=physical / GIB / stats['rebuild_s'])
    pair = target == 32 and item['Name'] in BINARIES + ('mixed',) and lane != 'p0'
    reads = ['mmap', 'file'] if reverse else ['file', 'mmap']
    require([r['Method'] for r in result['Reads']] == (reads if pair else ['file']), 'I/O control order')
    projections = set()
    for read in result['Reads']:
        times = sorted(read['RandomTicks'])
        require(read['RestoreSha256'] == item['PayloadSha256'] and len(times) == probes and min(times) > 0,
                'Restore or probe count')
        check_ranges(counts, stride, probes, read['PacksTouched'], read['OpenRangeBytes'])
        requested, fetched = read['Requested'], read['Fetched']
        decodes, output = read['Decodes'], read['ZstdOutput']
        require(read['RestoreDecoded'] == raw and read['RestoreDecodes'] == frames and
                0 <= output <= read['Decoded'] == requested and 0 < fetched <= requested and
                0 <= decodes <= probes, 'Read amplification')
        # Each compressed probe fetches at least one byte and saves at least one.
        # Raw fallback is possible even in an enabled compression lane.
        if decodes:
            require(frames > 0 and decodes <= requested - fetched <= output - decodes and
                    (decodes < probes or output == requested), 'Probe codec accounting')
        else:
            require(output == 0 and fetched == requested, 'Raw probe accounting')
        require(frames < n or decodes == probes, 'Missing probe decodes')
        projections.add((requested, fetched, decodes, output, read['PacksTouched'], read['OpenRangeBytes']))
        require(len(projections) == 1, 'File and mapped read accounting differ')
        cache, warm = read['Cache'], read['WarmCache']
        require(0 <= cache['Resident'] <= cache['Pages'] and 0 <= warm['Resident'] <= warm['Pages'] and
                (warm['Outcome'] != 'fully-resident' or warm['Resident'] == warm['Pages'] > 0) and
                (cache['Outcome'] != 'page-cold' or (cache['Resident'] == 0 and cache['Pages'] > 0 and
                 warm['Pages'] == cache['Pages'] and warm['Resident'] > 0)), 'Invalid residency evidence')
        p50, p95 = (times[math.ceil(probes * q) - 1] - host['TimestampCost'] for q in (.50, .95))
        require(p50 > 0, 'Unresolved latency')
        prefix = read['Method'] + '_'
        io = dict(ordinal_ns=batch_ns(read['Ordinal'], hz), lookup_ns=batch_ns(read['Lookup'], hz),
                  requested=read['Requested'], fetched=read['Fetched'], fetch_amp=read['Fetched'] / read['Requested'],
                  decodes=read['Decodes'], zstd_decoded=read['ZstdOutput'],
                  decode_amp=read['Decoded'] / read['Requested'], restore_fetch_amp=stored / raw,
                  restore_decode_amp=read['RestoreDecoded'] / raw,
                  page_cold=int(cache['Outcome'] == 'page-cold'), page_warm=int(warm['Outcome'] == 'fully-resident'))
        if probes >= 1024:
            io.update(p50_us=p50 * 1e6 / hz, p95_us=p95 * 1e6 / hz)
        if pair and item['Name'] in BINARIES and read['Method'] == 'file':
            profile = read['Profile']
            io.update(profile_ordinal=profile['GlobalOrdinal'], profile_raw=profile['RawLength'],
                      profile_stored=profile['StoredLength'])
            checksums = set()
            for step in ('Crc', 'Key', 'Fresh', 'Reused'):
                batch = profile[step]
                io['profile_' + step.lower() + '_ns'] = batch_ns(batch, hz)
                io['profile_' + step.lower() + '_alloc'] = batch['Allocated'] / batch['Repeats']
                value, rem = divmod(batch['Result'], batch['Repeats'])
                require(rem == 0, 'Invalid profile checksum')
                if step != 'Crc':
                    checksums.add(value)
            require(len(checksums) == 1, 'Matched profile outputs')
        memory = read['Memory']
        require(min(memory['OpenPeak'], memory['RestorePeak']) > 0, 'Missing read process peak')
        io.update(open_peak=memory['OpenPeak'], restore_peak=memory['RestorePeak'])
        io.update(measure(read['FirstOpen'], hz, 'first_open'))
        io.update(measure(read['FirstFramePerPack'], hz, 'first_frame'))
        io.update(measure(read['RandomTotal'], hz, 'probe'))
        io.update(measure(read['Restore'], hz, 'restore'))
        io.update(restore_gibs=raw / GIB / io['restore_s'])
        if lane != 'p0':
            require(read['TailReadBytes'] == 104 * p and read['TailReadCalls'] >= p and
                    read['OpenReadBytes'] == 168 * p + index and read['OpenReadCalls'] >= 3 * p and
                    read['FrameReadCalls'] >= p and read['FrameReadBytes'] > 0 and
                    read['IndexHighWater'] == 168 + max(counts) * 64, 'Bounded metadata')
            require(memory['IndexTotal'] == 168 * p + 64 * n and
                    0 < memory['LargestFrameBuffers'] <= memory['LargestVerificationScratch'] <= 2 * 262144,
                    'Reader backing array accounting')
            io.update(index_total=memory['IndexTotal'], frame_arrays=memory['LargestFrameBuffers'],
                      verify_arrays=memory['LargestVerificationScratch'],
                      tail_calls=read['TailReadCalls'], tail_bytes=read['TailReadBytes'],
                      open_calls=read['OpenReadCalls'], open_bytes=read['OpenReadBytes'],
                      index_peak=read['IndexHighWater'], remote_requests=3 * read['PacksTouched'] + probes,
                      remote_bytes=read['OpenRangeBytes'] + read['Fetched'])
            for stage in ('Tail', 'Parse'):
                batch = read[stage]
                opens, total = batch['Opens'], batch['Total']
                require(opens > 0 and opens % p == 0 and total['Elapsed'] > batch['Overhead'] >= 0,
                        'Invalid open batch')
                io[stage.lower() + '_us'] = (total['Elapsed'] - batch['Overhead']) * 1e6 / hz / opens
                io[stage.lower() + '_alloc'] = total['Allocated'] / opens
                io[stage.lower() + '_cpu_us'] = total['Cpu100ns'] / 10 / opens
                io[stage.lower() + '_capped'] = int(batch['Capped'])
        stats.update({prefix + key: value for key, value in io.items()})
    require([t['Copy'] for t in result['Transfers']] == ([not reverse, reverse] if pair else []),
            'Transfer order')
    for move in result['Transfers']:
        require(move['Frames'] == n and (not move['Copy'] or move['PhysicalBytes'] == physical), 'Transfer')
        require(move['SourceDecodes'] == write['ZstdFrames'], 'Source verification')
        if move['Copy']:
            require(move['Encodes'] == move['Decodes'] == 0 and move['CopiedFrames'] == n and
                    move['CopiedBytes'] == stored and move['VerifyDecodes'] == write['ZstdFrames'], 'Copy')
        else:
            require(move['CopiedFrames'] == move['CopiedBytes'] == 0 and move['Decodes'] == write['ZstdFrames']
                    and move['Encodes'] == write['EncodeAttempts'], 'Recode')
        key = 'copy' if move['Copy'] else 'recode'
        for stage in ('Source', 'Write', 'Verify'):
            stats.update(measure(move[stage], hz, key + '_' + stage.lower()))
        stats[key + '_s'] = sum(move[s]['Elapsed'] for s in ('Source', 'Write', 'Verify')) / hz
        stats[key + '_gibs'] = stored / GIB / stats[key + '_write_s']
    return stats


def replay(cases, files, inputs, mode):
    names = {name for name, _ in inputs if name in REPLAY}
    lanes = ('Z1-L3', 'G-C4-L3') if mode == 'smoke' else (
        'Z1-L1', 'Z1-L3', 'Z1-L6', 'Z1-L9', 'G-C4-L3', 'G-C16-L3', 'G-256K-L1', 'G-256K-L3', 'G-1M-L3')
    expected = {(name, suite, lane) for name in names for suite in SUITES for lane in lanes}
    for row in cases:
        name, suite, lane = row['Name'], row['Suite'], row['Variant']
        check_digests(row, 'ImageSha256')
        expected.remove((name, suite, lane))
        n, g, raw, stored = row['Count'], row['Groups'], row['Raw'], row['Stored']
        source = inputs[name, suite]
        require(n == source['Count'] and raw == source['Bytes'] and 0 < stored <= raw and 0 < g <= n and
                row['Physical'] == 200 + stored + 32 * g + 68 * n and
                (not lane.startswith('Z1-') or g == n), 'Replay')
        info = dict(name=name, suite=suite, lane=lane, groups=g, frames=n, raw=raw, stored=stored)
        for width in (68, 60):
            cost = 168 + width * n
            physical = stored + cost + (32 * g if g != n else 0)
            info[f'bytes{width}'] = physical
            baseline = files[name, suite, 'p0size' if width == 68 else 'rawsize']
            require(baseline['packs'] == 1 and baseline['physical'] == raw + cost, 'Raw replay file')
            info[f'savings{width}'] = 1 - physical / baseline['physical']
        info['savings60_vs_p0'] = 1 - info['bytes60'] / files[name, suite, 'p0size']['physical']
        if lane in ('Z1-L1', 'Z1-L3'):
            file = files[name, suite, 'z' + lane[-1] + 'size']
            require(file['packs'] == 1, 'Expected one fixed-boundary pack')
            info['actual_v1'] = file['physical']
            info['actual_savings'] = 1 - file['physical'] / (raw + 168 + 60 * n)
        yield info
    require(not expected, 'Missing A2.4d replay cases')


def bounds(values):
    return [median(values), min(values), max(values)]


def summarize(series, rounds):
    result = []
    for key, samples in sorted(series.items()):
        require(len(samples) == rounds, 'Round count')
        result.append(dict(key=key, metrics={k: bounds([r[k] for r in samples]) for k in samples[0]}))
    return result


def compare(series):
    for key, samples in sorted(series.items()):
        candidate = key[-1]
        baseline = {'Fixed24': 'Fixed32', 'SoaDirect': 'Fixed24', 'Direct': 'Fixed24',
                    'SoaTwoLevel': 'Fixed24', 'Materialized': 'Fixed24', 'accelerated': 'portable',
                    'raw': 'p0', 'z3': 'raw', 'rawh': 'raw', 'z1h': 'rawh', 'z3h': 'rawh'}.get(candidate)
        base = series.get((*key[:-1], baseline))
        metrics = {}
        fields = ('ns', 'write_s', 'ingest_s', 'verify_s', 'rebuild_s', 'file_p50_us', 'file_p95_us',
                  'file_restore_s', 'file_lookup_ns', 'file_tail_us', 'file_parse_us',
                  'file_profile_fresh_ns', 'file_profile_reused_ns')
        if base:
            for field in fields:
                if field in samples[0] and field in base[0]:
                    metrics[field] = bounds([s[field] / b[field] for b, s in zip(base, samples, strict=True)])
        if candidate == 'z3h' and (portable := series.get((*key[:-1], 'z3'))):
            for field in fields:
                if field in samples[0]:
                    metrics[field + '/z3'] = bounds([s[field] / b[field] for b, s in zip(portable, samples, strict=True)])
        if 'copy_s' in samples[0]:
            for x, y in (('copy_s', 'recode_s'), ('copy_write_s', 'recode_write_s'),
                         ('mmap_p95_us', 'file_p95_us'), ('mmap_parse_us', 'file_parse_us'),
                         ('mmap_tail_us', 'file_tail_us'),
                         ('mmap_restore_s', 'file_restore_s'), ('file_profile_reused_ns', 'file_profile_fresh_ns')):
                if x in samples[0]:
                    metrics[x + '/' + y] = bounds([s[x] / s[y] for s in samples])
        if metrics:
            yield dict(key=key, baseline=baseline if base else None, ratios=metrics)


def check_manifest(meta):
    mode, sections = meta['mode'], meta['sections']
    require(sections and set(sections) <= {'micro', 'matrix', 'stress', 'replay'} and
            len(set(sections)) == len(sections), 'Unexpected schedule')
    require(meta['experiment'] == 'REPO-PACK-001' and meta['engine'] in ('jit', 'aot') and
            meta['raw_file'] == 'raw.jsonl.gz' and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', meta['head']),
            'Run identity')
    check_launch(meta)
    definition = json.dumps(meta['definitions'], sort_keys=True, separators=(',', ':')).encode()
    require(meta['definitions'] and hashlib.sha256(definition).hexdigest() == meta['definition_sha256'],
            'Experiment fingerprint')
    require(mode in ('smoke', 'full') and (mode == 'smoke' or (not meta['dirty'] and not meta['changed'])),
            'Invalid source state')
    return mode, sections


def check_launch(meta):
    # Mirror run.py defaults and argparse semantics, including zero-padded
    # serials, --option=value, and local smoke or section-only invocations.
    command = meta['command']
    require(isinstance(command, list) and command and all(isinstance(s, str) for s in command), 'Invalid argv')
    parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    parser.add_argument('--mode')
    parser.add_argument('--engine')
    parser.add_argument('--sections', default='micro,matrix,stress,replay')
    parser.add_argument('--serial', type=int)
    parser.add_argument('--storage', default='unspecified')
    parser.add_argument('--out')
    parser.add_argument('--hosted', action='store_true')
    try:
        args = parser.parse_args(command[1:])
    except argparse.ArgumentError as error:
        raise ValueError('Invalid argv') from error
    require(args.out and args.serial and 1 <= args.serial <= 999 and args.mode == meta['mode'] and
            args.engine == meta['engine'] and args.sections.split(',') == meta['sections'] and
            args.storage == meta['storage'], 'Launch drift')
    start = datetime.fromisoformat(meta['started'])
    expected = f"REPO-PACK-001/RUN-{start:%Y%m%d}-{args.serial:03}-{meta['head'][:7]}-{meta['rid']}"
    require(start.tzinfo == timezone.utc and meta['run_id'] == expected, 'RunId drift')
    host = meta['host']
    arch = {'amd64': 'x64', 'x86_64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(host['machine'].lower())
    system = {'Linux': 'linux', 'Windows': 'win'}.get(host['platform'].partition('-')[0])
    require(system and arch and meta['rid'] == f'{system}-{arch}', 'Host RID drift')
    if args.hosted or args.storage in HOSTED:
        require(HOSTED.get(args.storage) == meta['rid'], 'Hosted image drift')


def check_worker(meta, worker):
    system, arch = meta['rid'].split('-')
    windows = worker['Os'].startswith(('Microsoft Windows', 'Windows'))
    require(worker['Os'] and windows == (system == 'win') and worker['Engine'] == meta['engine'] and
            worker['Architecture'].lower() == arch, 'Worker platform drift')
    hardware, fallback = ('sse42-x64', 'sse42') if arch == 'x64' else ('arm64-crc', 'arm-crc')
    require(worker['Crc'] in (hardware, fallback, 'portable'), 'Invalid CRC backend')
    if meta['mode'] == 'full' and meta['storage'] in HOSTED:
        require(worker['Crc'] == hardware, 'Hosted hardware CRC unavailable')


def audit(folder, output=None):
    meta = json.loads((folder / 'manifest.json').read_text())
    mode, sections = check_manifest(meta)
    path = folder / 'raw.jsonl.gz'
    with path.open('rb') as raw:
        require(hashlib.file_digest(raw, 'sha256').hexdigest() == meta['raw_sha256'], 'Raw digest')
    cases = []
    inputs, files, schedules, shapes = {}, {}, {}, {}
    batches, paths, profiles = defaultdict(list), defaultdict(list), {}
    host = None
    previous, finished = (datetime.fromisoformat(meta[k]) for k in ('started', 'finished'))
    require(finished.tzinfo == timezone.utc and previous < finished, 'Measurement time')
    seen = set()
    with gzip.open(path, 'rt', encoding='utf-8') as records:
        for line, spec in zip(records, schedule(sections, mode), strict=True):
            row = json.loads(line)
            require(row['spec'] == spec, 'Schedule mismatch')
            started = datetime.fromisoformat(row['start'])
            elapsed = row['seconds']
            require(started.tzinfo == timezone.utc and previous < started <= finished and
                    type(elapsed) in (float, int) and math.isfinite(elapsed) and elapsed > 0, 'Worker time')
            previous = started
            data = row['data']
            fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).digest()
            require(fingerprint not in seen, 'Repeated worker response')
            seen.add(fingerprint)
            observed = data['Host'].copy()
            observed.pop('TimestampCost')
            if host is None:
                host = observed
                check_worker(meta, host)
            require(host == observed, 'Platform drift')
            kind, index, *cell = spec
            reverse = index % 2 == 1
            if kind == 'prepare':
                inputs = validate_inputs(data['Workloads'], sections, mode)
                cases = data['Workloads']['Replays']
            elif kind == 'micro':
                for key, values in micro(data['Micro'], mode, host['Frequency'], reverse):
                    batches[key].append(values)
            else:
                name, suite, target, lane = cell
                result = data['Path']
                check_digests(result['Write'], 'DescriptorSha256')
                values = path_data(result, inputs[name, suite], lane, target, mode, data['Host'],
                                   64 if mode == 'smoke' or kind == 'size' else 1024, reverse)
                for read in result['Reads']:
                    check_digests(read, 'ProbeSha256')
                    check = read['ProbeSha256'], read['Requested']
                    require(schedules.setdefault((name, kind), check) == check, 'Mismatched probe stream')
                if 'file_profile_ordinal' in values:
                    matched = values['file_profile_ordinal'], values['file_profile_raw']
                    require(profiles.setdefault(name, matched) == matched, 'Unmatched profile frame')
                key = name, target, lane.removesuffix('h')
                shape = result['Write']['Counts'], values['physical'], values['zstd']
                require(shapes.setdefault(key, shape) == shape, 'Physical geometry drift')
                if kind == 'size':
                    files[name, suite, lane] = values
                else:
                    paths[tuple(cell)].append(values)
    rounds = 6 if mode == 'full' else 1
    summary = dict(run_id=meta['run_id'], host=host, raw_sha256=meta['raw_sha256'],
                   order=['median', 'min', 'max'], rounds=rounds, micro=summarize(batches, rounds),
                   paths=summarize(paths, rounds), ratios=[*compare(batches), *compare(paths)],
                   replay=list(replay(cases, files, inputs, mode)))
    (output or folder / 'summary.json').write_text(json.dumps(summary, separators=(',', ':')) + '\n')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--output', type=Path, help='summary JSON destination, defaults to folder/summary.json')
    args = parser.parse_args()
    result = audit(args.folder, args.output)
    print(result['run_id'], 'PASS', len(result['micro']), 'controls,', len(result['paths']), 'paths,',
          len(result['replay']), 'replays')
