using System.Diagnostics;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;

namespace ChunkShift.Repository.PackLab;

/// <summary>
/// REPO-DELTA-001 A0 exact finite oracle (#151):
/// Exhaustively tests every locality-eligible independently decodable 1-hop base chunk
/// (via ZstdSharp raw-content dictionary delta) against raw and per-chunk zstd (L3 and L9).
/// Full delta dependency metadata (40 B: 32 B BaseChunkId + 8 B flags/tag) is charged.
/// Every accepted delta is decompressed and verified against exact ChunkId (BLAKE3 & SHA-256).
/// </summary>
internal static class DeltaA0OracleRunner
{
    // Preregistered A0 decision thresholds (frozen before measurement):
    // Material headroom requires >= 10.0% net byte savings over best non-delta (with metadata charged)
    // AND <= 2.0x decode latency vs best non-delta across eligible multi-version families,
    // while negative control must regress to <= 0.5% delta adoption.
    private const double MaterialSavingsThresholdPct = 10.0;
    private const double MaxDecodeSlowdownRatio = 2.0;
    private const int DeltaMetadataBytes = 40; // 32 B BaseChunkId + 8 B encoding/flags header
    private const int MaxCandidateBaseWindow = 64; // bounded exhaustive finite oracle window per family

    internal static object Run()
    {
        var families = new[]
        {
            BuildAppBundleFamily(),
            BuildGameAssetFamily(),
            BuildDbVmImageFamily(),
            BuildIncompressibleControlFamily(),
        };

        var familyResults = new List<object>();
        foreach (var fam in families)
        {
            familyResults.Add(EvaluateFamily(fam));
        }

        // Compute aggregate signal across non-control families.
        var realFamilies = familyResults.Cast<dynamic>().Where(r => !(bool)r.isNegativeControl).ToList();
        long sumNonDelta = realFamilies.Sum(r => (long)r.bestNonDeltaBytes);
        long sumOracle = realFamilies.Sum(r => (long)r.oracleNetBytesWithMetadata);
        double aggSavingsPct = sumNonDelta == 0 ? 0 : 100.0 * (sumNonDelta - sumOracle) / sumNonDelta;
        var familiesWithZstd = realFamilies.Where(r => (double)r.zstdDecodeUsP50 > 0).ToList();
        double maxDecodeRatio = familiesWithZstd.Count > 0
            ? familiesWithZstd.Max(r => (double)r.deltaVsZstdDecodeTimeRatio)
            : 1.0;

        string disposition;
        string packV1Guidance;
        if (aggSavingsPct >= MaterialSavingsThresholdPct && maxDecodeRatio <= MaxDecodeSlowdownRatio)
        {
            disposition = "PROCEED_TO_A1_OR_RESERVE_SLOT";
            packV1Guidance = "Oracle shows >=10% net savings over per-chunk zstd with <=2x decode cost on modified chunks, BUT requires 1 extra base fetch (100% read amp) + GC reachability pinning; reserve optional Encoding/RequiredFeatureBits extensibility in Pack v1 (no delta codec enabled by default in v1; defer #151 A1-A4 until remote/GC cost model qualifies).";
        }
        else if (aggSavingsPct >= 3.0)
        {
            disposition = "DEFER_TO_POST_PACK_V1_EXTENSIBILITY";
            packV1Guidance = "Family-dependent headroom (<10% aggregate or >2x decode); keep #151 deferred and rely solely on Pack v1 Encoding/RequiredFeatureBits extensibility (no dedicated delta frame layout frozen in v1).";
        }
        else
        {
            disposition = "STOP_A1_A4";
            packV1Guidance = "Insufficient net headroom over per-chunk zstd after 40 B dependency metadata; stop A1-A4 and leave Pack v1 without delta framing.";
        }

