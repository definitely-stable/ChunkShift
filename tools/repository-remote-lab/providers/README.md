# Local S3 probes for repository reads and publication

Experiment `REPO-REMOTE-005` · Refs #13 and #148

This Linux x64 engineering lab uses the S3 gateway of SeaweedFS mini 4.60 and the
experimental local R2 S3 endpoint of Cloudflare Miniflare 5.20261217.1 with workerd
1.20261217.1. Both speak HTTP on literal loopback addresses. The tests exercise
transport semantics using synthetic bytes. They do not establish cloud compatibility,
replication, durable publication, repository integrity or restore performance.

## Setup and execution

Use a private Linux host with Python 3.12, Node.js 24 and npm 11. The installer fetches
only pinned tooling from the public GitHub release, npm and PyPI. Use a new short
absolute path outside the checkout with an existing parent directory. Leave about
700 MiB free. The local providers require no account, token or cloud configuration.

```sh
lab=/tmp/chunkshift-local-lab
bash tools/repository-remote-lab/providers/prepare.sh "$lab"
export PYTHONPATH="$PWD/tools/repository-remote-lab:$lab/site"
python3 -B -m unittest -v providers.test_session
python3 -B -m providers.compare --tools "$lab" --output "$lab/run-001.json" --sequence 1
```

A decision run requires a clean checkout, an unused output path and a unique daily
sequence in 1..999. Use `--development` for exploratory runs without a RunId.
The definition digest hashes sorted tracked filenames relative to this directory,
each followed by a zero byte and the binary SHA-256 of that file. Keep the output
outside the checkout until the run ends. Only compact observations enter the record.

The harness starts one disposable process group at a time in a fresh private directory
with a minimal environment, synthetic random local credentials and no remote bindings.
SeaweedFS uses `us-east-1` and an explicit signed bucket creation. Miniflare uses `auto`
and its preconfigured bucket on `/cdn-cgi/local/r2/s3`. No client uses redirects, an
external host, per-object HEAD, LIST or retries. Inspecting the new group’s Linux
socket records verifies that listeners are on loopback. Run on a trusted local machine,
since loopback services are accessible to other local processes. The context manager
stops the group and removes its data on normal return and exceptions. After an abrupt
host or process kill, check for orphan processes before removing leftover `run-*`
directories. Do not reuse an old data directory.

## Lab runtime update

Use a fresh installation. Miniflare currently pins ws 8.23.1. The lab overrides
that dependency with 8.23.4 and verifies the installed version and lockfile before
launch. The original 001 captures stay immutable. For a fresh 005 and 006 control
require the same checks, service binary digests, byte comparisons, and outcomes
as before. Compare the 006 counters excluding clocks, peak concurrency and overlap
masks. Bind subsequent 007 captures to the exact corresponding control digest.

A sealed Linux memory descriptor supplies the child process with its short-lived
configuration on standard input. SeaweedFS reopens the configuration during
startup. A one-shot pipe cannot serve a second read. The lab creates no named
credential file and passes no keys in process arguments or the environment.
The same trusted local host and disposable process boundary still apply.

## Session API for other labs

```python
from pathlib import Path
from providers import local_session

with local_session("miniflare", tools=Path("/tmp/chunkshift-local-lab")) as session:
    tags = session.upload({"packs/fixture.pack": Path("fixture.pack")})
    data, tag = session.get("packs/fixture.pack", if_match=tags["packs/fixture.pack"])
    read_url = session.presign_get("packs/fixture.pack")
    head_tag = session.put("ref-main.head", b"fixture-head-1")
    write_url = session.presign_put("ref-main.head", if_match=head_tag)
    # Pass URLs privately to the client while the session is alive.
```

Switch the name to `seaweedfs` for the other service. `origin` is a path-style URL
including the bucket and trailing slash. Supply repository-relative plain ASCII
keys. For each known object, `presign_get` signs GET for a maximum of 300 seconds.
A client can add Range and If-Match. `presign_put` signs the exact conditional
header. The caller must send `If-None-Match: *` for creation or `If-Match` with the
exact quoted ETag supplied as `if_match` for replacement. Treat URLs as credentials.
Pass them through private IPC and keep them out of logs, process arguments and
research records. No API accepts cloud endpoints or authentication material.

`get` and `put` sign locally with SigV4 headers. HTTP failures raise `ProviderError`
with `status` and `code`. `upload` processes only explicitly supplied small regular
fixture files, in mapping order, one at a time. The default 64 MiB limit applies per
object and can be set with `max_object_bytes` up to 256 MiB. Keep the fixture tree
private and stable. The caller chooses immutable artifacts, validates their bytes and
publishes mutable refs last. Separate complete repository tests must bind an independent
trusted generation and publication sequence. ETags are opaque transport validators.

## Frozen hypothesis and decision rule

Both local S3 endpoints should support exact single-range reads and conditional
publication on one server instance. Adopt the endpoints as **local test fixtures
only** if all checks pass on both. Defer on an incomplete run. Reject a provider for
this test profile on an observed correctness violation. Capture admission differences,
including anonymous status and ETag reuse, even when both services satisfy the rule.

- Create one 8,193-byte object with `If-None-Match: *`. A changed duplicate must return
  412. A full conditional read must reproduce the original bytes with the same quoted
  validator, exact length and no ambiguous framing. Anonymous access must fail with
  400 `InvalidArgument` or 403 `AccessDenied`. Preserve the observed pair.
- Use both header and query SigV4 with `Range: bytes=7-4103` and If-Match. Require
  exact bytes, 206, ETag, Content-Range and Content-Length. Require 412 for a stale
  tag and 416 for a range starting at EOF.
- Conditional replacement on a missing key must fail with 404 or 412 and leave the
  key absent. Presigned creation and replacement must advance the validator on
  changed bytes. A stale conditional read and write must return 412. Read back the
  committed bytes. In a separate A → B → A control, observe whether the original
  tag recurs. Actual refs must preserve publication ordering.
- Per provider, run six pairs of creates and six pairs of conditional replacements
  on distinct keys. Each pair uses one header-signed and one URL-signed writer.
  Both TCP connections must reach a barrier before either PUT. Require exactly one
  200 and one 412, the successful body and tag on immediate GET, rejection of a
  further stale write with 412, and an unchanged reread. There is no winner preference
  and no retry-to-success. Every case gets a separate observation.

For documented emulator scope, see [local R2 S3 support and limits](https://developers.cloudflare.com/r2/local-development/#serve-buckets-over-the-s3-api).
For deployment-specific semantics, consult [R2 conditional operations](https://developers.cloudflare.com/r2/api/s3/conditional-operations/),
[R2 consistency](https://developers.cloudflare.com/r2/reference/consistency/), and
[AWS conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html).
