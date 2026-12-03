# R1-C.3c.4b.4a — integrated native Pack data-block EIO

Status: ACCEPTED / INTEGRATED_PACK_NATIVE_EIO_ONLY (#562).
Refs #10 #133 #144. #561 accepted at e72ef41ae2af8195bcc4b75318564adc25ec37f1,
exact tree 48594a909d427699570d98b3a018fb589b44eb75. Existing gates unchanged.

Each suite SHA-256/BLAKE3, Linux x64/ARM64: three independent fresh 16MiB
disposable ext4 images, matching full positive control and first verifier
read fault. Target logical blocks 0 (header), 8192 (interior payload),
65536 (shared tail: index/footer/trailer and last payload bytes). The
pinned 65850-byte P0 fixture cannot distinguish independent physical
index/footer/trailer EIO: first trailer request encounters the tail fault.
Do not claim separate index/footer failures. Future distinct geometry
requires a separately qualified fixture.

Independently decode FIEMAP for every allocated logical block (17 Pack,
one Anchor, one Ledger), no overlap, flags only LAST or zero. Prove each
physical block against exact fixture bytes from unmounted backing.
No live table switch, raw mounted I/O, syscall error injection, or
cache fallback. Full cold page vector after fadvise/mincore, require 4KiB
pages; read-only noatime mount. Exact dm error table for one 4KiB block
and restore linear mapping after unmount. Full backing SHA-256 identical
before, after control, fault and restore; archive complete images and
target-block witnesses, table and geometry evidence. Native trace
requires exact positive positional read prefix then one EIO; payload
permits short positive result only up to the target block boundary then
one EIO on continuation. No later read, no fallback, no verifier receipt
or observer result, no second snapshot. Preserve IOException (not
InvalidDataException), checked child and retained close and lease
continuity via the shared proof. Exact inherited FD inventory/fdinfo,
blocked contender, no children, final acquired contender, confirmed
cleanup. Positive control uses original full observation oracle.
All exact-head gates, synthetic tests and original ZIP review mandatory.

Out of scope: second snapshot fault, retained reread EIO, separate
index/footer geometry, unstable namespace, recovery/publication,
antirollback and power-loss. Production DEFER.

## First hosted run: evidence namespace defect

Run 47110374141, head 6e8b483582d2ecc74090ac0db3e5845278ab9ec6,
failed on both architectures before the first mapper fault was activated.
Original ARM64 ZIP 15722835225 SHA-256
9eb814fad6f6e97a85df423fc37880c13fe7ab17d070b98dd9335b5d156bab96;
x64 ZIP 15721547312 SHA-256
053532f4b3781d13016198727757c48c9961658081d68704f87e2c3a54640d1f.
Both independently downloaded, ZIP CRC and all 280 internal hashes
checked. Each had all ten expected observer outputs plus nineteen
supervisor FIEMAP files erroneously sharing the observer glob. Positive
verdict and cold vectors present, cases.jsonl empty; no native EIO claim.
Use validated geometry-prefixed exclusive evidence names instead of
filtering out files. Check empty output namespace before launch and
exact output inventory afterward (including all unexpected bin/snapshot
files). Test all six labels, all 57 geometry names per label, positive
inventory, missing output and unexpected control/fault output. Preserve
physical fault, reader and lease requirements. Fresh qualification required.

Accepted #562 at c7a5de94371a8a48fec21c55bf91ac5e617a024c, qualified tree
c5e474d67a7911fdf2ed6673fcd90fdd4ce0d042. 35/35 applicable workflows PASS;
original archive audit comment 7380253561, final acceptance 7380601776.
Next retained-FD native EIO. Production DEFER.