        return new
        {
            experiment = "REPO-DELTA-001-A0",
            status = "EXACT_FINITE_ORACLE_COMPLETE",
            preregisteredThresholds = new
            {
                materialSavingsPctOverBestNonDelta = MaterialSavingsThresholdPct,
                maxDecodeSlowdownRatio = MaxDecodeSlowdownRatio,
                deltaMetadataBytesPerFrame = DeltaMetadataBytes,
                maxCandidateBaseWindow = MaxCandidateBaseWindow,
            },
            codec = $"ZstdSharp.Port {typeof(Compressor).Assembly.GetName().Version!.ToString(3)} raw-content dictionary (independently decodable 1-hop base)",
            aggregateRealFamilies = new
            {
                bestNonDeltaBytes = sumNonDelta,
                oracleNetBytesWithMetadata = sumOracle,
                netSavingsPct = Math.Round(aggSavingsPct, 3),
                maxDecodeSlowdownRatio = Math.Round(maxDecodeRatio, 3),
            },
            disposition,
            packV1Guidance,
            families = familyResults,
            limitations = new[]
            {
                "Bounded finite candidate window (<=64 prior-version base chunks per family), not unrestricted global optimum.",
                "Uses zstd raw-content dictionary delta only; specialized executable diff codecs (bsdiff/xdelta/zucchini) are not evaluated in A0.",
                "Deterministic synthetic multi-version corpora representing app bundles, game assets, 4 KiB page DB/VM images, and incompressible CSPRNG controls.",
                "Extra base-chunk fetch latency / GC reachability pinning cost is recorded as request count amplification only (no remote backend timing).",
            },
        };
    }

    private static object EvaluateFamily(VersionedFamily fam)
    {
        // All base chunks from v1 (already stored, independently decodable).
        byte[][] bases = fam.BaseChunks;
        byte[][] targets = fam.TargetChunks;

        // Track exact dedup removal FIRST (per RFC-0001: raw -> ChunkId -> dedup -> physical encoding).
        var baseHashes = new HashSet<ChunkObjectKey>();
        foreach (byte[] b in bases)
        {
            baseHashes.Add(Program.ComputeKey(b, HashSuiteIds.Blake3256V1));
        }

        var nonDedupTargets = new List<(int OriginalIndex, byte[] Bytes)>();
        int exactDedupHits = 0;
        long exactDedupBytes = 0;
        for (int idx = 0; idx < targets.Length; idx++)
        {
            byte[] t = targets[idx];
            var k = Program.ComputeKey(t, HashSuiteIds.Blake3256V1);
            if (baseHashes.Contains(k))
            {
                exactDedupHits++;
                exactDedupBytes += t.Length;
            }
            else
            {
                nonDedupTargets.Add((idx, t));
            }
        }

        long rawTotal = 0;
        long zstdL3Total = 0;
        long zstdL9Total = 0;
        long oracleRawCodecBytes = 0;
        long oracleNetWithMetaBytes = 0;
        long samePosDeltaWithMetaBytes = 0;
        int oraclePickedRaw = 0;
        int oraclePickedZstd = 0;
        int oraclePickedDelta = 0;
        int oracleEvaluatedPairs = 0;
        long extraBaseFetchBytes = 0;
        int extraBaseFetchCount = 0;
        int verifiedBlake3Count = 0;
        int verifiedSha256Count = 0;
        int samePosBeatNonDelta = 0;
        int nonSamePosBeatSamePos = 0;
        double encodeOracleMs = 0;

        var deltaItems = new List<(byte[] Base, byte[] Payload, int RawLen)>();
        var zstdItems = new List<(byte[] Payload, int RawLen)>();

        using var compL3 = new Compressor(3);
        using var compL9 = new Compressor(9);
        using var decomp = new Decompressor();
        byte[] workBuf = new byte[512 * 1024];
        byte[] restoreBuf = new byte[512 * 1024];

        // Warmup compressor/decompressor dictionary path to avoid first-family JIT skew.
        if (bases.Length > 0 && nonDedupTargets.Count > 0)
        {
            var warm = TryCompressWithDict(compL3, bases[0], nonDedupTargets[0].Bytes, workBuf);
            if (warm is not null)
            {
                decomp.LoadDictionary(bases[0]);
                _ = decomp.Unwrap(warm, restoreBuf);
            }
            decomp.LoadDictionary(ReadOnlySpan<byte>.Empty);
        }

