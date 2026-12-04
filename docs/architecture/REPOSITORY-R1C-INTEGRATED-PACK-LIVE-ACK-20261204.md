# R1-C.3c.4b.6b — live ACK positive choreography

Status: ACCEPTED / INTEGRATED_PACK_LIVE_ACK_ONLY (#570).
Refs #10 #133 #144. #569 accepted at 954c8a24f8497b46db7b1a76ec68a09bb21812f0.
One normal positive per suite and hosted ext4 architecture (4 cases).
No preinstalled history: virgin namespace, actual LedgerWorker and Session
perform(0), perform(1), suite-bound actual source Pack. One controller
exclusive directory lease shared with ledger and preparation workers.
Lab-only leased preparation live-ack option pauses at actual exclusive
create and Prepared, requires explicit continue, never changes ordinary
SIGKILL cuts or production preparation. Bind owner to original live
write-only FD and physical inode at create; no writer/parent FD at
Prepared; require same candidate identity and full exact bytes. Actual
successful completion receipt and process exit before perform(2).
Capture physical virgin/bootstrap/intent/created/prepared-park/
prepared-return/ack/released stages, exact independently encoded history
and immutable Pack across ACK. Actual Session.history steps/ledger
receipts; blocked contenders at all held stages including worker exit,
acquired after checked controller lease close. Independent controller
root lease witness, archived raw descendant traces (not full preparation
OFD replay), actual stage-specific FD inventories and receipt checks.
Fresh canonical .prepare observer with previous strict lifecycle,
separate two complete verifiers and retained reread; exact review only.
No rename/copy/adoption, no production changes. Synthetic stage/receipt/
lease counterexamples. All previous exact-head gates and independent
original ZIP audit mandatory. Separate later live process cuts:
ledger-ahead / anchor-behind and count-2 before/after ACK; no assertion
that matching disk state alone proves return ACK or power-loss durability.
Production DEFER.

Accepted #570 at e36d5c9f4d4d36e19602955fbfb879b7c2e1c0a6, qualified tree
b172f9e8d373457bd2b3e022a785c7541e1513ce; 43 applicable workflows PASS,
original independent audit/final acceptance 7400109142. Next bounded live ACK cuts.
Production DEFER.
