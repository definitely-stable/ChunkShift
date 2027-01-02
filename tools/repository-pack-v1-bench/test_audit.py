"""Small metric and gate controls. Full path smoke is a separate executable check."""
import hashlib
import unittest
from collections import Counter

import audit


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.manifest = dict(
            mode='full', sections=['micro'], experiment='REPO-PACK-001', engine='jit',
            started='2026-12-30T00:00:00Z', head='f' * 40, raw_file='raw.jsonl.gz',
            rid='linux-x64', run_id='REPO-PACK-001/RUN-20261230-001-fffffff-linux-x64',
            host=dict(machine='x86_64', platform='Linux-6.18-x86_64'), storage='unspecified',
            command=['run.py', '--mode=full', '--serial', '001', '--engine=jit',
                     '--sections=micro', '--out', '/tmp/pack'],
            definitions={'test': 'abc'}, dirty=False, changed=False,
            definition_sha256=hashlib.sha256(b'{"test":"abc"}').hexdigest())

    def test_manifest_binds_run_and_clean_source(self):
        manifest = self.manifest
        self.assertEqual(audit.check_manifest(manifest), ('full', ['micro']))
        for change in (dict(head='0' * 40), dict(started='2027-01-01'), dict(sections=[]), dict(dirty=True),
                       dict(changed=True), dict(definitions={'test': 'xyz'})):
            with self.assertRaises(ValueError):
                audit.check_manifest(manifest | change)

    def test_launch_matches_run_id_and_schedule(self):
        manifest = self.manifest
        args = manifest['command']
        default = ['run.py', '--engine', 'jit', '--serial=1', '--out=/tmp/pack']
        sections = ['micro', 'matrix', 'stress', 'replay']
        smoke = dict(manifest, mode='smoke', dirty=True, sections=sections, command=[*default, '--mode=smoke'])
        self.assertEqual(audit.check_manifest(smoke), ('smoke', sections))
        for change in (dict(command=args[:2] + args[4:]), dict(command=[*args, '--serial=2']),
                       dict(command=[*args, '--serial', 'bad']), dict(command=[*args, '--mode', 'smoke']),
                       dict(run_id=manifest['run_id'].replace('-001-', '-077-')), dict(sections=['matrix']),
                       dict(started='2026-12-30T12:00:00+05:00'), dict(command=[*args, '--serial=000']),
                       dict(command=[*args, '--engine', 'aot']), dict(storage='GitHub hosted ubuntu-24.04'),
                       dict(command=[*args, '--hosted']), dict(host=dict(manifest['host'], machine='aarch64')),
                       dict(host=dict(manifest['host'], platform='Windows-11'))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit.check_manifest(manifest | change)

    def test_worker_host_and_hardware_identity(self):
        for rid, machine, os, managed, backend, image in (
                ('linux-x64', 'x86_64', 'Linux', 'Ubuntu 24.04 LTS', 'sse42-x64', 'ubuntu-24.04'),
                ('linux-arm64', 'aarch64', 'Linux', 'Debian GNU/Linux', 'arm64-crc', 'ubuntu-24.04-arm'),
                ('win-x64', 'AMD64', 'Windows', 'Microsoft Windows 10.0', 'sse42-x64', 'windows-2025')):
            with self.subTest(rid=rid):
                local = dict(self.manifest, rid=rid, run_id=self.manifest['run_id'].replace('linux-x64', rid),
                             host=dict(machine=machine, platform=os + '-test'))
                worker = dict(Os=managed, Architecture=rid.split('-')[1].upper(), Crc=backend, Engine='jit')
                storage = 'GitHub hosted ' + image
                hosted = dict(local, storage=storage, command=[*local['command'], '--storage', storage, '--hosted'])
                audit.check_manifest(hosted)
                audit.check_worker(hosted, worker)
                audit.check_worker(local, dict(worker, Crc='portable'))
                other = 'GitHub hosted ' + ('ubuntu-24.04' if os == 'Windows' else 'windows-2025')
                with self.assertRaises(ValueError):
                    audit.check_manifest(dict(local, storage=other, command=[*local['command'], '--storage', other]))
                for change in (dict(Crc='portable'), dict(Crc='other'), dict(Engine='aot'),
                               dict(Architecture='X86'), dict(Os='Ubuntu' if os == 'Windows' else 'Microsoft Windows')):
                    with self.subTest(change=change), self.assertRaises(ValueError):
                        audit.check_worker(hosted, worker | change)
                with self.assertRaises(ValueError):
                    audit.check_worker(local, dict(worker, Crc='sse42-x64' if backend == 'arm64-crc' else 'arm64-crc'))

    def test_inventory_and_counterbalance(self):
        sections = ('micro', 'matrix', 'stress', 'replay')
        full = list(audit.schedule(sections, 'full'))
        self.assertEqual(Counter(row[0] for row in full), dict(prepare=1, micro=6, path=384, size=72))
        for suite in audit.SUITES:
            for i in range(6):
                lanes = [row[-1] for row in full if row[:-1] == ['path', i, 'mixed', suite, 32]]
                expected = ['p0', 'raw', 'z3', 'rawh', 'z3h']
                self.assertEqual(lanes, expected[::-1] if i % 2 else expected)
        self.assertEqual(list(audit.schedule(['micro'], 'smoke')), [['micro', 0]])

    def test_corpus_lock_and_coverage(self):
        preset = audit.LOCK['mixed']
        inputs = [dict(Name='mixed', Suite=suite, PayloadSha256=preset['payload_sha256'],
                       Count=preset['chunks'], Bytes=preset['length'], SequenceSha256=preset[suite], MapSha256='a'*64)
                  for suite in audit.SUITES]
        audit.validate_inputs({'Inputs': inputs}, ['matrix'], 'full')
        for bad in (inputs[:1], inputs + inputs[:1], [dict(inputs[0], Count=2408), inputs[1]],
                    [dict(inputs[0], SequenceSha256='0' * 64), inputs[1]]):
            with self.assertRaises(ValueError):
                audit.validate_inputs({'Inputs': bad}, ['matrix'], 'full')

    def test_paired_ratios(self):
        samples = {('lookup', 256, 0, 'Fixed24'): [dict(ns=t) for t in (5, 2, 30)],
                   ('lookup', 256, 0, 'Fixed32'): [dict(ns=t) for t in (1, 10, 100)]}
        pair, = audit.compare(samples)
        self.assertEqual(pair['ratios']['ns'], [.3, .2, 5])

    def test_overhead_correction(self):
        row = dict(Elapsed=110, Overhead=10, Allocated=0, Repeats=5, Operations=10)
        self.assertEqual(audit.batch_ns(row, 10 ** 9), 2)
        with self.assertRaises(ValueError):
            audit.batch_ns(dict(row, Elapsed=10), 10 ** 9)


class ReplayTests(unittest.TestCase):
    def test_fixed_boundaries_are_independent_of_real_files(self):
        name = 'managed-binary-holdout'
        sources, files, cases = {}, {}, []
        for suite in audit.SUITES:
            sources[name, suite] = dict(Count=2, Bytes=2000)
            for lane, size in (('p0size', 2304), ('rawsize', 2288), ('z3size', 1272)):
                files[name, suite, lane] = dict(packs=1, physical=size)
            for lane, g in (('Z1-L3', 2), ('G-C4-L3', 1)):
                cases.append(dict(Name=name, Suite=suite, Variant=lane, Count=2, Groups=g, Raw=2000, Stored=1000,
                                  Physical=1336 + 32 * g, ImageSha256='b'*64))
        single, grouped, *_ = audit.replay(cases, files, sources, 'smoke')
        self.assertEqual(single['bytes68'] - single['bytes60'], 16)
        self.assertEqual(single['bytes60'], 1288)
        self.assertEqual(single['actual_v1'], 1272)
        self.assertEqual(single['savings60'], 1 - 1288 / 2288)
        self.assertEqual(single['actual_savings'], 1 - 1272 / 2288)
        self.assertEqual(grouped['bytes60'], 1320)
        self.assertNotIn('actual_v1', grouped)
        for incomplete in (cases[:-1], [dict(cases[0], Physical=1288), *cases[1:]]):
            with self.assertRaises(ValueError):
                list(audit.replay(incomplete, files, sources, 'smoke'))


class PhysicalTests(unittest.TestCase):
    def setUp(self):
        measure = dict(Elapsed=10, Allocated=2, Cpu100ns=10)
        opens = dict(Total=measure, Overhead=1, Opens=1, Capped=False)
        batch = dict(Elapsed=90, Overhead=10, Repeats=2, Operations=1, Allocated=0)
        self.write = dict(Counts=[1], StoredBytes=50, PhysicalBytes=278, ZstdFrames=1, ScratchBytes=128,
                          ScratchPeak=192, EncodeAttempts=1, WriterMetadataPeak=65536, FinalizeTicks=[1],
                          FinalizeAllocated=0, PeakWorkingSet=200000, Total=measure)
        memory = dict(OpenPeak=220000, RestorePeak=250000, IndexTotal=232,
                      LargestFrameBuffers=150, LargestVerificationScratch=150)
        self.read = dict(Method='file', Memory=memory, RandomTicks=[100] * 1000 + [1000] * 24, Requested=102400,
                         Fetched=51200, Decoded=102400, ZstdOutput=102400, Decodes=1024, PacksTouched=1,
                         RestoreDecoded=100, RestoreDecodes=1, RestoreSha256='abc', Lookup=batch, Ordinal=batch,
                         Cache=dict(Pages=1, Resident=0, Outcome='page-cold'), FirstOpen=measure,
                         WarmCache=dict(Pages=1, Resident=1, Outcome='fully-resident'),
                         FirstFramePerPack=measure, RandomTotal=measure, Restore=measure, Tail=opens,
                         Parse=opens, TailReadBytes=104, TailReadCalls=2, OpenReadBytes=228,
                         OpenReadCalls=4, FrameReadCalls=1, FrameReadBytes=50, IndexHighWater=232,
                         OpenRangeBytes=228)

    def verify(self):
        item = dict(Name='low-entropy', Count=1, Bytes=100, PayloadSha256='abc')
        result = dict(Write=self.write, SourceSha256='abc', BeforeRebuildPeak=260000, RebuildPeak=270000,
                      ProcessPeak=300000, Verify=self.write['Total'],
                      Rebuild=self.write['Total'], Reads=[self.read], Transfers=[])
        host = dict(Frequency=10 ** 9, TimestampCost=10)
        return audit.path_data(result, item, 'z3', 32, 'full', host, 1024)

    def test_single_chunk(self):
        sample = self.verify()
        self.assertEqual(sample['file_decode_amp'], 1)
        self.assertEqual(sample['file_fetch_amp'], .5)
        self.assertEqual(sample['file_remote_requests'], 1027)
        self.assertEqual(sample['file_remote_bytes'], 228 + 51200)
        self.assertEqual(sample['file_p95_us'], .09)

    def test_range_bounds_cover_the_touched_subset(self):
        counts = [11, 3, 5]
        for stride in (60, 68):
            def valid(frames, packs=2):
                audit.check_ranges(counts, stride, 2, packs, 168 * packs + stride * frames)
            valid(8)
            valid(16)
            valid(3, 1)
            for frames, touched in ((7, 2), (17, 2), (19, 3), (0, 0), (12, 1), (6, 1), (10, 2)):
                with self.subTest(frames=frames, touched=touched), self.assertRaises(ValueError):
                    valid(frames, touched)
            with self.assertRaises(ValueError):
                audit.check_ranges(counts, stride, 2, 2, 336 + 8 * stride + 1)

    def test_raw_fallback_fetches_exact_bytes(self):
        self.write.update(PhysicalBytes=328, StoredBytes=100, ZstdFrames=0)
        self.read.update(RestoreDecodes=0, FrameReadBytes=100, Fetched=102400, Decodes=0, ZstdOutput=0)
        self.read['Memory'].update(LargestFrameBuffers=100, LargestVerificationScratch=100)
        self.assertEqual(self.verify()['file_fetch_amp'], 1)
        for key, value in (('Fetched', 102399), ('Decodes', 1), ('ZstdOutput', 1)):
            before, self.read[key] = self.read[key], value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify()
            self.read[key] = before

    def test_no_dropped_rows_or_fake_cold_reads(self):
        for row, key, value in ((self.write, 'PhysicalBytes', 286), (self.write, 'ScratchPeak', 0),
                                (self.read, 'RestoreDecodes', 0), (self.read, 'Decoded', 200000),
                                (self.read, 'TailReadBytes', 96), (self.read, 'RandomTicks', [10] * 1023),
                                (self.read, 'OpenRangeBytes', 0), (self.read, 'OpenRangeBytes', 288),
                                (self.read, 'Decodes', 0), (self.read, 'Fetched', 102400),
                                (self.read['Cache'], 'Resident', 1), (self.read['WarmCache'], 'Resident', 0),
                                (self.read['Memory'], 'IndexTotal', 228)):
            with self.subTest(key=key):
                before, row[key] = row[key], value
                with self.assertRaises(ValueError):
                    self.verify()
                row[key] = before


if __name__ == '__main__':
    unittest.main()