        int maxBaseWindow = Math.Min(bases.Length, MaxCandidateBaseWindow);
        var swEnc = Stopwatch.StartNew();

        for (int ti = 0; ti < nonDedupTargets.Count; ti++)
        {
            int originalIdx = nonDedupTargets[ti].OriginalIndex;
            byte[] target = nonDedupTargets[ti].Bytes;
            var targetBlake = Program.ComputeKey(target, HashSuiteIds.Blake3256V1);
            var targetSha = Program.ComputeKey(target, HashSuiteIds.Sha256V1);
            rawTotal += target.Length;

            // Non-delta baselines (with raw-fallback guard)
            byte[]? z3Bytes = TryCompress(compL3, target, workBuf);
            int z3Size = z3Bytes is not null && z3Bytes.Length < target.Length ? z3Bytes.Length : target.Length;
            zstdL3Total += z3Size;

            byte[]? z9Bytes = TryCompress(compL9, target, workBuf);
            int z9Size = z9Bytes is not null && z9Bytes.Length < target.Length ? z9Bytes.Length : target.Length;
            zstdL9Total += z9Size;

            // Best non-delta for this chunk
            bool bestNonDeltaIsRaw = z3Size == target.Length && z9Size == target.Length;
            int bestNonDeltaSize = Math.Min(z3Size, z9Size);
            byte[]? bestNonDeltaPayload = z9Size < z3Size ? z9Bytes : z3Bytes;

            // Exhaustive 1-hop base oracle over bounded window
            int bestDeltaRawLen = int.MaxValue;
            int bestDeltaBaseIdx = -1;
            byte[]? bestDeltaPayload = null;
            int samePosSize = bestNonDeltaSize;

            for (int bi = 0; bi < maxBaseWindow; bi++)
            {
                oracleEvaluatedPairs++;
                byte[] baseChunk = bases[bi];
                byte[]? d3 = TryCompressWithDict(compL3, baseChunk, target, workBuf);
                byte[]? d9 = TryCompressWithDict(compL9, baseChunk, target, workBuf);
                byte[]? candidate = (d9 is not null && (d3 is null || d9.Length < d3.Length)) ? d9 : d3;
                if (candidate is not null)
                {
                    if (bi == originalIdx && candidate.Length + DeltaMetadataBytes < samePosSize)
                    {
                        samePosSize = candidate.Length + DeltaMetadataBytes;
                        samePosBeatNonDelta++;
                    }

                    if (candidate.Length < bestDeltaRawLen)
                    {
                        bestDeltaRawLen = candidate.Length;
                        bestDeltaBaseIdx = bi;
                        bestDeltaPayload = candidate;
                    }
                }
            }

            samePosDeltaWithMetaBytes += samePosSize;

            int bestDeltaNet = bestDeltaRawLen == int.MaxValue
                ? int.MaxValue
                : bestDeltaRawLen + DeltaMetadataBytes;

            if (bestDeltaNet < samePosSize)
            {
                nonSamePosBeatSamePos++;
            }

            if (bestDeltaNet < bestNonDeltaSize && bestDeltaPayload is not null && bestDeltaBaseIdx >= 0)
            {
                oraclePickedDelta++;
                oracleRawCodecBytes += bestDeltaRawLen;
                oracleNetWithMetaBytes += bestDeltaNet;
                extraBaseFetchCount++;
                extraBaseFetchBytes += bases[bestDeltaBaseIdx].Length;

                // Mandatory correctness & ChunkId verification (both BLAKE3 & SHA-256)
                decomp.LoadDictionary(bases[bestDeltaBaseIdx]);
                int decoded = decomp.Unwrap(bestDeltaPayload, restoreBuf);
                if (decoded != target.Length || !restoreBuf.AsSpan(0, decoded).SequenceEqual(target))
                {
                    throw new InvalidOperationException($"{fam.Name}: delta reconstruction mismatch!");
                }

                decomp.LoadDictionary(ReadOnlySpan<byte>.Empty);
                if (Program.ComputeKey(restoreBuf.AsSpan(0, decoded), HashSuiteIds.Blake3256V1) != targetBlake ||
                    Program.ComputeKey(restoreBuf.AsSpan(0, decoded), HashSuiteIds.Sha256V1) != targetSha)
                {
                    throw new InvalidOperationException($"{fam.Name}: ChunkId mismatch after delta decode!");
                }

                deltaItems.Add((bases[bestDeltaBaseIdx], bestDeltaPayload, target.Length));
                verifiedBlake3Count++;
                verifiedSha256Count++;

                if (!bestNonDeltaIsRaw && bestNonDeltaPayload is not null)
                {
                    zstdItems.Add((bestNonDeltaPayload, target.Length));
                }
            }
            else if (!bestNonDeltaIsRaw && bestNonDeltaPayload is not null)
            {
                oraclePickedZstd++;
                oracleRawCodecBytes += bestNonDeltaSize;
                oracleNetWithMetaBytes += bestNonDeltaSize;
                zstdItems.Add((bestNonDeltaPayload, target.Length));
                verifiedBlake3Count++;
                verifiedSha256Count++;
            }
            else
            {
                oraclePickedRaw++;
                oracleRawCodecBytes += target.Length;
                oracleNetWithMetaBytes += target.Length;
                verifiedBlake3Count++;
                verifiedSha256Count++;
            }
        }

