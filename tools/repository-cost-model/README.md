# REPO-REMOTE-008 · request and response-body cost sensitivity

Refs #13, #148 and #146. This offline model reuses two previously retained
trials. It makes no requests and requires neither a service nor credentials.
It ingests the [REPO-REMOTE-004 TCP replay](../../docs/research/results/REPO-REMOTE-004-EVIDENCE-20270101-001.md)
and [REPO-REMOTE-006 provider capture](../../docs/research/results/REPO-REMOTE-006-EVIDENCE-20270101-001.md).
Use the original servers and command lines only to reproduce those inputs.

## Question and rules

Quantify the effect of selection, coalescing, repeated ref admission,
endpoint size and egress charges at constant logical demand. Require exact
source digests and the original independent audits. Require agreement
across orderings and both providers on integer counts for a given case.
An incomplete, modified or exploratory dataset invalidates the run.
Keep the throttle retry in the cold row. Never average distinct access
patterns. Do not rank providers or promote a policy on modelled prices.

Use USD and whole logical TiB (2^40 bytes) for reporting. Scale each
observed operation by `2^40 / logical output bytes` as a continuous rate.
This asks what repeated **independent operations of the same size** cost
per TiB. It cannot predict how a single much larger operation would group
its requests. For publication use the full G2 target file size as the
denominator, including its reused prefix. Count the complete active closure
and both ref GETs, including verified readback of already present objects.

| Illustrative budget | GET / million | PUT / million | Response body / decimal GB |
| --- | ---: | ---: | ---: |
| Egress charged | 0.40 | 5.00 | 0.09 |
| Egress included | 0.36 | 4.50 | 0 |

All prices are scenario inputs, **not quotes**. Every observed application
request is charged, including 412 and 503. Assume each signed GET or PUT
in the provider fixture produced one request. Count successful response
payload, including multipart framing and deliberate overfetch, plus metadata
when specified. Ignore non-data response bodies, internal retries before
a response, headers, TLS, uploads, stored bytes, compute, free tiers, billing
rounding, cache discounts and regional variation. No provider fee is inferred.

* TCP scenarios use local catalog metadata. The complete logical output
  includes repeated slices and cache or seed hits. Retain the single retry
  of the throttle case separately. Derive minimum and maximum body bytes,
  attempts and operation cost from matching rows across both orders.
* G1 cold combines the first pin, one validator probe and a full G1 file.
  A warm G1 repeats only a warm pin and that restore. G2 delta combines
  the new pin while G1 is held, the new pack probe and a full G2 restore.
  Warm G2 scenarios retain the validators, recharge the two mutable ref
  GETs and use the exact full or clipped output. Include separate restore
  rows on an already held G2 pin, without recharging its admission. These
  are compositions of measured phases, not additional executions.
* G2 commit is a separate scenario. Count all attempted immutable PUTs
  and the conditional ref PUT. Use the complete verified bytes plus two
  successful 128-byte ref responses. Exclude competing publication,
  probes and reads by other clients. The model never treats a 412 as
  authorization to reuse an immutable object.

Run from the root using CPython 3.14. A fresh capture must include the
checked-out revision, environment, protocol hash, input hashes and precise
per-operation counters. Run the tests separately. The printed JSON uses
exact rational arithmetic up to a single final rounding to six decimals.

```sh
python3.14 -B tools/repository-cost-model/costs.py
python3.14 -B -m unittest discover -s tools/repository-cost-model
```
