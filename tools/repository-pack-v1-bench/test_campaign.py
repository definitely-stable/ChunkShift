"""Ordinary lane failures, selection boundaries and offline replay. No timed workers."""
from contextlib import redirect_stdout
import gzip
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import campaign
import lane
import run


def write(path, data):
    path.write_text(json.dumps(data))


class Interruption(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'job'
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(sys, 'argv', ['run.py', '--mode', 'full', '--engine', 'jit',
                                                   '--serial', '003', '--out', str(self.out), '--sections', 'micro']))
        self.enterContext(patch.object(run, 'state', return_value=('a' * 40, False)))
        self.enterContext(patch.object(run, 'command', return_value='11.0.101'))
        self.enterContext(patch.object(run.platform, 'machine', return_value='x86_64'))
        self.enterContext(patch.object(run.platform, 'system', return_value='Linux'))
        self.build = self.enterContext(patch.object(run, 'build', return_value=(['build'], ['worker'])))
        self.files = self.enterContext(patch.object(run, 'binaries', return_value={'worker': '0' * 64}))
        self.enterContext(patch.object(run, 'micro', return_value=[]))
        self.output = json.dumps(dict(Host=dict(Architecture='X64', Engine='jit', Os='Linux', Crc='portable', Frequency=1), Micro=[]))
        self.child = self.enterContext(patch.object(subprocess, 'check_output', return_value=self.output))
        self.audit = self.enterContext(patch.object(run, 'audit'))

    def failed(self, stage, completed, cell, kind):
        with self.assertRaises(kind):
            run.main()
        record = campaign.read(self.out / 'receipt.json')
        self.assertEqual((record['status'], record['stage'], record['completed'], record['cell'], record['error']),
                         ('failed', stage, completed, cell, kind.__name__))
        self.assertEqual(record['files'], lane.digests(self.out))
        self.assertLessEqual(record['started'], record['finished'])
        self.assertEqual(record['run_id'], campaign.read(self.out / 'manifest.json')['run_id'])
        with self.assertRaisesRegex(ValueError, 'Incomplete measurement'):
            campaign.verify_measure(self.out, lane.sha(self.out / 'receipt.json'), {}, 0, '1')
        return record

    def test_build_failure(self):
        self.build.side_effect = subprocess.CalledProcessError(37, ['private-arguments'])
        row = self.failed('build', 0, None, subprocess.CalledProcessError)
        self.assertEqual(row['returncode'], 37)
        self.assertNotIn('private-arguments', str(row))
        self.assertNotIn('raw.jsonl.gz', row['files'])

    def test_partial_raw(self):
        self.child.side_effect = [self.output, self.output, subprocess.CalledProcessError(12, ['halt'])]
        row = self.failed('worker', 2, ['micro', 2], subprocess.CalledProcessError)
        self.assertEqual(row['returncode'], 12)
        with gzip.open(self.out / 'raw.jsonl.gz') as stream:
            self.assertEqual([json.loads(line)['spec'] for line in stream], [['micro', 0], ['micro', 1]])
        self.assertEqual(campaign.read(self.out / 'manifest.json')['binary_sha256'], {'worker': '0' * 64})

    def test_rejected_response(self):
        self.child.return_value = '{'
        self.failed('validate', 0, ['micro', 0], json.JSONDecodeError)

    def test_interruption(self):
        self.child.side_effect = KeyboardInterrupt
        self.failed('worker', 0, ['micro', 0], KeyboardInterrupt)

    def test_drift_at_end(self):
        self.files.side_effect = [{'worker': '0' * 64}, {'worker': '1' * 64}]
        self.failed('source', 6, None, RuntimeError)

    def test_audit_failure(self):
        self.audit.side_effect = ValueError('rejected')
        self.failed('audit', 6, None, ValueError)

    def test_no_summary(self):
        self.failed('audited', 6, None, ValueError)

    def test_success_and_no_clobber(self):
        self.audit.side_effect = lambda out: write(out / 'summary.json', {})
        run.main()
        record = campaign.read(self.out / 'receipt.json')
        self.assertEqual((record['status'], record['completed'], record['hosted']), ('passed', 6, None))
        self.assertEqual(record['files'].keys(), set(lane.FILES))
        with self.assertRaises(FileExistsError):
            run.main()
        self.assertEqual(campaign.read(self.out / 'receipt.json'), record)