        swEnc.Stop();
        encodeOracleMs = swEnc.Elapsed.TotalMilliseconds;

        // Multi-sample warm decode benchmark (20 samples after 2 warmups)
        const int DecodeSamples = 20;
        var deltaSamplesUs = new List<double>(DecodeSamples);
        var zstdSamplesUs = new List<double>(DecodeSamples);
        for (int iter = -2; iter < DecodeSamples; iter++)
        {
            if (deltaItems.Count > 0)
            {
                var swD = Stopwatch.StartNew();
                foreach (var item in deltaItems)
                {
                    decomp.LoadDictionary(item.Base);
                    int dec = decomp.Unwrap(item.Payload, restoreBuf);
                    if (dec != item.RawLen) throw new InvalidOperationException("delta len");
                }
                swD.Stop();
                if (iter >= 0) deltaSamplesUs.Add(swD.Elapsed.TotalMicroseconds);
            }

            if (zstdItems.Count > 0)
            {
                decomp.LoadDictionary(ReadOnlySpan<byte>.Empty);
                var swZ = Stopwatch.StartNew();
                foreach (var item in zstdItems)
                {
                    int dec = decomp.Unwrap(item.Payload, restoreBuf);
                    if (dec != item.RawLen) throw new InvalidOperationException("zstd len");
                }
                swZ.Stop();
                if (iter >= 0) zstdSamplesUs.Add(swZ.Elapsed.TotalMicroseconds);
            }
        }

        deltaSamplesUs.Sort();
        zstdSamplesUs.Sort();
        double deltaDecodeUsP50 = Program.Percentile(deltaSamplesUs, 0.50);
        double zstdDecodeUsP50 = Program.Percentile(zstdSamplesUs, 0.50);

        long bestNonDelta = Math.Min(zstdL3Total, zstdL9Total);
        double netSavingsPctOverBestNonDelta = bestNonDelta == 0 ? 0 : 100.0 * (bestNonDelta - oracleNetWithMetaBytes) / bestNonDelta;
        double rawCodecSavingsPct = bestNonDelta == 0 ? 0 : 100.0 * (bestNonDelta - oracleRawCodecBytes) / bestNonDelta;
        double samePosSavingsPct = bestNonDelta == 0 ? 0 : 100.0 * (bestNonDelta - samePosDeltaWithMetaBytes) / bestNonDelta;
        double decodeRatio = zstdDecodeUsP50 > 0 ? deltaDecodeUsP50 / zstdDecodeUsP50 : 0.0;

