# R1-C.3c.4b.1 — physical integrated Pack observation

Status: ACCEPTED / INTEGRATED_PACK_OBSERVATION_ONLY (#559).
Refs #10 #133 #144. #558 accepted at 192792679a289a37e25d7414699aeaf42ed1adf9; qualified tree 6791f987cbd660d14d7e439e3ef55964697ad993.
23 applicable workflows PASS; original R0 model logs 66/66 Linux and
Windows; review #558 comment 7368195471.

Hosted-only fresh private disposable ext4 x64/ARM64. Use existing real
P0 fixture writer and independent fixture oracle for SHA-256 and BLAKE3,
bind exact actual PackId / physical SHA-256 / length to experimental
ledger and anchor (count 0/1/2). Seven cases per suite: absent/present
for each history, plus prepared present with no positive ownership.
Fresh observer opens one exclusive directory flock; all three files
read relative to that fd with checked type/link/device/extent. Two
complete matching snapshots including Pack bytes, inode and modeled
descriptor. For each present Pack pass ONLY the already opened read-only
Pack fd (not lease) to a fresh .NET process. No pathname reopen in
verifier. Check /proc fd identity, CLOEXEC, mount and read-only flags,
absence of inherited directory lease, exact ready/release handshake and
independent blocked contender while verifier is live. Real RawPackReader
on that inherited fd with before/after statx identity, explicit checked
native close of child copy before receipt; observer reads exact bytes
from the same still-held fd, checks metadata and digest, closes it.
Ownership is externally supplied fixture inode, not inferred from name,
and does not authorize adoption. Independent expected verdict matrix,
exact before/after images and metadata, raw receipts, no child leak,
final acquired contender. Output only after checked lease close.
No physical invalid-Packs, unstable Pack, native Pack EIO, process-cut
integration, arbitrary namespace or multi-candidate inventory yet.
Actual full verifier failure aborts lab invocation; later negative slices
qualify specific refusals. No syscall-level whole-process mutation proof
or power-loss/antirollback claim. All previous workflows retained.
Exact-head CI and original ZIP audit required. Production DEFER.

## Exact-head build correction

Initial head 87a9879de1bfecad35fc2451a25fc59ccbd3dfeb, run 47039214291, both native jobs failed to
build with CA2219 (throw inside finally); same diagnostic confirmed
in ordinary Linux/Windows CI and namespace regression. Replace with
explicit failure-path checked close (aggregate primary and cleanup;
otherwise rethrow original) and a separate success-path checked close.
Never retry an ambiguous close or emit success before close. No analyzer
suppression. Additionally bind actual retained Pack and inherited fdinfo
to the same directory mount, preserve release and separate first/second
snapshot images and manifests, verify both independently against fixture.
No new qualification claim until exact corrected HEAD passes.

## Independent lease-continuity and inventory review gates

Review at 40cdc883029cf0d7f652decf925f6129a8b00456 identified P1 (point
contention cannot establish continuous lease) and P2 (archived verifier FD
inventory not independently checked). Keep the existing gates and observe
all descendants with external strace -ff -ttt -yy, binding observer PID,
lease FD/path, sole successful exclusive flock and final checked close.
Reject extra flock, early close, alias, shared-table thread interference,
close_range, and table replacement. Require both ordered dirfd-relative
member-open sequences, all observed member I/O and verifier closes within
the lifetime, and stdout only after release. Preserve original traces and
independent receipt. On each suite's prepared-present case run a separate
hosted-only unlock/relock control on unchanged fixture bytes: the previous
observation oracle must pass, the actual successful unlock/relock must be
witnessed, and the new trace oracle must reject. No acceptance result is
derived from that control. Independently parse every saved verifier FD
inventory; require exact Pack FD/identity/target and reject any directory
identity or target, including an alias. Synthetic negatives cover missing
and malformed inventory and lease operations. Scope remains cooperative
hosted Linux, not arbitrary external process interference, power loss or
production authority. Requalify all applicable exact-head gates and audit
original archives on both architectures before merge.

Initial traced run 47084961059 failed on both hosted architectures after the synthetic gates passed. Original ARM64 ZIP 15706484884 (SHA-256 a0f065ed62581d6774e2e4a96d5e73a17e3f44aacac18bc4dae4c40d88f76165) shows observer 3087 and its CLONE_FILES threads 3090/3104 all have trace files. The oracle mistakenly compared an integer child ID with string trace-map keys. It also shows checked verifier closes on continuation TIDs 3099 and 3115, not the process leader. Normalize task IDs, require every shared-table trace, and require exactly one verifier close across its own shared-table tasks. Capture positional and vectored reads as well. Add positive shared-thread and continuation-close controls alongside strict negatives. Requalification required; no missing-trace exemption.

Accepted at 2bdd07c8d39b35cb97b42e959aa7fdf37342d54b (exact qualified tree 550441375031aa92d39ea35e4caaeb95f99067c6). 32 applicable workflows PASS, original archive audit #559 comment 7375744881: 28 normal cases, four real unlock/relock refusals, 624 raw traces, 40 inventories, 168 snapshot images. Next R1-C.3c.4b.2 physical Pack negatives; production DEFER.
