"""One Pack measurement attempt. Only a complete, audited lane may pass."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
import sys

from audit import require, schedule

sys.path.insert(1, str(Path(__file__).resolve().parents[1] / 'repository-pack-lab'))
import v1_differential_record as differential


# In workflow order. The serial allocator reserves offset 6 for the oracle.
MATRIX = tuple((image, rid, engine)
               for image, rid in (('ubuntu-24.04', 'linux-x64'), ('ubuntu-24.04-arm', 'linux-arm64'),
                                  ('windows-2025', 'win-x64'))
               for engine in ('jit', 'aot'))
SECTIONS = ['micro', 'matrix', 'stress', 'replay']
FILES = ('manifest.json', 'build.log', 'raw.jsonl.gz', 'summary.json')


sha = differential.sha
utc = differential.utc


def digests(out):
    return {f: sha(out / f) for f in FILES if (out / f).is_file()}


def assignment(meta, dispatch, first, slot, attempt, head):
    require(type(slot) is int and 0 <= slot < len(MATRIX), 'Unrecognized measure lane')
    image, rid, engine = MATRIX[slot]
    serial = differential.serial(first, str(slot), attempt)
    day = meta['started'][:10].replace('-', '')
    require(isinstance(dispatch, str) and re.fullmatch('[1-9][0-9]*', dispatch) and
            meta['head'] == head and not meta['dirty'] and meta['mode'] == 'full' and
            meta['sections'] == SECTIONS and (meta['rid'], meta['engine']) == (rid, engine) and
            meta['storage'] == f'GitHub hosted {image}' and
            meta['run_id'] == f'REPO-PACK-001/RUN-{day}-{serial:03}-{head[:7]}-{rid}', 'Wrong hosted job')
    return dict(dispatch=dispatch, first_serial=first, lane=slot, attempt=attempt)


@contextmanager
def record(out, meta):
    """Preserve diagnostics once a directory exists, even on a failed build or rejected cell."""
    receipt = dict(run_id=meta['run_id'], hosted=meta.get('hosted'), started=meta['started'],
                   stage='build', cell=None, completed=0, status='failed')
    try:
        yield receipt
        require(receipt['stage'] == 'audited' and receipt['cell'] is None and
                receipt['completed'] == sum(1 for _ in schedule(meta['sections'], meta['mode'])) and
                all((out / f).is_file() for f in FILES), 'Incomplete lane')
        receipt['status'] = 'passed'
    except BaseException as error:
        # Keep job logs for detail. Never copy a child command or arbitrary output into the receipt.
        receipt['error'] = type(error).__name__
        if isinstance(error, subprocess.CalledProcessError):
            receipt['returncode'] = error.returncode
        raise
    finally:
        receipt.update(finished=utc(), files=digests(out))
        path = out / 'receipt.json'
        with path.open('x') as stream:
            json.dump(receipt, stream, indent=2)
            stream.write('\n')
        print('receipt.json SHA-256', sha(path), flush=True)
