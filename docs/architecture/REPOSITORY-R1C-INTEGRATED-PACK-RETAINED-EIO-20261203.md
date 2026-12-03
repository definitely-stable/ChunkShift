# R1-C.3c.4b.4b — retained Pack FD native EIO

Status: IMPLEMENTED / QUALIFICATION PENDING / INTEGRATED_PACK_RETAINED_EIO_ONLY.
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
