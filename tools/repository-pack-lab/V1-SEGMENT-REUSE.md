# REPO-INDEX-006 · Retaining verified images within one view

Refs #145. Follow-up to the [first scale run](../../docs/research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md).
Use exactly the two pinned catalogs and segment files from its 100M synthetic
and 1M real cases. The new reader retains the direct A coordinates and
Fixed24. It changes no file or copy order.

## Hypothesis and rule

When the same ordered batch revisits more than one stable range, retaining
verified images in the spare part of a 64 MiB per-view limit should eliminate
repeat opens **if** all touched images fit. Compare the default one-image
stable cursor (single) with byte-bounded inactive LRU (spares). Charge one
maximum image per active layer first. A read view belongs to one generation
and one caller. Full admission and compaction continue using the single policy.

Require byte-exact results, no extra disk opens on either policy, ≤64 MiB
resident image bytes and ≤1 GiB worker peak RSS. Cold calls must open each
touched image once. In every fitting case require zero opens on calls 2–6
and at least 2× lower median repeat time for spares to recommend it for
bounded repeated windows. Predict cyclic eviction when three equal images
compete for two slots. Require opens no greater than single in this case
and report its timing independently. Keep single as default. Any mismatch
or resource failure rules out recommending the option.

## Inputs and audit

Python prepares 1,000 sorted distinct keys per workload, 750 hits and 250
misses. Each synthetic rank is selected by dividing `i × window count`
by 1,000, using the quotient to select a segment and the remainder × 500
as the ordinal within it. Every fourth rank receives the miss tag.
The real case uses object numbers 0 through 999 from the ceiling profile
and flips the last bit of every fourth hash before sorting. The independent
Python Pack v1 encoder reproduces both affected raw packs from scratch.

| Order | Workload | Index | Ranges | First policy |
|---:|---|---|---|---|
| 1 | near | 100M | 0, 1 | single |
| 2 | real | 1M | all four | spares |
| 3 | edges | 100M | 0, 199 | single |
| 4 | cycle | 100M | 0, 99, 199 | spares |

Each cell uses a fresh Linux x64 Release JIT process, tiering disabled.
Keep the same view through six calls. Record the first call separately
and retain all five repeats for the median. Call timing includes sorted
query validation, segment reads, integrity checks, position checks and
writing a preallocated result array. Hash the output afterwards in query
order, including key, presence byte and, for hits, the complete 76-byte
pack row and all physical fields except segment-local PackOrdinal. Verify
this witness, load counts and residency against Python on every call.
Report application reads separately from file-system cache state.
A different sink and repeated requests make absolute times unsuitable
for cross-run speed comparisons.

## Reproduce

Use the output directory from the [scale protocol](V1-SEGMENTS.md)
as `images`. The offline audit requires only the checkout.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
dest=$(mktemp -d)
python3.14 -B "$lab/v1_segment_reuse.py" "$dest/reuse" --images "$images"
python3.14 -B "$lab/v1_segment_reuse.py" "$dest/reuse" --audit
```

## Predeclared replay 003 after the rejected 002

[Run 002](../../docs/research/results/data/REPO-INDEX-006-20261231-002/results.json)
is retained and excluded from the timing decision. Its audit rejected two
decreases in Linux peak readings on the single-image cycle control. Reproduce
that rejection with the run's source or the legacy branch in the checker.
No sample from that run can establish an improvement.

For 003 preserve all raw memory observations and calculate a running maximum
over all observed RSS and peak RSS readings. Independently collect
`wait4` process exit peak RSS in KiB per child, convert it to bytes and
apply the unchanged 1 GiB gate to the larger of those two maxima. Require
consistent RSS within each observation and monotone fault counts.

The spare cache now bypasses insertion if the oldest victim is a later
range in the same level with a query still pending. On eviction pressure,
lower-bound the remaining sorted keys at that range's first key and compare
with its last key. The cycle control should keep its middle image and open
two of three ranges per repeat. Require that exact count, full answer
identity and the original budget and timing rules. This is a new revision
and comparison against single. It cannot isolate the effect of this change
against plain LRU. The execution order, catalog pins, queries and six calls
per worker stay fixed.
