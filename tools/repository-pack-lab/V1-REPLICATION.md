# REPO-INDEX-002 · Transferring new metadata and reading a complete snapshot

Refs #145. Apply the [shared payload cap](V1-BANDWIDTH.md) to HTTP transfer
of actual outputs of the [lifecycle experiment](V1-LIFECYCLE.md). Measure
the cost of the different immutable write sets, separately from local
construction, compaction, pack reads, catalog selection and verification.
This fixture runs only on IPv4 loopback. It supplies no repository backend.

## Method and decision

Use the 64k mixed profile from run 009. Match the GIC bytes and verify
every section under its pin before the trial. For each stage alternate
A/E2 then E2/A across four pairs. Rotate stage order. Each transfer uses
one new HTTP/1.1 connection, reused during that pass. Pace the sender at
100 MiB/s, 64 KiB grants, plus 8 ms per reply. Replay every payload grant.
No batching across independent objects. A sends GIX files before the GIC.
Build and recovery each start with an empty store. For compaction, count
a PUT only for an object absent from both input generations. Seed unchanged
objects outside timing. Only new metadata enters the timed PUT pass.
Require create-only PUTs, exact sizes, full-body SHA-256 checks at the
receiver and 201 responses. Reject a repeated creation. Use buffered
filesystem writes. The measured server never handles concurrent writers.

Separately time a cold client downloading **all** snapshot objects, including
retained children. The read origin uses the run 009 validators derived
from object names, 206 for a complete E2 range and 200 for each A object.
The separate PUT sink returns a full-body SHA-256 tag. Neither fixture
passes its ETag to the other. Check every received byte against the originals
outside timing. Reject any discrepancy. Exclude fixture startup and cleanup.
Report all samples, medians and paired wins. These sequential timings
cannot establish optimal concurrency or overturn the topology and 2× new
byte gates in the lifecycle study. No real cloud, TLS, durable PUT,
WAN or remote ref swap is involved.

## Reproduce

Use the local working outputs of the lifecycle trial for the same mixed
profile. The retained run 009 JSON pins the expected objects. The offline
audit checks traffic, order and grants without requiring the working files.

```sh
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_replication.py" "$new" --images "$lifecycle" --sequence 010
python3.14 -B "$lab/v1_replication.py" "$new" --audit
```
