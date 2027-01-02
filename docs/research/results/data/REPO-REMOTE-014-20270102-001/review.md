# REPO-REMOTE-014 · Independent replay of both captures

**Both records pass the functional screen. Defer changing the default.**

Use standard-library Python 3.10+ and the two original files. No Git,
.NET, nginx or network access is required for replay.

```sh
python3 -I -S -B check.py run-001.json run-002.json
python3 -I -S -B check.py --mutate run-001.json run-002.json
```

Both commands produced identical outputs on CPython 3.12.14 and 3.14.10.
`report.log` preserves all 24 observations. The first table reproduces
the previous audit. `negative.log` records 18 and 21 in-memory rejection
checks, including both new timing bounds and the 002 audit clock. The
semantic controls run after identifying each source file by SHA-256.
An unrelated capture fails the initial pin check.

## Provenance and accounting

* `REPO-REMOTE-014/RUN-20270102-001-da71e93-linux-x64`
  SHA-256 `867a44996af2b2221cf04b9acf8d326c03281b5b305441e0868a489ebebb1df0`.
* `REPO-REMOTE-014/RUN-20270102-002-eb7968f-linux-x64`
  SHA-256 `9fcaa36481ee29fe6e888a8dd0e742c03cc52d2018bddeb12d388ee6a1b6aeb6`.

For 002 the eight text inputs matched both commit `eb7968f` and the
local files. The five DLL hashes matched the local build and 001. Only
`SHAPED.md`, `shaped.py` and `shaped_audit.py` changed in the inventory.
No rebuild was needed. Offline replay checks the canonical SHA-256 of
the recorded 13-entry inventory per run, with sorted JSON keys and
compact separators. It cannot attest to the original build process.

Each run had 190 GETs over 16 connection pairs and 918 service quanta
covering 26,136,260 body bytes. The two records together cover 24 restored
files, 380 GETs and 52,272,520 body bytes. Both preserve the 009/002
fixture and nginx identity. The checker reconstructs each named ref, each
requested raw region, joined fillers and exact MIME bytes. The other
five metadata bodies are compared to writer pins. Validation of the
actual output files took place during capture. The retained digests
cannot replace the original bytes for arbitrary new verification.

The final 002 cell ended at 17.499764 s. The cleanup and source recheck
ended at 17.606402 s. Audit completed at 17.754711 s. UTC spanned
17.754729 s. The original 001 has a UTC end through audit and lacks
the later monotonic audit field. Neither captures time to persist JSON.

## Interpretation

Cold joined transfers had minimum scheduled service of 277.353 ms in each
trial. The relay interval spans first pack arrival to final body write.
The remainder of restore includes work before and after that interval.

| Run | Order | Relay ms | Excess service ms | Outside relay ms | Restore ms |
|---|---|---:|---:|---:|---:|
| 001 | Forward | 768.433 | 392.581 | 513.261 | 1,281.694 |
| 001 | Reverse | 378.949 | 48.524 | 294.888 | 673.837 |
| 002 | Forward | 393.888 | 55.468 | 252.330 | 646.218 |
| 002 | Reverse | 386.575 | 57.030 | 356.929 | 743.504 |

The joined cold relay spread fell from 389.484 ms to 7.313 ms.
In 002 the reverse-order restore still took 97.286 ms longer, driven
by 104.599 ms more outside the relay. The largest per-quantum excess
over the minimum dropped from 184.512 to 15.635 ms. Counts at or above
10 ms fell from 17 to 3. Both captures met the shared 8 MiB/s ceiling
and 20 ms GET delay. Excess time includes any delay between the start
of service and the pre-write timestamp beyond the mandatory wait.

Multipart had the shortest restore in seven of eight observed triples.
In the first cold 002 triple join took 646.2184 ms and multipart took
747.4735 ms. Joined reads delayed first verification most in all eight.
The longest wait was the first wait in 22 of 24 windows. It measures
first progress on distinct verified keys and excludes the final sink
and file check. The restore measurement includes private-file completion
and whole-file verification but excludes pinning and later lab readback.

The second capture was scheduled after local solution tests under the
revised protocol. The timings do not identify the cause of the variation
or prove that the host was idle. These are two short local screens, one
manifest window per restore, fixed process order and client-side cache
reuse. They do not measure real WAN or cloud behavior, endpoint support
outside this nginx fixture, tails under production load, cancellation or
durability. The verifier intentionally checks the observed ordering and
validator discovery on these two exact records. Other valid runs may
have different ordering under concurrency.
