# R1-C.3c.6c.2 — independent live host checkpoint provider

Status: ACCEPTED (#579) / LIVE_HOST_CHECKPOINT_PROVIDER_ONLY.
Refs #10 #133 #139 #144. #578 accepted at fc64fd6975b745d06fd96a533fc3b47ac05daf61.
RFC-0001 §12.1, §12.6, §12.9. Production DEFER.

## Trust boundary

#578 bridges actual ext4 snapshots to the #576 proposal using a static lab
checkpoint. Now exercise an actual separate host process that owns a live
checkpoint independently of the observer. The host owner provisions known
trusted history, identity, candidate binding, suite and an epoch. No source
reads observed Repository files. The host is trusted and the private pipes
are provisioned out of band; neither a nonce, a SHA-256 chain nor an OS PID
authenticates a malicious host. The owner must genuinely know the current
history; this experiment does not decide how to obtain it in production.

A fresh spawned process owns one bounded history (at most eight frames),
a live epoch, and a monotonic in-memory generation starting at one. Only
the supervisor's separate control channel can advance it via exact expected
generation CAS and a strictly extending, valid history. No rollback,
same-history update, conflicting CAS or mutation over the read channel.
The provider is not persisted Repository truth and introduces no format.

Reader pins expected Repository/Ledger/candidate/suite, host epoch and
independently supplied generation floor. Canonical bounded messages carry
fresh random challenges. Reject replay, epoch change, malformed responses,
binding mismatch, generation below floor/regression, equivocation at equal
generation, or advanced generation with no increased history count.
Each session uses at most three fresh reads. Challenges protect only
against mismatched/replayed replies on the trusted channel; a malicious
source could lie. No automatic reconnect or fallback.

## Advisory session

One read before issuing a #576 proposal, one before consuming and one
after consuming internally. All versions must match exactly, with equal
checkpoint and epoch/generation. The final successful read is the receipt
freshness linearization point, not a guarantee after return; no atomicity
with future filesystem mutation. Any invalid or unavailable response
burns the session. No retry, refresh, reissue or copy of lifecycle.
The inner #576 model's lease/revision/ordinal assumptions remain in force;
this slice does not yet compose the live source with #578's native lease.
Even successful review authority NONE, ACK UNKNOWN.

## Frozen hosted matrix

Six accepted review seeds (two hash suites x three scopes), 15 scenarios
per seed, 90 rows per platform. Exact, read-only mutation refusal and
invalid host CAS refusal validate (18). Older/newer history, foreign
repository, wrong suite, below-floor and unavailable initial host refuse
issue. Actual host advance or stop before consume/final read, replayed
first reply (explicit injection), and actual replacement process with a
different epoch refuse final validation. 54 issued, 18 validated,
174 reader requests, 96 spawned hosts, 90 replay and 90 reissue refusals.
Every process is supervisor-owned and joined; no persistent service.
Unit gates separately mutate protocol fields and watermark behavior and
check strict host CAS, copy/reinitialization and bounded parsing.

Hosted Linux x64/ARM64 and Windows. Exact-head cases.jsonl deterministic
across hosts; transcripts.jsonl retain actual requests/replies, challenge,
epochs, host PID/parent, initial known history, control advances/stops,
errors and explicit replay injection. Transcripts differ across hosts.
Archive exact inventory and hashes. Accept only with successful all
applicable exact-head CI and independent audit of original three archives,
including transcript reparse, independent ledger chain, monotonic CAS,
challenge/epoch, stage outcome, process exits, full case inventory,
normalized cross-host equality and negative controls. Previous gates
remain unchanged. No independent physical crash replay or durable source.

## Next gate

Integrate live host source and native continuous lease in one physical
observation lifetime; qualify change/fencing and actual source failure
cuts. A durable independent source (including restart, authentication,
rollback domain and monotonic floor) is still unqualified. If no such
source is supplied, production automatic recovery remains unavailable.
No production executor, append, adoption, deletion, publication or ACK.

Accepted at 715f13be69a048627ddb3b8e50da040e46e2ff90; 43 applicable workflows and [independent original transcript audit](https://github.com/definitely-stable/ChunkShift/pull/579#issuecomment-7437596329) PASS. Production DEFER.
