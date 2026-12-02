# REPO-COMP-001 A2.4b — operation attribution accepted

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-017. OPERATION_ATTRIBUTION_ONLY. #544 merged 42ceb5a66863ac2f3c1f3a10c7db5e72bccf8fe7; exact head 54e68a329f37b09701cc4bef19edb8656c22056b, 22 applicable workflows PASS, Verify lab skipped. [Run 46817480741](https://github.com/definitely-stable/ChunkShift/actions/runs/46817480741), [original audit](https://github.com/definitely-stable/ChunkShift/pull/544#issuecomment-7336312965). Production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15574008556 | b2401fe63ec7e50c77f57edc346ae513e9890be2dd12a13f181f3b58d2f89b7c |
| Linux ARM64 | 15574317252 | bcf37c356a119fc0a61eed2d7f369568ebcce956eca22efa8f7f3f5c8973c888 |
| Windows x64 | 15574890193 | 923753b684195867dac4a4858bf70c56a7e67c07248fb8801342ab1b73a8db33 |

Independent SHA256/CRC, all 1602 ZIP entries/completion digests, 42 plan/geometry identities, 672 ordered receipts, 172032 random latency ticks, 8496 disjoint stage counters and exact call/byte geometry, 84 condition summaries and every ratio/fraction, all 12 retained actual control images independently parsed and synthetic source reconstructed; exact combined identity e3f3202775411f5a202c4bdf172ccbadf70089e34f6f3a6f911c75b54a6a780b. No off-runner real decode or independent BLAKE3.

Medians of 12 real per-pack median elapsed fractions in warmed measured random reader intervals:

| Host | Decode | CRC | Logical hash | Payload read | Lookup | P1/B1 first p95 | P1/B1 warmed p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux x64 | .5506 | .2790 | .1384 | .0155 | .0060 | .99901 | 1.00094 |
| ARM64 | .5749 | .2150 | .1434 | .0247 | .0089 | 1.00016 | .99944 |
| Windows | .5163 | .2760 | .1411 | .0374 | .0029 | 1.01512 | 1.00628 |

Separate median fractions not additive; elapsed not exclusive CPU; raw fallback not internally attributed. Aggregate perturbation small but individual variability retained. CRC is isolated opportunity despite decode dominance; symmetric hardware CRC pilot A2.4c, no default change or timing acceptance.
