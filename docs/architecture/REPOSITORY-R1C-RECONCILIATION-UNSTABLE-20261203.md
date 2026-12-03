# R1-C.3c.3b.5 — unstable physical snapshots

Status: ACCEPTED / UNSTABLE_OBSERVATION_ONLY (#556).
Refs #10 #133 #144. #555 accepted at 5d91a9f49ba842e49f25ed1adcf1ccaa7d2f3ca4; qualified tree 56d3befc8e956e9fb021bb7ee3a5198625140116.
29 applicable workflows PASS; independent original audit #555 comment 7364599635.

Controlled ext4 process-only test on hosted Linux x64 and ARM64. Start
with exact count-1 pair; park the accepted observer after both first
reads/EOF/close. Test supervisor intentionally violates the cooperative
namespace lease contract in a private disposable fixture, never a legal
concurrent writer. Control unchanged; three negatives: same-inode anchor
content change (checksum-valid tip conflict), identical bytes with new
anchor inode (replacement allocated before rename), and jointly valid
count-1 to count-2 pair with same inodes. Both reads complete successfully.
Exact byte traces, same observer PID/lease, exact checkpoint/release pipe
handshake, blocked contenders before and after mutation, checked close,
no third snapshot, no result or exported image on any unstable case.
Capture original, deliberately changed and after-observer bytes and
metadata; after must equal changed, not original. Full namespace and
inode transition checks, final acquired contender, no orphan. No recovery
or repair. Scope excludes namespace-name changes, ABA and arbitrary
malicious writers; not proof of adversarial concurrency or freshness.
All existing workflows retained; shared witness default unchanged.
Exact-head CI and independent original ZIP audit required. Production DEFER.

Accepted at 0e71275d7484143081e22d1838523249862068d6; 30 applicable workflows PASS; original audit #556 comment 7364915145. Next R1-C.3c.3b.6 namespace membership instability.
