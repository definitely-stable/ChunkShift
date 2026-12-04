# R1-C.3c.4b.6c — bounded live Prepared ACK process cuts

Status: ACCEPTED / INTEGRATED_PACK_LIVE_ACK_CUTS_ONLY (#571).
Refs #10 #133 #144. #570 accepted at e36d5c9f4d4d36e19602955fbfb879b7c2e1c0a6.
Four cases per suite and hosted ext4 architecture (16 observations):
before Prepared append (A1/L1), after acknowledged Ledger append before
anchor temp creation (A1/L2), after installed/verified Anchor and closed
operation parent before model RETURN_ACK (A2/L2), after actual Session
return (A2/L2). Reuse original live positive controller; no preinstalled
history. Exact preparation success and original live writer inode before
any cut; unchanged Pack. Bounded actual controller and Ledger worker
inventories at park, one inherited lease, operation parent only in
ledger-ahead. Supervisor independently captures all member bytes before
pidfd SIGKILL of its own controller, observes ledger worker clean EOF exit
via subreaper, final contender acquired; exact parked-to-killed equality.
Fresh original canonical .prepare observer, two full actual verifiers,
strict previous FD lifetime and actual snapshot bytes. Expected pair and
verdict: exact Intent, UNANCHORED_EXTENSION/PAIR_NOT_EXACT, exact Prepared
review, exact Prepared review. Last two may be logically byte-identical
but only after-ACK has an observed successful Session return; no new
external durable ACK claim, no inferred ACK from observed bytes. No
reallocation, resume, adoption, rename or publication. Controller cut
uses pidfd/proc inventories and receipts, not complete controller syscall
replay; fresh observer traced. Synthetic transition counterexamples;
previous positive trace gate preserved. Exact-head CI and independent
original ZIP audit mandatory. No production changes, power-loss claim or
general recovery. Production DEFER.

Supervisor hardening: retain the original checked worker pidfd through
cleanup; never reopen a numeric PID after failure. Confirm parent/PGID
again before accepting the descriptor. Additional negative inventory
controls reject missing/aliased parent, extra FD and missing CLOEXEC.

## Initial exact-head failure correction

Head 9f22f9d2a19bda0b65428cd79de14633bf1c975b: cut run 47259939451
and prior positive run 47259939784 failed on both hosted architectures.
Four original ZIPs independently checked (320 manifest hashes/CRC, 64
stage file captures). Each first SHA-256 controller unexpectedly reached
A2/L2 and then failed `requested cut was not reached`; zero completed
cases. Cause: the preparation loop rebound `cut`, overwriting the selected
controller boundary even in the positive mode. Use distinct single-binding
`requested_cut=selected_cut(mode)` and `preparation_boundary`; reject unknown
suite/mode and invalid parent descriptor. Regression tests exercise all
mode selections and inspect actual main AST for rebinding, including on the
positive workflow. Preserve exact hook/ACK requirements, physical state,
lease and pidfd gates. Include original controller stderr in park failure.
Namespace instability x64 prior run cancelled separately; rerun all gates
on new exact head, no timeout increase or gate weakening. Production DEFER.

Accepted #571 at 2e0e63ed414181553f9089cf822400ffecda2c1f, qualified tree
09350d56b7433bf3aada540c78844d57ee2f144d; 44 applicable workflows PASS,
independent original audit and acceptance 7404232638. 16 cuts + 4 positive
reruns, four byte-identical before/after ACK pairs. Next finite adversarial
observation state space, model only. Production DEFER.
