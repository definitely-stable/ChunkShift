# R1-C.3c.4a — integrated Pack / Ledger / Anchor observation model

Status: ACCEPTED / INTEGRATED_OBSERVATION_MODEL_ONLY (#558).
Refs #10 #133 #144. #557 accepted at e278891c911ab3c417ae61970f00c9c74aeb5a97; qualified tree 3906ae2eb1ee6c3722b100c35e935a959692e3e3.
31 applicable workflows PASS; independent original audit #557 comment 7365888958.

One independently supplied canonical candidate binding (transaction,
opaque PackId, physical SHA-256, length). Use the existing exact observed
pair classifier first; every other pair result blocks pack review. Never
pass the observed anchor as trusted_anchor or call recovery with
trusted_prefix=True. Reparse validated bounded ledger and reject conflicting
transaction or PackId ownership. Not an exhaustive repository inventory.

Model a fresh Pack read under the SAME stable exclusive observation
assumption, explicit positive ownership and a full RawPackReader verifier
receipt. Missing/unavailable/rejected/unverified are distinct. Bound the
lab byte input to 4 MiB and modeled receipt to 1024 frames, not a production
limit or buffering design. Rebind the receipt to exact physical bytes by
SHA-256, length, P0 header ID and suite; then compare all ledger binding
fields. Header and digest checks alone are not full verification; logical
hashes, CRC, index/footer/trailer, EOF and same-handle evidence remain
external modeled verifier obligations. Both HashSuite codes supported,
physical digest always SHA-256. No new persisted field or expected suite
in ledger format.

| Exact observed history | Pack absent | Matching verified owned Pack |
| --- | --- | --- |
| No matching intent | NO_INTENT_OBSERVED | UNREGISTERED_PACK |
| Intent | INTENT_PACK_ABSENT | INTENT_PACK_EXACT |
| Prepared | PREPARED_PACK_MISSING | PREPARED_PACK_EXACT_REVIEW |

Other pack observations or binding conflicts have distinct negative
diagnostics. Every result has authority NONE; no adoption, append, retry,
repair, deletion or publication. Exact bytes do not establish live ACK,
freshness, physical durability or absence of joint rollback. The model
does not qualify actual Pack verification or lease acquisition.
Synthetic modeled receipt fixtures deliberately are not valid Packs.
Existing R0 hosted Linux/Windows unittest discovery and applicable
regressions required. Next: physical integrated read-only observer using
actual RawPackReader both suites and same leased namespace, then native
fault boundaries; separate recovery and publication authority. Production DEFER.

Accepted at 192792679a289a37e25d7414699aeaf42ed1adf9; 23 applicable workflows PASS, original Linux and Windows model logs 66/66 each, review #558 comment 7368195471. Next R1-C.3c.4b.1 physical integrated Pack observation.