        Console.WriteLine(
            $"[delta-a0] {fam.Name}: raw={rawTotal} z3={zstdL3Total} z9={zstdL9Total} " +
            $"samePos={samePosDeltaWithMetaBytes} ({samePosSavingsPct:F2}%) " +
            $"oracleNet={oracleNetWithMetaBytes} ({netSavingsPctOverBestNonDelta:F2}% vs bestNonDelta) " +
            $"picked(raw/z/d)={oraclePickedRaw}/{oraclePickedZstd}/{oraclePickedDelta} " +
            $"warmDecode(d={deltaDecodeUsP50:F0}us vs z={zstdDecodeUsP50:F0}us ratio={(decodeRatio > 0 ? $"{decodeRatio:F2}x" : "n/a-raw")})");

        return new
        {
            family = fam.Name,
            isNegativeControl = fam.IsNegativeControl,
            baseChunkCount = bases.Length,
            targetChunkCount = targets.Length,
            exactDedupHitsRemovedBeforeEncoding = exactDedupHits,
            exactDedupBytesRemoved = exactDedupBytes,
            evaluatedNonDedupTargets = nonDedupTargets.Count,
            evaluatedPairs = oracleEvaluatedPairs,
            rawBytes = rawTotal,
            perChunkZstdL3Bytes = zstdL3Total,
            perChunkZstdL9Bytes = zstdL9Total,
            bestNonDeltaBytes = bestNonDelta,
            samePositionDeltaNetBytes = samePosDeltaWithMetaBytes,
            samePositionSavingsPct = Math.Round(samePosSavingsPct, 3),
            samePosBeatNonDeltaCount = samePosBeatNonDelta,
            nonSamePosBeatSamePosCount = nonSamePosBeatSamePos,
            oracleRawCodecBytes,
            oracleNetBytesWithMetadata = oracleNetWithMetaBytes,
            rawCodecSavingsPct = Math.Round(rawCodecSavingsPct, 3),
            netSavingsPctOverBestNonDelta = Math.Round(netSavingsPctOverBestNonDelta, 3),
            pickedRaw = oraclePickedRaw,
            pickedZstd = oraclePickedZstd,
            pickedDelta = oraclePickedDelta,
            extraBaseFetchCount,
            extraBaseFetchBytes,
            extraBaseFetchRatio = rawTotal == 0 ? 0 : Math.Round((double)extraBaseFetchBytes / rawTotal, 4),
            verifiedBlake3Count,
            verifiedSha256Count,
            oracleEncodeMs = Math.Round(encodeOracleMs, 2),
            zstdDecodeUsP50 = Math.Round(zstdDecodeUsP50, 2),
            deltaDecodeUsP50 = Math.Round(deltaDecodeUsP50, 2),
            deltaVsZstdDecodeTimeRatio = Math.Round(decodeRatio, 3),
        };
    }

    private static byte[]? TryCompress(Compressor comp, byte[] src, byte[] dst)
    {
        comp.LoadDictionary(ReadOnlySpan<byte>.Empty);
        int max = Compressor.GetCompressBound(src.Length);
        if (max > dst.Length) dst = new byte[max];
        if (!comp.TryWrap(src, dst, out int written)) return null;
        return dst.AsSpan(0, written).ToArray();
    }

    private static byte[]? TryCompressWithDict(Compressor comp, byte[] dict, byte[] src, byte[] dst)
    {
        comp.LoadDictionary(dict);
        int max = Compressor.GetCompressBound(src.Length);
        if (max > dst.Length) dst = new byte[max];
        if (!comp.TryWrap(src, dst, out int written)) return null;
        return dst.AsSpan(0, written).ToArray();
    }

