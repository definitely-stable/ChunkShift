# Independent review of REPO-REMOTE-014 run 001

**The retained run passes the functional checks. Defer any default
change.** Reviewed `da71e93c6bd9fda4d0c2e93785f21cf836da1dc2` against
`a569b3c`. No build, network operation or benchmark. The verifier uses
only the standard library and takes the original capture as its argument.

```sh
python3 -I -S -B check.py /path/to/run-001.json
```

Run `REPO-REMOTE-014/RUN-20270102-001-da71e93-linux-x64`. Original SHA-256
`867a44996af2b2221cf04b9acf8d326c03281b5b305441e0868a489ebebb1df0`.
The script is specific to this capture. In particular nginx order happened
to agree with relay arrival order, and every parallel first pair preceded
validator discovery. Other legitimate captures may differ. The final pin
protects the entire record. Sixteen negative controls exercised the semantic
audit before the final file hash check (see `negative.log`). Python 3.12.14
and 3.14.10 both replayed the retained data.

## Reconciliation

The eight lab inputs matched the commit. The five DLL hashes matched the
local build at review. This separate source check needs the original files.
The offline script uses the retained artifact pin. The frame lengths,
physical size and nginx binary identity agreed with the 009/002 record.

* All 190 GETs reconciled with nginx, including 54 metadata GETs (38,436 B)
  and 136 pack GETs (26,097,824 B). Across 16 paired connections all 918
  FIFO charges sum to 26,136,260 body B. The per-pass peaks were 2, 1, 2.
  Cold downloads cost 6,150 B, warm ref checks 256 B. Each new binding
  rediscovers the validator, even with warm connections. All 116 conditional
  requests used the observed pack tag. The other 20 pack GETs comprise
  four single discoveries for joined reads and eight first pairs.
* Regenerated the 128-byte named ref, 2,097,229 logical bytes, each of 29
  frame locations, numbered 8,192-byte fillers, and all 16 multipart bodies
  including boundaries. Twelve file digests and client checks match,
  totaling 25,166,748 restored bytes. Each joined transfer adds 229,376 B
  (+10.937%). Multipart adds 3,393 B (+0.162%). Its `Fetched` count excludes
  MIME while `received` includes it.
* The remaining five metadata object digests match writer pins. Their
  original bytes cannot be reconstructed from these observations. The
  application verified the selected frames and the complete restored
  file. The joined gaps were checked offline. This study did not verify
  the whole pack, the unused final filler or byte-level integrity of every
  metadata object independently of capture. Tag equality is a consistency
  check within this run. The remote trust anchor came from outside HTTP.

## Time interpretation

`report.log` has all 12 observations in launch order. Ratios below are
max / min across two clients in the same mode and phase. There is no
statistical generalization.

| Mode | Phase | First key, ms | First ratio | Restore, ms | Restore ratio |
|---|---|---:|---:|---:|---:|
| singles | cold | 120.183–270.970 | 2.255 | 762.743–1153.553 | 1.512 |
| singles | warm | 58.263–172.932 | 2.968 | 773.349–831.277 | 1.075 |
| join | cold | 490.521–974.235 | 1.986 | 673.837–1281.694 | 1.902 |
| join | warm | 418.591–461.288 | 1.102 | 441.234–610.664 | 1.384 |
| multipart | cold | 247.920–371.407 | 1.498 | 615.982–700.776 | 1.138 |
| multipart | warm | 160.208–174.193 | 1.087 | 365.738–406.421 | 1.111 |

Multipart had the shortest observed restore in each direction and phase.
Joined reads always delayed first verification most. Singles won the
first-key comparison in both warm trials. Singles vs multipart reversed
between cold trials. The initial interval was longest in 11 of 12 windows.
Final warm singles took 58.263 ms to the first key and 78.403 ms for
the longest wait. These measurements do not identify the first file byte.

**Relay decomposition.** From first pack GET arrival to last call to
write, the interval equals time to first service start + required service
+ excess time between service start and write + previous write-to-drain
times + gaps from prior drain to next service start. The last drain may
finish after client delivery. `outside` subtracts this relay interval
from the client restore duration. Neither component is a CPU measurement.

Cold joined transfers had relay durations of 768.433 and 378.949 ms for
the same mandatory service of 277.353 ms. Excess service was 392.581 and
48.524 ms. Two adjacent charges alone (cell 1, charge indices 25 and 26,
GET 7) added 184.512 and 80.611 ms exceeding their scheduled minima.
Of the 607.857 ms restore spread, 389.484 ms fell in the relay and
218.373 ms outside it. Across all requests, actual pre-forward delay was
20.127–58.931 ms and pack body rate over the recorded relay intervals
was 2.484–5.908 MiB/s. The configured 8 MiB/s is a ceiling. Timer,
scheduler, buffering, concurrent host load and runtime effects cannot
be separated here. No sample should be dropped or numerically corrected.

**Client code.** At the stated revision, `Program.cs:89–105` excludes
metadata pinning and the later lab readback from `restoreTicks`.
`RemoteMetadataPin.cs:41–73` and `ManifestRestore.cs:42–60` include
manifest setup, private-file restore, flush, whole-file verification and
install. In `VerifiedRangeReader.cs:213–227,238–266,274–319` the initial
clock includes the window plan. Complete job buffers arrive before
individual verification. `VerifiedPackSession.cs:22–31` checks both
stored CRC and the logical hash of these Raw frames. The sampling lock
records new keys before positional writes. Duplicate verifications cannot
reset the interval. `ManifestRestore.cs:93–106` keeps the first window's
initial wait and maximum across windows. The single-window sample has
no retries, seeds, alternate placement, compression or cross-window gaps.
The default watchdog starts after window construction and uses one minute.
The client cancellation token covers both restores and has a 30 s limit.
No timeout behavior was exercised.

## Audit hardening opportunities

These concern replay acceptance at `da71e93`. The actual capture also
passes the stronger bounds.

1. `shaped_audit.py:110–114` permits a first key after the first slice.
   Require at least one complete pack response because all three jobs
   receive the full body before verifying. For cold join in cell 1, a
   synthetic 50 ms first and longest wait clears the 25.410 ms first-slice
   minimum but violates the 768.433 ms earliest whole-body release.
2. `shaped_audit.py:115–117` allows the final ref GET delay to count
   toward the restore envelope. Subtract the last ref body write from
   the next pass arrival or cell end. In cell 1 a synthetic 1455 ms
   restore lies below 1467.080 ms but above the tighter 1443.136 ms.
3. `shaped.py:188–205` bounds collection at 90 s and records elapsed
   time before its own audit and JSON write. `shaped_audit.py:158–160,188`
   only bounds that counter at 100 s and checks UTC ordering. Also bound
   final cell end at 90 s and retain a consistent explicit end for the
   100 s budget. This capture had 19.645377 s to the elapsed sample and
   19.749145 s UTC through audit. Neither proves time to durable JSON.
   The longest entire client cell was 4.168157 s.
4. `shaped_audit.py:123–133` checks source hash syntax and required
   basenames. Pin the original file and check source and executable hashes
   separately, as done here. Preserve the test and rejected records.

No production data-integrity regression was found in the reviewed diff.
This is one unmodified local static origin, no CDN, remote provider,
provider billing, WAN transport, durability or policy qualification.