class Selection(unittest.TestCase):
    head = 'a' * 40

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(campaign, 'state', return_value=(self.head, False)))
        self.picks = dict(dispatch='101', first_serial='1', head=self.head,
                          selected=[dict(attempt='2' if i == 1 else '1', sha256='d' * 64) for i in range(7)])
        self.measure = self.enterContext(patch.object(campaign, 'verify_measure'))
        self.measure.side_effect = lambda folder, digest, selection, i, attempt: (str(i), 'same', 'inputs')
        self.oracle = self.enterContext(patch.object(campaign.differential, 'verify'))
        start = self.root / 'pack-v1-differential-attempt-1'
        start.mkdir()
        self.start = start / 'start.json'
        write(self.start, dict(head=self.head, dispatch='101', first_serial='1', attempt='1', run_id='oracle'))

    def test_partial_rerun_with_explicit_choices(self):
        result = campaign.verify(self.root, self.picks)
        self.assertEqual(result['run_ids'], ['0', '1', '2', '3', '4', '5', 'oracle'])
        self.assertEqual(result['distinct_binary_sets'], 1)
        self.assertEqual([call.args[0].name for call in self.measure.call_args_list],
                         [f'pack-v1-{image}-{engine}-attempt-{2 if i == 1 else 1}'
                          for i, (image, _, engine) in enumerate(lane.MATRIX)])
        self.oracle.assert_called_once_with(self.start.parent, 'd' * 64)

    def test_reject_incomplete_or_unbound(self):
        for key, value in (('selected', self.picks['selected'][:6]), ('head', 'c' * 40),
                           ('first_serial', '987'), ('dispatch', '102')):
            with self.subTest(key=key), self.assertRaises(ValueError):
                campaign.verify(self.root, {**self.picks, key: value})
        for attempt in ('0', '01', '1/../../job', -1):
            self.picks['selected'][0]['attempt'] = attempt
            with self.subTest(attempt=attempt), self.assertRaises(ValueError):
                campaign.verify(self.root, self.picks)

    def test_fresh_binary_sets(self):
        self.measure.side_effect = lambda *args: (str(args[3]), 'same', str(args[3]))
        with self.assertRaisesRegex(ValueError, 'different inputs'):
            campaign.verify(self.root, self.picks)
        self.measure.side_effect = lambda *args: (str(args[3]), str(args[3]), str(args[3]))
        self.assertEqual(campaign.verify(self.root, self.picks)['distinct_binary_sets'], 6)

    def test_assignment(self):
        for i, (image, rid, engine) in enumerate(lane.MATRIX):
            meta = dict(started='2027-01-02T00:00:00+00:00', head=self.head, dirty=False,
                        rid=rid, engine=engine, mode='full', sections=lane.SECTIONS, storage=f'GitHub hosted {image}',
                        run_id=f'REPO-PACK-001/RUN-20270102-{8+i:03}-aaaaaaa-{rid}')
            job = lane.assignment(meta, '11', '1', i, '2', self.head)
            self.assertEqual(job, dict(dispatch='11', first_serial='1', lane=i, attempt='2'))
            for field, new in (('storage', 'other'), ('mode', 'smoke'), ('dirty', True), ('sections', ['micro']),
                               ('engine', 'aot' if engine == 'jit' else 'jit'), ('head', 'f' * 40),
                               ('rid', 'win-arm64'), ('run_id', meta['run_id'].replace('-20270102-', '-20270101-'))):
                with self.subTest(slot=i, field=field), self.assertRaises(ValueError):
                    lane.assignment({**meta, field: new}, '11', '1', i, '2', self.head)
            with self.assertRaises(ValueError):
                lane.assignment(meta, '11', '1', i, '1', self.head)


