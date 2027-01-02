"""Run one sequential, isolated REPO-PACK-001 host/engine lane."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

from audit import audit, check_worker, micro, path_data, schedule, validate_inputs
from lane import assignment, record as capture, sha, utc

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PROTOCOL = REPO / 'docs/research/REPO-PACK-001-FIXED24-PROTOCOL.md'
LAB = HERE.parent / 'repository-compression-lab'
APP = 'ChunkShift.Repository.PackV1Bench'
SEEDS = dict(micro=144024, mixed=144001, queries=991144, replay_queries=20261227)
BUILDS = HERE / 'obj/isolated'


def command(*args):
    return subprocess.check_output(args, text=True, cwd=REPO).strip()


def state():
    return command('git', 'rev-parse', 'HEAD'), bool(command('git', 'status', '--porcelain'))


def definitions():
    files = [PROTOCOL, REPO / '.github/workflows/repository-pack-v1.yml',
             HERE.parent / 'repository-pack-lab/v1_differential_record.py',
             REPO / 'Directory.Build.props', REPO / 'Directory.Packages.props', REPO / 'global.json',
             LAB / 'A24dCorpusGenerator.cs', LAB / 'A24dPackFormat.cs', LAB / 'ReaderOperationProfile.cs']
    files += [f for f in HERE.iterdir() if f.suffix in {'.cs', '.py', '.csproj', '.json'}]
    return {f.relative_to(REPO).as_posix(): sha(f) for f in sorted(files)}


def dependencies():
    props = ET.parse(REPO / 'Directory.Packages.props')
    return {entry.attrib['Include']: entry.attrib['Version'] for entry in props.iter('PackageVersion')
            if entry.attrib['Include'] in ('ZstdSharp.Port', 'Blake3')}


def binaries(worker):
    target = Path(worker[-1])
    files = [f for f in target.parent.iterdir() if f.is_file() and f.suffix not in ('.pdb', '.dbg', '.xml')]
    return {file.name: sha(file) for file in sorted(files)}


def host():
    cpu = platform.processor()
    if Path('/proc/cpuinfo').exists():
        fields = {}
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            label, _, value = line.partition(':')
            if label.strip() in ('model name', 'CPU implementer', 'CPU architecture', 'CPU part', 'Hardware'):
                fields.setdefault(label.strip(), value.strip())
        if fields:
            cpu = fields
    limits = {}
    for name in ('cpu.max', 'memory.max', 'cpuset.cpus.effective'):
        path = Path('/sys/fs/cgroup') / name
        if path.exists():
            limits[name] = path.read_text().strip()
    if Path('/proc/meminfo').exists():
        limits['host_memory'] = Path('/proc/meminfo').read_text().splitlines()[0].partition(':')[2].strip()
    if os.name == 'nt':
        import ctypes
        kib = ctypes.c_uint64()
        if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kib)):
            limits['host_memory'] = f'{kib.value} KiB'
    return dict(cpu=cpu, machine=platform.machine(), platform=platform.platform(),
                cpus=os.cpu_count(), limits=limits)


def load():
    # Aggregate only. Never include background process command lines or environment variables.
    readings = {}
    if hasattr(os, 'getloadavg'):
        readings['loadavg'] = os.getloadavg()
    if os.name == 'nt':
        import ctypes
        times = {key: ctypes.c_uint64() for key in ('idle', 'kernel_including_idle', 'user')}
        if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(value) for value in times.values())):
            raise OSError('Could not read Windows CPU totals')
        readings['cpu_100ns'] = {key: value.value for key, value in times.items()}
    path = Path('/sys/fs/cgroup/cpu.stat')
    if path.exists():
        readings['usage'] = dict(line.split() for line in path.read_text().splitlines())
    return readings


def build(engine, rid, replay, temp, log):
    args = ['-c', 'Release', '-m:1', '--disable-build-servers', '-p:TreatWarningsAsErrors=true',
            '--artifacts-path', str(BUILDS)]
    if replay:
        subprocess.run(['dotnet', 'build', str(LAB), *args], cwd=REPO,
                       check=True, stdout=log, stderr=subprocess.STDOUT)
    if engine == 'jit':
        cmd = ['dotnet', 'build', str(HERE), *args]
        worker = ['dotnet', str(BUILDS / f'bin/{APP}/release/{APP}.dll')]
    else:
        folder = temp / 'native'
        cmd = ['dotnet', 'publish', str(HERE), *args, '-r', rid, '--self-contained', 'true',
               '-p:PublishAot=true', '-p:PublishTrimmed=true', '-p:ILLinkTreatWarningsAsErrors=true',
               '-p:IlcTreatWarningsAsErrors=true', '-o', str(folder)]
        if sys.platform == 'linux' and not shutil.which('clang'):
            cmd.append('-p:CppCompilerAndLinker=gcc')
        worker = [str(folder / (APP + ('.exe' if os.name == 'nt' else '')))]
    subprocess.run(cmd, check=True, cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
    return cmd, worker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('full', 'smoke'), required=True)
    parser.add_argument('--engine', choices=('jit', 'aot'), required=True)
    parser.add_argument('--sections', default='micro,matrix,stress,replay',
                        help='comma-separated subset of micro,matrix,stress,replay')
    parser.add_argument('--out', type=Path, required=True, help='new directory outside the checkout')
    parser.add_argument('--serial', type=int, required=True, help='fresh three-digit RunId suffix')
    parser.add_argument('--storage', default='unspecified', help='host storage description')
    parser.add_argument('--hosted', action='store_true', help='require the manual workflow job identity')
    args = parser.parse_args()
    sections = args.sections.split(',')
    if len(set(sections)) != len(sections) or not set(sections) <= {'micro', 'matrix', 'stress', 'replay'}:
        parser.error('Invalid or repeated section')
    if not 1 <= args.serial <= 999:
        parser.error('Invalid serial')
    out = args.out.resolve()
    if out.is_relative_to(REPO):
        parser.error('Output must be outside the checkout')
    head, dirty = state()
    if args.mode == 'full' and dirty:
        parser.error('A retained run requires a clean commit')
    architecture = {'amd64': 'x64', 'x86_64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}[
        platform.machine().lower()]
    rid = {'Linux': 'linux', 'Windows': 'win'}[platform.system()] + '-' + architecture
    started = utc()
    run_id = f"REPO-PACK-001/RUN-{started[:10].replace('-', '')}-{args.serial:03}-{head[:7]}-{rid}"
    metadata = dict(experiment='REPO-PACK-001', issues=[144, 138, 145], run_id=run_id, raw_file='raw.jsonl.gz',
                    mode=args.mode, engine=args.engine, sections=sections, started=started, host=host(),
                    rid=rid, head=head, dirty=dirty, command=sys.argv, python=platform.python_version(),
                    storage=args.storage, definitions=definitions(), sdk=command('dotnet', '--version'),
                    load_before=load(), isolation='one fresh process per lane per round, serial',
                    seeds=SEEDS,
                    crc='portable unless explicit h lane', providers=dependencies(),
                    project_target='net10.0', tiered_compilation=0)
    definition = json.dumps(metadata['definitions'], sort_keys=True, separators=(',', ':')).encode()
    metadata['definition_sha256'] = hashlib.sha256(definition).hexdigest()
    if args.hosted:
        env = os.environ
        metadata['hosted'] = assignment(metadata, env['GITHUB_RUN_ID'], env['FIRST_SERIAL'],
                                        int(env['LANE']), env['GITHUB_RUN_ATTEMPT'], env['GITHUB_SHA'])
    out.mkdir(parents=True)
    manifest = out / 'manifest.json'
    manifest.write_text(json.dumps(metadata, indent=2) + '\n')
    print(run_id, args.mode, flush=True)
    with capture(out, metadata) as progress:
        measure(args, out, metadata, progress)


def measure(args, out, metadata, progress):
    manifest = out / 'manifest.json'
    rid, sections = metadata['rid'], metadata['sections']
    lab_output = BUILDS / 'bin/ChunkShift.Repository.CompressionLab/release'
    replay = 'replay' in sections
    with tempfile.TemporaryDirectory(dir=out) as folder:
        temp = Path(folder)
        with (out / 'build.log').open('w') as log:
            cmd, worker = build(args.engine, rid, replay, temp, log)
        metadata.update(build=cmd, worker=worker, binary_sha256=binaries(worker))
        if replay:
            def corpus_binaries():
                return {name: sha(lab_output / (name + '.dll')) for name in
                        ('ChunkShift', 'ChunkShift.Repository', 'ChunkShift.Repository.CompressionLab',
                         'ZstdSharp', 'Blake3')}
            metadata['binary_corpus'] = corpus_binaries()
        # A failed worker still needs the build identity and exact input pins.
        manifest.write_text(json.dumps(metadata, indent=2) + '\n')
        with gzip.open(out / 'raw.jsonl.gz', 'wt', encoding='utf-8', compresslevel=6) as lines:
            def execute(spec, *params):
                progress['stage'] = 'worker'
                start, t = utc(), time.monotonic()
                raw = subprocess.check_output([*worker, args.mode, *map(str, params)], cwd=REPO,
                                              env={**os.environ, 'DOTNET_TieredCompilation': '0'})
                progress['stage'] = 'validate'
                record = json.loads(raw)
                row = dict(spec=spec, start=start, seconds=time.monotonic() - t, data=record)
                lines.write(json.dumps(row, separators=(',', ':')) + '\n')
                lines.flush()
                check_worker(metadata, record['Host'])
                print(*spec, f"{row['seconds']:.3f}s", flush=True)
                return record

            inputs = {}
            for spec in schedule(sections, args.mode):
                progress['cell'] = spec
                kind, index, *cell = spec
                if kind == 'prepare':
                    info = execute(spec, 'prepare', temp, args.sections, lab_output)
                    inputs = validate_inputs(info['Workloads'], sections, args.mode)
                elif kind == 'micro':
                    info = execute(spec, 'micro', 'reverse' if index % 2 else 'forward')
                    list(micro(info['Micro'], args.mode, info['Host']['Frequency'], index % 2 == 1))
                else:
                    with tempfile.TemporaryDirectory(dir=temp) as work:
                        info = execute(spec, 'path', temp, *cell, 'reverse' if index % 2 else 'forward', work)
                        name, suite, target, lane = cell
                        probes = 64 if args.mode == 'smoke' or kind == 'size' else 1024
                        path_data(info['Path'], inputs[name, suite], lane, target, args.mode, info['Host'], probes,
                                  index % 2 == 1)

                progress['completed'] += 1
                progress['cell'] = None

        progress['stage'] = 'source'
        metadata['changed'] = (state() != (metadata['head'], metadata['dirty'])
                               or definitions() != metadata['definitions']
                               or (replay and corpus_binaries() != metadata['binary_corpus'])
                               or binaries(worker) != metadata['binary_sha256'])
    if metadata['changed'] and args.mode == 'full':
        raise RuntimeError('Source state changed during measurement')
    metadata.update(finished=utc(), load_after=load(), raw_sha256=sha(out / 'raw.jsonl.gz'))
    manifest.write_text(json.dumps(metadata, indent=2) + '\n')
    progress['stage'] = 'audit'
    audit(out)
    progress['stage'] = 'audited'
    print(f'Audit PASS. Manifest {sha(manifest)}', flush=True)


if __name__ == '__main__':
    main()
