# R1-C.3c.4b.4b — retained Pack FD native EIO

Status: ACCEPTED / INTEGRATED_PACK_RETAINED_EIO_ONLY (#563).
Refs #10 #133 #144. #562 accepted at c7a5de94371a8a48fec21c55bf91ac5e617a024c.
Reuse existing fresh ext4 geometry, cold cache, backing images and cleanup
harness with a separate retained mode; retain earlier mode and all gates.
Same 3 physical blocks per suite/architecture, 12 paired experiments overall.
First actual verifier fully succeeds and closes inherited FD. Test-only
wrapper parks immediately after verify_fd returns, before retained seek/read.
Strict marker/pipe provenance and actual FD inventory before activation and
before release; same retained descriptor, inode, mount, position 0 and lease,
no alias. Independent contender remains blocked. Only the isolated readonly
fixture switches from linear to one-block error mapping at the checkpoint,
via previously qualified live switch. Positive control uses same checkpoint
with linear mapping. Verify FIEMAP before and after transition, evict all
fixture pages and verify mincore. Original observer code unchanged.
Require full verifier receipt and all seven successful positional reads,
verifier checked close and exit 0 before marker, exact marker and continue
pipe I/O before retained seek. Parent first read EIO (header), EIO or exact
8192-byte partial then EIO (payload), full 65536 then EIO (tail). No further
read, no reopen, no second snapshot or exported result on failure, exact
OSError errno 5 at read_pack, checked Pack and lease closes and final
acquired contender. Full backing unchanged and mapping restored.
Success must still complete both snapshots and original positive oracle.
Synthetic mutations of checkpoint/pipe, full verifier reads, seek, partial,
errno, extra read and result required. All applicable exact-head CI and
independent original ZIP review mandatory. No production changes.
Out of scope: second snapshot native EIO, distinct index/footer geometry,
compound faults, power loss, recovery/publication. Production DEFER.

## First hosted run: checkpoint-cache namespace collision

Exact head f0f3d9dc9743aa6c885401329cb424847201cb96, run 47121641586.
Both jobs passed 3/3 synthetic tests, completed the first positive control,
and reached the actual first SHA-256 retained header EIO. They failed
the no-second-snapshot inventory gate: the shared supervisor's own
`<label>-second-cache.json` occupied the second-observer namespace.
Original ARM64 ZIP 15730166960 SHA-256
dd9c80cde46bfe818fda2184a9a3785158664ab90c0ef00ab327f61660f73852,
x64 ZIP 15731666842 SHA-256
4ae9a2d0dcff5a2251c527ce764edf9da68758dfe4971cdd5ae7002b84d794f6.
Downloaded both, checked ZIP CRC and 530 manifest hashes. Independently
confirmed successful seven verifier pread64 calls, verifier exit 0,
marker/release pipe order, same retained seek, actual read EIO, checked
Pack and lease closes, no second Pack open or snapshot exports, cold
release cache, exact mapped header block and blocked checkpoint/release
contenders. Before/control backing images identical; fault backing was
not archived before the inventory failure. cases.jsonl empty; not ACCEPT.
Move retained supervisor cache to checkpoint-prefixed post-transition
namespace, preserve old defaults, exclusive creation. Keep all second
observer artifacts forbidden, including second.stdout/stderr. Test old
collision, distinct new name, genuine second-phase artifacts and exports
on every suite/fault label. No changes to observer, reader, physical
fault geometry, lease or prior acceptance gates. Fresh CI required.

Accepted #563 at 85e6945828a040d60300c541761e24099d298024, qualified tree
16e8aa3a20c13a22c85d5a43ece9f7f0dc64feb1; 36 applicable workflows PASS,
original independent audit and final acceptance 7383261400. Next second
Pack snapshot native EIO. Production DEFER.