class MeasurementReceipt(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.raw = self.out / 'raw.jsonl.gz'
        self.receipt = self.out / 'receipt.json'
        self.o = dict(dispatch='104', first_serial='1', head='f' * 40)
        self.job = dict(dispatch='104', first_serial='1', lane=0, attempt='1')
        self.meta = dict(run_id='REPO-PACK-001/RUN-20270102-001-fffffff-linux-x64',
                         mode='full', dirty=False, sections=lane.SECTIONS, storage='GitHub hosted ubuntu-24.04',
                         started='2027-01-02T00:00:00Z', finished='2027-01-02T00:00:01Z',
                         rid='linux-x64', engine='jit', raw_file=self.raw.name, head=self.o['head'],
                         hosted=self.job, command=['run.py', '--hosted'], definitions=run.definitions(),
                         providers=run.dependencies(), tiered_compilation=0, project_target='net10.0',
                         sdk='11.0.101', python='3.14.10', binary_sha256={'worker': '0' * 64},
                         binary_corpus={k: 'a' * 64 for k in ('ChunkShift', 'ChunkShift.Repository',
                            'ChunkShift.Repository.CompressionLab', 'Blake3', 'ZstdSharp')})
        # Test the envelope apart from the independent historical raw replay.
        write(self.out / 'manifest.json', self.meta)
        (self.out / 'build.log').write_text('build')
        with gzip.open(self.raw, 'wt') as rows:
            rows.write(json.dumps(dict(data=dict(Workloads=dict(Inputs=[
                dict(Name='real-dotnet-bins', Suite=s) for s in ('sha256', 'blake3')])))))
        (self.out / 'summary.json').write_bytes(b'summary\r\n')

        def regenerate(folder, output):
            self.assertEqual(folder, self.out)
            output.write_bytes(b'summary\n')
            return {'host': {'Runtime': '.NET 10.0.16'}}

        self.enterContext(patch.object(campaign, 'audit', side_effect=regenerate))
        self.enterContext(redirect_stdout(io.StringIO()))
        with patch.object(lane, 'utc', return_value='2027-01-02T00:00:02Z'), lane.record(self.out, self.meta) as rec:
            rec.update(stage='audited', completed=463)
        self.record = campaign.read(self.receipt)

    def verify(self):
        return campaign.verify_measure(self.out, lane.sha(self.receipt), self.o, 0, '1')

    def test_digest_and_inputs(self):
        run_id, binaries, inputs = self.verify()
        self.assertEqual(run_id, self.meta['run_id'])
        self.assertEqual(len(binaries), 5)
        self.assertEqual(set(inputs), {'sha256', 'blake3'})
        with self.assertRaisesRegex(ValueError, 'receipt digest'):
            campaign.verify_measure(self.out, '0' * 64, self.o, 0, '1')
        self.raw.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Measurement files'):
            self.verify()

    def test_receipt_must_be_complete(self):
        for key, value in (('completed', 462), ('cell', ['micro', 5]), ('stage', 'audit'), ('error', 'broken'),
                           ('finished', '2027-01-02T00:00:00Z'), ('hosted', dict(self.job, dispatch='12')),
                           ('hosted', dict(self.job, attempt='2')), ('hosted', dict(self.job, lane=1))):
            write(self.receipt, {**self.record, key: value})
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify()

    def test_recomputed_summary_and_provenance(self):
        for key, value in (('providers', {}), ('definitions', {}), ('binary_corpus', {}), ('command', ['run.py']),
                           ('mode', 'smoke'), ('tiered_compilation', 1), ('sdk', '10.0.101'), ('python', '3.12.1')):
            write(self.out / 'manifest.json', {**self.meta, key: value})
            write(self.receipt, dict(self.record, files=lane.digests(self.out)))
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify()
        write(self.out / 'manifest.json', self.meta)
        (self.out / 'summary.json').write_text('other')
        write(self.receipt, dict(self.record, files=lane.digests(self.out)))
        with self.assertRaisesRegex(ValueError, 'Summary mismatch'):
            self.verify()


class HistoricalControls(unittest.TestCase):
    def test_unmodified_lanes(self):
        data = run.REPO / 'docs/research/results/data/REPO-PACK-001-20261230-002'
        for engine, digest in [('jit', '87b8ec6fecea89a7c58d12923592fd56d365b1936341521b236b26ee65c641f3'),
                               ('aot', '447fda67ab160038cf1343c13fb92534e3b75c3fc98d9b575839ef988ce4d97c')]:
            self.assertEqual(lane.sha(data / engine / 'manifest.json'), digest)
            with tempfile.TemporaryDirectory() as temp:
                summary = campaign.audit(data / engine, Path(temp) / 'summary.json')
            self.assertEqual(summary['host']['Engine'], engine)
            self.assertEqual(summary['rounds'], 6)


if __name__ == '__main__':
    unittest.main()