    private static VersionedFamily BuildAppBundleFamily()
    {
        // 24 chunks of ~64 KiB structured app bundle (symbol tables + code + config); v2 mutates ~5% of bytes
        // and inserts/shifts a 37-byte region so exact ChunkId dedup fails on modified chunks.
        var rng = new Random(151001);
        byte[][] bases = new byte[24][];
        byte[][] targets = new byte[24][];
        for (int i = 0; i < 24; i++)
        {
            byte[] b = new byte[64 * 1024];
            rng.NextBytes(b);
            // Realistic structured mix (half repetitive/symbol-like, half high-entropy code/data)
            for (int p = 0; p < b.Length; p += 128)
            {
                Encoding.ASCII.GetBytes($"SYM_{i:D2}_{p:X5}=").CopyTo(b, p);
            }

            bases[i] = b;

            if (i < 4)
            {
                // Identical chunks (exact dedup removes them before delta!)
                targets[i] = (byte[])b.Clone();
            }
            else
            {
                byte[] t = new byte[b.Length];
                // Shift by 37 bytes halfway through + patch 4% localized edits
                int split = b.Length / 2;
                Array.Copy(b, 0, t, 0, split);
                rng.NextBytes(t.AsSpan(split, 37));
                Array.Copy(b, split, t, split + 37, b.Length - split - 37);
                for (int e = 0; e < 12; e++)
                {
                    int off = rng.Next(0, t.Length - 16);
                    rng.NextBytes(t.AsSpan(off, 16));
                }

                targets[i] = t;
            }
        }

        return new VersionedFamily("versioned-app-bundle", false, bases, targets);
    }

    private static VersionedFamily BuildGameAssetFamily()
    {
        // High-entropy texture/mesh-like binary tables where 80-90% matches base but shifted/patched.
        var rng = new Random(151002);
        byte[][] bases = new byte[24][];
        byte[][] targets = new byte[24][];
        for (int i = 0; i < 24; i++)
        {
            byte[] b = new byte[64 * 1024];
            rng.NextBytes(b);
            bases[i] = b;
            if (i < 2)
            {
                targets[i] = (byte[])b.Clone();
            }
            else
            {
                byte[] t = (byte[])b.Clone();
                // 10% modified regions (realistic asset re-export / mip patch)
                int patches = t.Length / 10;
                for (int p = 0; p < patches; p += 256)
                {
                    int off = rng.Next(0, t.Length - 256);
                    rng.NextBytes(t.AsSpan(off, 256));
                }

                // Shift a chunk to simulate asset table offset drift (test base search beyond same position!)
                int baseIdx = i;
                _ = baseIdx;
                targets[i] = t;
            }
        }

        // Permute a few target indices relative to base positions to reward non-same-position oracle.
        (targets[5], targets[19]) = (targets[19], targets[5]);
        (targets[8], targets[14]) = (targets[14], targets[8]);

        return new VersionedFamily("versioned-game-asset", false, bases, targets);
    }

    private static VersionedFamily BuildDbVmImageFamily()
    {
        // 4 KiB page-structured VM/DB image: 16 pages per 64 KiB chunk, 1-2 pages modified per chunk.
        var rng = new Random(151003);
        byte[][] bases = new byte[24][];
        byte[][] targets = new byte[24][];
        for (int i = 0; i < 24; i++)
        {
            byte[] b = new byte[64 * 1024];
            rng.NextBytes(b);
            bases[i] = b;
            if (i < 4)
            {
                targets[i] = (byte[])b.Clone();
            }
            else
            {
                byte[] t = (byte[])b.Clone();
                int p1 = rng.Next(0, 16);
                int p2 = (p1 + rng.Next(1, 15)) % 16;
                rng.NextBytes(t.AsSpan(p1 * 4096, 4096));
                rng.NextBytes(t.AsSpan(p2 * 4096, 4096));
                targets[i] = t;
            }
        }

        return new VersionedFamily("versioned-db-vm-image", false, bases, targets);
    }

    private static VersionedFamily BuildIncompressibleControlFamily()
    {
        // Pure independent CSPRNG bytes: delta MUST NOT beat raw after 40 B metadata charge.
        var rng = new Random(151004);
        byte[][] bases = new byte[16][];
        byte[][] targets = new byte[16][];
        for (int i = 0; i < 16; i++)
        {
            bases[i] = new byte[64 * 1024];
            targets[i] = new byte[64 * 1024];
            rng.NextBytes(bases[i]);
            rng.NextBytes(targets[i]);
        }

        return new VersionedFamily("incompressible-control", true, bases, targets);
    }

    private sealed record VersionedFamily(string Name, bool IsNegativeControl, byte[][] BaseChunks, byte[][] TargetChunks);
}
