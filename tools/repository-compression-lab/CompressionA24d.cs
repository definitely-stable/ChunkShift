using System.Buffers.Binary;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

// REPO-COMP-001 A2.4d: Decoder cost, zstd level, and granularity matrix vs accelerated raw (C0H).
// Multi-sample counterbalanced runs, both BLAKE3 and SHA-256, calibration + holdout corpora,
// copy-through vs decode+re-encode repack, raw-fallback guard sweep, and stage attribution.
internal static class CompressionA24d
{
    private const int RandomRequests = 256;
    private const int MeasuredBlocks = 5;
    private static readonly int[] GuardThresholdsBps = [0, 200, 500, 1000];
    private static readonly int[] RepackLivePercents = [100, 75, 50];

    private sealed record VariantSpec(string Name, bool IsRaw, int GroupBoundBytes, int MaxChunksPerGroup, int Level);

    private static readonly VariantSpec[] Variants =
    [
        new("C0H", true, 262144, 1, 0),
        new("Z1-L1", false, 262144, 1, 1),
        new("Z1-L3", false, 262144, 1, 3),
        new("Z1-L6", false, 262144, 1, 6),
        new("Z1-L9", false, 262144, 1, 9),
        new("G-C4-L3", false, 1048576, 4, 3),
        new("G-C16-L3", false, 4194304, 16, 3),
        new("G-256K-L1", false, 262144, 0, 1),
        new("G-256K-L3", false, 262144, 0, 3),
        new("G-1M-L3", false, 1048576, 0, 3),
    ];

    private static readonly JsonSerializerOptions JsonOpts = new() { WriteIndented = true };

    private static int[] BuildRandomSchedule(int chunkCount, int seedValue)
    {
        int[] order = new int[RandomRequests];
        Span<byte> seed = stackalloc byte[8];
        Span<byte> digest = stackalloc byte[32];
        BinaryPrimitives.WriteInt32LittleEndian(seed, seedValue);
        for (int i = 0; i < order.Length; i++)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed[4..], i);
            SHA256.HashData(seed, digest);
            order[i] = (int)(BinaryPrimitives.ReadUInt32LittleEndian(digest) % (uint)chunkCount);
        }

        return order;
    }

    private static double Quantile(double[] sorted, double q)
    {
        if (sorted.Length == 0)
        {
            return 0;
        }

        int idx = Math.Clamp((int)Math.Ceiling(q * sorted.Length) - 1, 0, sorted.Length - 1);
        return sorted[idx];
    }

    private static double Median(IEnumerable<double> values)
    {
        double[] arr = values.OrderBy(x => x).ToArray();
        if (arr.Length == 0)
        {
            return 0;
        }

        int mid = arr.Length / 2;
        return arr.Length % 2 == 1 ? arr[mid] : 0.5 * (arr[mid - 1] + arr[mid]);
    }

    private static string ComputeLogicalSetSha256(A24dCorpusGenerator.ChunkRecord[] chunks)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (var c in chunks)
        {
            hash.AppendData(c.Bytes);
        }

        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }

    private static HashSet<string> BuildLiveKeySubset(A24dCorpusGenerator.ChunkRecord[] chunks, int livePercent)
    {
        if (livePercent >= 100)
        {
            return chunks.Select(c => c.KeyHex).ToHashSet(StringComparer.Ordinal);
        }

        var set = new HashSet<string>(StringComparer.Ordinal);
        Span<byte> seed = stackalloc byte[8];
        Span<byte> hash = stackalloc byte[32];
        BinaryPrimitives.WriteInt32LittleEndian(seed, 20261227 + livePercent);
        for (int i = 0; i < chunks.Length; i++)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed[4..], i);
            SHA256.HashData(seed, hash);
            if ((BinaryPrimitives.ReadUInt32LittleEndian(hash) % 100u) < (uint)livePercent)
            {
                set.Add(chunks[i].KeyHex);
            }
        }

        if (set.Count == 0 && chunks.Length > 0)
        {
            set.Add(chunks[0].KeyHex);
        }

        return set;
    }

    internal static async Task<int> RunAsync(string outputDir)
    {
        Directory.CreateDirectory(outputDir);
        string imagesDir = Path.Combine(outputDir, "retained-images");
        Directory.CreateDirectory(imagesDir);
        string workDir = Path.Combine(outputDir, "scratch");
        Directory.CreateDirectory(workDir);

        string[] suites = ["blake3", "sha256"];
        var corpusSummaries = new List<object>();
        var matrixRows = new List<object>();
        var guardSweepRows = new List<object>();
        var repackRows = new List<object>();
        var attributionRows = new List<object>();
        var retainedImages = new List<object>();

        try
        {
            foreach (string suiteName in suites)
            {
                HashSuiteId suite = A24dCorpusGenerator.ParseSuite(suiteName);
                var datasets = new List<(string Name, string Split, A24dCorpusGenerator.ChunkRecord[] Chunks)>();

                foreach (string family in A24dCorpusGenerator.Families)
                {
                    var v1 = await A24dCorpusGenerator.ScanVersionAsync(family, 1, suiteName).ConfigureAwait(false);
                    var v2 = await A24dCorpusGenerator.ScanVersionAsync(family, 2, suiteName).ConfigureAwait(false);
                    var v3 = await A24dCorpusGenerator.ScanVersionAsync(family, 3, suiteName).ConfigureAwait(false);
                    var calChunks = A24dCorpusGenerator.DeduplicateWindow([v1, v2, v3]);
                    var calKeys = calChunks.Select(c => c.KeyHex).ToHashSet(StringComparer.Ordinal);

                    var v4 = await A24dCorpusGenerator.ScanVersionAsync(family, 4, suiteName).ConfigureAwait(false);
                    var v5 = await A24dCorpusGenerator.ScanVersionAsync(family, 5, suiteName).ConfigureAwait(false);
                    var v6 = await A24dCorpusGenerator.ScanVersionAsync(family, 6, suiteName).ConfigureAwait(false);
                    var holdoutChunks = A24dCorpusGenerator.DeduplicateWindow([v4, v5, v6], excludeKeys: calKeys);

                    datasets.Add(($"{family}-cal", "calibration", calChunks));
                    datasets.Add(($"{family}-holdout", "holdout", holdoutChunks));
                }

                var realBins = await A24dCorpusGenerator.TryScanRealDotnetBinariesAsync(suiteName).ConfigureAwait(false);
                if (realBins is not null)
                {
                    var realChunks = A24dCorpusGenerator.DeduplicateWindow([realBins]);
                    datasets.Add(("real-dotnet-bins", "real-binary-crosscheck", realChunks));
                }

                foreach (var (corpusName, split, chunks) in datasets)
                {
                    long rawTotal = chunks.Sum(c => (long)c.Bytes.Length);
                    string logicalSha = ComputeLogicalSetSha256(chunks);
                    int[] randomSchedule = BuildRandomSchedule(chunks.Length, 20261227);
                    string expectedRandomSha = ComputeScheduleSha256(chunks, randomSchedule);
                    int[] seqSchedule = Enumerable.Range(0, chunks.Length).ToArray();
                    string expectedSeqSha = logicalSha;

                    corpusSummaries.Add(new
                    {
                        suite = suiteName,
                        corpus = corpusName,
                        split,
                        unique_chunks = chunks.Length,
                        raw_bytes = rawTotal,
                        mean_chunk_bytes = Math.Round((double)rawTotal / chunks.Length, 1),
                        logical_sha256 = logicalSha,
                    });

                    // Build all variant images once and measure encode throughput (median of 3 builds on calibration+real, 1 build on holdout or 3 everywhere — 3 builds is fast & repeatable!)
                    var builtPaths = new Dictionary<string, string>(StringComparer.Ordinal);
                    var buildStats = new Dictionary<string, (long Physical, long Payload, long Metadata, int Groups, int RawGroups, double EncodeMibPerSec, double EncodeCpuMs, long EncodeAlloc, string FileSha)>(StringComparer.Ordinal);
                    long rawBaselinePhysical = 0;

                    foreach (VariantSpec spec in Variants)
                    {
                        string path = Path.Combine(workDir, $"{suiteName}_{corpusName}_{spec.Name}.pack");
                        var encMibSamples = new List<double>();
                        var encCpuSamples = new List<double>();
                        long lastAlloc = 0;
                        long physical = 0, payload = 0, metadata = 0;
                        int groups = 0, rawGroups = 0;
                        string fileSha = string.Empty;

                        int buildRuns = spec.Level >= 9 ? 2 : 3;
                        for (int b = 0; b < buildRuns; b++)
                        {
                            if (File.Exists(path))
                            {
                                File.Delete(path);
                            }

                            using var proc = Process.GetCurrentProcess();
                            proc.Refresh();
                            long w0 = Stopwatch.GetTimestamp();
                            long c0 = proc.TotalProcessorTime.Ticks;
                            long a0 = GC.GetTotalAllocatedBytes(precise: true);

                            if (spec.IsRaw)
                            {
                                var limits = new RawPackReadLimits(80L * 1024 * 1024, 16384, 16384 * 68, 262144);
                                using var fs = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
                                using var writer = new PrivateRawPackWriter(fs, new RawPackPolicy(64L * 1024 * 1024, 80L * 1024 * 1024, 16384, 16384 * 68), suite);
                                foreach (var c in chunks)
                                {
                                    var key = new ChunkObjectKey(suite, new ChunkId(Hash256.FromBytes(Convert.FromHexString(c.KeyHex))));
                                    var placement = await writer.AppendMemoryAsync(c.Bytes, key).ConfigureAwait(false);
                                    if (placement is not (RawPackPlacement.Append or RawPackPlacement.AppendDedicated))
                                    {
                                        throw new InvalidDataException($"Raw pack admission failed: {placement}");
                                    }
                                }

                                var desc = await writer.CompleteAsync().ConfigureAwait(false);
                                physical = desc.PhysicalBytes;
                                payload = rawTotal;
                                metadata = physical - payload;
                                groups = chunks.Length;
                                rawGroups = chunks.Length;
                                fs.Position = 0;
                                fileSha = Convert.ToHexStringLower(SHA256.HashData(fs));
                            }
                            else
                            {
                                var opts = new A24dWriteOptions(spec.GroupBoundBytes, spec.MaxChunksPerGroup, spec.Level, 0, null, true);
                                var summary = A24dPackWriter.Write(path, suite, chunks, opts);
                                physical = summary.PhysicalBytes;
                                payload = summary.PayloadBytes;
                                metadata = summary.MetadataBytes;
                                groups = summary.GroupCount;
                                rawGroups = summary.RawGroupCount;
                                fileSha = summary.FileSha256;
                            }

                            proc.Refresh();
                            double wallSec = (Stopwatch.GetTimestamp() - w0) / (double)Stopwatch.Frequency;
                            double cpuMs = (proc.TotalProcessorTime.Ticks - c0) / 10000.0;
                            lastAlloc = GC.GetTotalAllocatedBytes(precise: true) - a0;
                            encMibSamples.Add((rawTotal / 1048576.0) / Math.Max(wallSec, 1e-9));
                            encCpuSamples.Add(cpuMs);
                        }

                        if (spec.IsRaw)
                        {
                            rawBaselinePhysical = physical;
                        }

                        builtPaths[spec.Name] = path;
                        buildStats[spec.Name] = (physical, payload, metadata, groups, rawGroups, Median(encMibSamples), Median(encCpuSamples), lastAlloc, fileSha);

                        // Retain canonical images from managed-binary-holdout for independent Python 3.14 verification
                        if (corpusName == "managed-binary-holdout" && !spec.IsRaw)
                        {
                            string dest = Path.Combine(imagesDir, $"{suiteName}_{corpusName}_{spec.Name}.cslab3");
                            File.Copy(path, dest, overwrite: true);
                            retainedImages.Add(new
                            {
                                suite = suiteName,
                                corpus = corpusName,
                                variant = spec.Name,
                                file = Path.GetFileName(dest),
                                physical_bytes = physical,
                                raw_bytes = rawTotal,
                                groups,
                                raw_groups = rawGroups,
                                chunks = chunks.Length,
                                file_sha256 = fileSha,
                                logical_sha256 = logicalSha,
                            });
                        }
                    }

                    // Counterbalanced multi-sample read measurements (1 warmup + MeasuredBlocks timed blocks)
                    var verifyWallSamples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var verifyAllocSamples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var randP50Samples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var randP95Samples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var randP99Samples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var randAllocSamples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var seqMibSamples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var seqCpuSamples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var seqAllocSamples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var peakWsSamples = Variants.ToDictionary(v => v.Name, _ => new List<double>());
                    var ampStats = new Dictionary<string, (long RandLogical, long RandFetched, long RandDecoded, int RandUnwraps, long SeqFetched, long SeqDecoded, int SeqUnwraps, int ScratchBytes)>();

                    for (int block = -1; block < MeasuredBlocks; block++)
                    {
                        var order = block % 2 == 0 ? Variants : Variants.Reverse().ToArray();
                        foreach (VariantSpec spec in order)
                        {
                            string path = builtPaths[spec.Name];
                            var m = await MeasureReadSampleAsync(path, spec, suite, chunks, randomSchedule, seqSchedule, expectedRandomSha, expectedSeqSha).ConfigureAwait(false);
                            if (block >= 0)
                            {
                                verifyWallSamples[spec.Name].Add(m.VerifyMs);
                                verifyAllocSamples[spec.Name].Add(m.VerifyAlloc);
                                randP50Samples[spec.Name].Add(m.RandP50Us);
                                randP95Samples[spec.Name].Add(m.RandP95Us);
                                randP99Samples[spec.Name].Add(m.RandP99Us);
                                randAllocSamples[spec.Name].Add(m.RandAlloc);
                                seqMibSamples[spec.Name].Add(m.SeqMibPerSec);
                                seqCpuSamples[spec.Name].Add(m.SeqCpuMs);
                                seqAllocSamples[spec.Name].Add(m.SeqAlloc);
                                peakWsSamples[spec.Name].Add(m.PeakWsBytes);
                                ampStats[spec.Name] = (m.RandLogical, m.RandFetched, m.RandDecoded, m.RandUnwraps, m.SeqFetched, m.SeqDecoded, m.SeqUnwraps, m.ScratchBytes);
                            }
                        }
                    }

                    double c0hRandP95 = Median(randP95Samples["C0H"]);
                    double c0hSeqMib = Median(seqMibSamples["C0H"]);

                    foreach (VariantSpec spec in Variants)
                    {
                        var bs = buildStats[spec.Name];
                        var amp = ampStats[spec.Name];
                        double p50 = Median(randP50Samples[spec.Name]);
                        double p95 = Median(randP95Samples[spec.Name]);
                        double p99 = Median(randP99Samples[spec.Name]);
                        double seqMib = Median(seqMibSamples[spec.Name]);
                        double savingsPct = (1.0 - (double)bs.Physical / rawBaselinePhysical) * 100.0;
                        // Pack v1 equivalent metadata: for single-chunk groups (G=N), Pack v1 stores one 32B frame entry + 36B hash entry (no separate group table).
                        long packV1EqMetadata = spec.IsRaw
                            ? bs.Metadata
                            : (bs.Groups == chunks.Length ? 168L + 68L * chunks.Length : 168L + 68L * chunks.Length + 32L * bs.Groups);
                        long packV1EqPhysical = bs.Payload + packV1EqMetadata;
                        double packV1EqSavingsPct = (1.0 - (double)packV1EqPhysical / rawBaselinePhysical) * 100.0;

                        matrixRows.Add(new
                        {
                            suite = suiteName,
                            corpus = corpusName,
                            split,
                            variant = spec.Name,
                            is_raw = spec.IsRaw,
                            level = spec.Level,
                            group_bound_bytes = spec.GroupBoundBytes,
                            max_chunks_per_group = spec.MaxChunksPerGroup,
                            raw_bytes = rawTotal,
                            physical_bytes = bs.Physical,
                            payload_bytes = bs.Payload,
                            metadata_bytes = bs.Metadata,
                            packv1_equiv_physical_bytes = packV1EqPhysical,
                            savings_vs_c0h_pct = Math.Round(savingsPct, 3),
                            packv1_equiv_savings_pct = Math.Round(packV1EqSavingsPct, 3),
                            groups = bs.Groups,
                            raw_groups = bs.RawGroups,
                            chunks = chunks.Length,
                            encode_mib_s = Math.Round(bs.EncodeMibPerSec, 2),
                            encode_cpu_ms = Math.Round(bs.EncodeCpuMs, 2),
                            encode_alloc_bytes = bs.EncodeAlloc,
                            verify_wall_ms = Math.Round(Median(verifyWallSamples[spec.Name]), 3),
                            verify_alloc_bytes = (long)Median(verifyAllocSamples[spec.Name]),
                            rand_p50_us = Math.Round(p50, 2),
                            rand_p95_us = Math.Round(p95, 2),
                            rand_p99_us = Math.Round(p99, 2),
                            rand_p95_min_us = Math.Round(randP95Samples[spec.Name].Min(), 2),
                            rand_p95_max_us = Math.Round(randP95Samples[spec.Name].Max(), 2),
                            rand_p95_ratio_vs_c0h = Math.Round(p95 / Math.Max(c0hRandP95, 1e-9), 3),
                            rand_alloc_bytes = (long)Median(randAllocSamples[spec.Name]),
                            rand_fetch_amp = Math.Round((double)amp.RandFetched / amp.RandLogical, 4),
                            rand_decode_amp = Math.Round((double)amp.RandDecoded / amp.RandLogical, 4),
                            rand_decoder_unwraps = amp.RandUnwraps,
                            seq_mib_s = Math.Round(seqMib, 2),
                            seq_mib_ratio_vs_c0h = Math.Round(seqMib / Math.Max(c0hSeqMib, 1e-9), 3),
                            seq_cpu_ms = Math.Round(Median(seqCpuSamples[spec.Name]), 2),
                            seq_alloc_bytes = (long)Median(seqAllocSamples[spec.Name]),
                            seq_fetch_amp = Math.Round((double)amp.SeqFetched / rawTotal, 4),
                            seq_decode_amp = Math.Round((double)amp.SeqDecoded / rawTotal, 4),
                            seq_decoder_unwraps = amp.SeqUnwraps,
                            scratch_bytes = amp.ScratchBytes,
                            peak_working_set_bytes = (long)Median(peakWsSamples[spec.Name]),
                            logical_equivalence = "EXACT_SHA256_AND_CHUNKID",
                        });
                    }

                    // Stage attribution pass (profiled separately from timed matrix) on managed-binary-holdout & code-text-holdout
                    if (corpusName is "managed-binary-holdout" or "code-text-holdout")
                    {
                        foreach (string attrVariant in new[] { "Z1-L1", "Z1-L3", "Z1-L6", "Z1-L9", "G-C4-L3", "G-256K-L3", "G-1M-L3" })
                        {
                            var attr = MeasureStageAttribution(builtPaths[attrVariant], suite, chunks, randomSchedule);
                            attributionRows.Add(new
                            {
                                suite = suiteName,
                                corpus = corpusName,
                                variant = attrVariant,
                                total_stage_ms = Math.Round(attr.TotalMs, 3),
                                decode_share_pct = Math.Round(attr.DecodeShare * 100.0, 2),
                                crc_share_pct = Math.Round(attr.CrcShare * 100.0, 2),
                                hash_share_pct = Math.Round(attr.HashShare * 100.0, 2),
                                read_share_pct = Math.Round(attr.ReadShare * 100.0, 2),
                                envelope_share_pct = Math.Round(attr.EnvelopeShare * 100.0, 2),
                                alloc_copy_share_pct = Math.Round(attr.AllocCopyShare * 100.0, 2),
                                lookup_share_pct = Math.Round(attr.LookupShare * 100.0, 2),
                            });
                        }
                    }

                    // Raw-fallback guard sensitivity on holdout corpora (Z1-L3)
                    if (split == "holdout")
                    {
                        foreach (int bps in GuardThresholdsBps)
                        {
                            string gp = Path.Combine(workDir, $"{suiteName}_{corpusName}_guard_{bps}.cslab3");
                            if (File.Exists(gp))
                            {
                                File.Delete(gp);
                            }

                            var s = A24dPackWriter.Write(gp, suite, chunks, new A24dWriteOptions(262144, 1, 3, bps, null, true));
                            guardSweepRows.Add(new
                            {
                                suite = suiteName,
                                corpus = corpusName,
                                min_savings_bps = bps,
                                raw_bytes = rawTotal,
                                payload_bytes = s.PayloadBytes,
                                physical_bytes = s.PhysicalBytes,
                                raw_groups = s.RawGroupCount,
                                compressed_groups = s.CompressedGroupCount,
                                raw_fraction_pct = Math.Round(100.0 * s.RawGroupCount / s.GroupCount, 2),
                                savings_vs_raw_payload_pct = Math.Round((1.0 - (double)s.PayloadBytes / rawTotal) * 100.0, 3),
                            });
                            File.Delete(gp);
                        }
                    }

                    // Copy-through vs decode+re-encode repack cost on managed-binary-cal & game-asset-mixed-cal
                    if (corpusName is "managed-binary-cal" or "game-asset-mixed-cal")
                    {
                        foreach (string repVariant in new[] { "Z1-L1", "Z1-L3", "G-C4-L3", "G-C16-L3", "G-256K-L3", "G-1M-L3" })
                        {
                            var spec = Variants.First(v => v.Name == repVariant);
                            string srcPath = builtPaths[repVariant];
                            using var srcStream = File.OpenRead(srcPath);
                            using var srcReader = new A24dPackReader(srcStream, suite, null, acceleratedCrc: true);
                            srcReader.VerifyAll();

                            foreach (int livePct in RepackLivePercents)
                            {
                                var liveKeys = BuildLiveKeySubset(chunks, livePct);
                                foreach (bool copyThrough in new[] { true, false })
                                {
                                    // For <100% live, compare hybrid copy-through vs full rewrite (both modes)
                                    var wallSamples = new List<double>();
                                    var cpuSamples = new List<double>();
                                    A24dRepacker.RepackResult? lastRes = null;
                                    for (int r = 0; r < 3; r++)
                                    {
                                        string dstPath = Path.Combine(workDir, $"repack_{suiteName}_{corpusName}_{repVariant}_{livePct}_{copyThrough}_{r}.cslab3");
                                        if (File.Exists(dstPath))
                                        {
                                            File.Delete(dstPath);
                                        }

                                        var res = A24dRepacker.Repack(dstPath, srcReader, suite, liveKeys, copyThrough, spec.Level, null, true);
                                        if (r == 0)
                                        {
                                            // Verify repacked destination completely
                                            using var dstFs = File.OpenRead(dstPath);
                                            using var dstReader = new A24dPackReader(dstFs, suite, null, acceleratedCrc: true);
                                            dstReader.VerifyAll();
                                            if (dstReader.ChunkCount != liveKeys.Count)
                                            {
                                                throw new InvalidDataException("Repack retained chunk count mismatch.");
                                            }
                                        }

                                        File.Delete(dstPath);
                                        wallSamples.Add(res.ElapsedMs);
                                        cpuSamples.Add(res.CpuMs);
                                        lastRes = res;
                                    }

                                    double medMs = Median(wallSamples);
                                    double medCpu = Median(cpuSamples);
                                    double gibPerSec = (lastRes!.RetainedRawBytes / (1024.0 * 1024.0 * 1024.0)) / Math.Max(medMs / 1000.0, 1e-9);
                                    repackRows.Add(new
                                    {
                                        suite = suiteName,
                                        corpus = corpusName,
                                        variant = repVariant,
                                        live_pct = livePct,
                                        mode = copyThrough ? "copy-through" : "decode-reencode",
                                        groups_copied = lastRes.GroupsCopied,
                                        groups_rewritten = lastRes.GroupsRewritten,
                                        copied_bytes = lastRes.CopiedBytes,
                                        rewrite_decoded_bytes = lastRes.RewriteDecodedBytes,
                                        rewrite_encoded_bytes = lastRes.RewriteEncodedBytes,
                                        retained_chunks = lastRes.RetainedChunks,
                                        retained_raw_bytes = lastRes.RetainedRawBytes,
                                        output_physical_bytes = lastRes.PhysicalBytes,
                                        median_wall_ms = Math.Round(medMs, 3),
                                        median_cpu_ms = Math.Round(medCpu, 3),
                                        logical_gib_s = Math.Round(gibPerSec, 3),
                                        alloc_bytes = lastRes.AllocatedBytes,
                                    });
                                }
                            }
                        }
                    }

                    // Clean scratch pack files for this corpus
                    foreach (string p in builtPaths.Values)
                    {
                        if (File.Exists(p))
                        {
                            File.Delete(p);
                        }
                    }
                }
            }

            var report = new
            {
                phase = "REPO_COMP_001_A2_4D_MATRIX",
                timestamp_utc = DateTime.UtcNow.ToString("O"),
                runtime = RuntimeInformation.FrameworkDescription,
                os = RuntimeInformation.OSDescription,
                arch = RuntimeInformation.ProcessArchitecture.ToString(),
                crc_backend = RawPackCrc32C.AcceleratedBackend,
                measured_blocks = MeasuredBlocks,
                random_requests_per_block = RandomRequests,
                corpora = corpusSummaries,
                matrix = matrixRows,
                stage_attribution = attributionRows,
                raw_fallback_guard_sweep = guardSweepRows,
                repack = repackRows,
                retained_images = retainedImages,
            };

            string reportPath = Path.Combine(outputDir, "a24d-results.json");
            File.WriteAllText(reportPath, JsonSerializer.Serialize(report, JsonOpts));
            Console.WriteLine($"A2.4d complete: {matrixRows.Count} matrix rows, {repackRows.Count} repack rows, {retainedImages.Count} retained images -> {reportPath}");
            return 0;
        }
        finally
        {
            if (Directory.Exists(workDir))
            {
                Directory.Delete(workDir, recursive: true);
            }
        }
    }

    private sealed record ReadSampleMetrics(
        double VerifyMs,
        long VerifyAlloc,
        double RandP50Us,
        double RandP95Us,
        double RandP99Us,
        long RandAlloc,
        long RandLogical,
        long RandFetched,
        long RandDecoded,
        int RandUnwraps,
        double SeqMibPerSec,
        double SeqCpuMs,
        long SeqAlloc,
        long SeqFetched,
        long SeqDecoded,
        int SeqUnwraps,
        int ScratchBytes,
        long PeakWsBytes);

    private static async Task<ReadSampleMetrics> MeasureReadSampleAsync(
        string imagePath,
        VariantSpec spec,
        HashSuiteId suite,
        A24dCorpusGenerator.ChunkRecord[] chunks,
        int[] randomSchedule,
        int[] seqSchedule,
        string expectedRandomSha,
        string expectedSeqSha)
    {
        using var proc = Process.GetCurrentProcess();
        using var stream = File.OpenRead(imagePath);

        long vAlloc0 = GC.GetTotalAllocatedBytes(precise: true);
        long vWall0 = Stopwatch.GetTimestamp();
        VerifiedRawPack? rawPack = null;
        A24dPackReader? compReader = null;
        ChunkObjectKey[]? rawKeys = null;
        try
        {
            if (spec.IsRaw)
            {
                var limits = new RawPackReadLimits(80L * 1024 * 1024, 16384, 16384 * 68, 262144);
                rawPack = await RawPackReader.VerifyWithCrcAsync(stream, limits, acceleratedCrc: true).ConfigureAwait(false);
                rawKeys = chunks.Select(c => new ChunkObjectKey(suite, new ChunkId(Hash256.FromBytes(Convert.FromHexString(c.KeyHex))))).ToArray();
            }
            else
            {
                compReader = new A24dPackReader(stream, suite, null, acceleratedCrc: true);
                compReader.VerifyAll();
            }

            double verifyMs = (Stopwatch.GetTimestamp() - vWall0) * 1000.0 / Stopwatch.Frequency;
            long verifyAlloc = GC.GetTotalAllocatedBytes(precise: true) - vAlloc0;

            // Random uncached single-chunk reads
            double[] latUs = new double[randomSchedule.Length];
            long randLogical = 0, randFetched = 0, randDecoded = 0;
            int randUnwraps = 0;
            using var randHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            compReader?.ClearCache();
            long rAlloc0 = GC.GetTotalAllocatedBytes(precise: true);
            for (int i = 0; i < randomSchedule.Length; i++)
            {
                int idx = randomSchedule[i];
                var chunk = chunks[idx];
                long t0 = Stopwatch.GetTimestamp();
                byte[] bytes;
                if (rawPack is not null)
                {
                    bytes = await rawPack.ReadFrameAsync(stream, rawKeys![idx], chunk.Bytes.Length).ConfigureAwait(false);
                    randFetched += bytes.Length;
                    randDecoded += bytes.Length;
                }
                else
                {
                    var res = compReader!.Read(chunk.KeyHex, chunk.Bytes.Length, useCache: false);
                    bytes = res.Bytes;
                    randFetched += res.FetchedBytes;
                    randDecoded += res.DecodedBytes;
                    if (res.DecoderInvoked)
                    {
                        randUnwraps++;
                    }
                }

                latUs[i] = (Stopwatch.GetTimestamp() - t0) * 1_000_000.0 / Stopwatch.Frequency;
                randHash.AppendData(bytes);
                randLogical += bytes.Length;
            }

            long randAlloc = GC.GetTotalAllocatedBytes(precise: true) - rAlloc0;
            string actualRandSha = Convert.ToHexStringLower(randHash.GetHashAndReset());
            if (!string.Equals(actualRandSha, expectedRandomSha, StringComparison.Ordinal))
            {
                throw new InvalidDataException($"Random read output mismatch on {spec.Name}.");
            }

            Array.Sort(latUs);

            // Sequential restore (1-group cache enabled for grouped readers)
            long seqLogical = 0, seqFetched = 0, seqDecoded = 0;
            int seqUnwraps = 0;
            using var seqHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            compReader?.ClearCache();
            proc.Refresh();
            long sCpu0 = proc.TotalProcessorTime.Ticks;
            long sAlloc0 = GC.GetTotalAllocatedBytes(precise: true);
            long sWall0 = Stopwatch.GetTimestamp();

            for (int i = 0; i < seqSchedule.Length; i++)
            {
                int idx = seqSchedule[i];
                var chunk = chunks[idx];
                byte[] bytes;
                if (rawPack is not null)
                {
                    bytes = await rawPack.ReadFrameAsync(stream, rawKeys![idx], chunk.Bytes.Length).ConfigureAwait(false);
                    seqFetched += bytes.Length;
                    seqDecoded += bytes.Length;
                }
                else
                {
                    var res = compReader!.Read(chunk.KeyHex, chunk.Bytes.Length, useCache: true);
                    bytes = res.Bytes;
                    seqFetched += res.FetchedBytes;
                    seqDecoded += res.DecodedBytes;
                    if (res.DecoderInvoked)
                    {
                        seqUnwraps++;
                    }
                }

                seqHash.AppendData(bytes);
                seqLogical += bytes.Length;
            }

            double seqWallSec = (Stopwatch.GetTimestamp() - sWall0) / (double)Stopwatch.Frequency;
            proc.Refresh();
            double seqCpuMs = (proc.TotalProcessorTime.Ticks - sCpu0) / 10000.0;
            long seqAlloc = GC.GetTotalAllocatedBytes(precise: true) - sAlloc0;
            string actualSeqSha = Convert.ToHexStringLower(seqHash.GetHashAndReset());
            if (!string.Equals(actualSeqSha, expectedSeqSha, StringComparison.Ordinal))
            {
                throw new InvalidDataException($"Sequential restore mismatch on {spec.Name}.");
            }

            return new ReadSampleMetrics(
                verifyMs,
                verifyAlloc,
                Quantile(latUs, 0.50),
                Quantile(latUs, 0.95),
                Quantile(latUs, 0.99),
                randAlloc,
                randLogical,
                randFetched,
                randDecoded,
                randUnwraps,
                (seqLogical / 1048576.0) / Math.Max(seqWallSec, 1e-9),
                seqCpuMs,
                seqAlloc,
                seqFetched,
                seqDecoded,
                seqUnwraps,
                compReader?.PayloadScratchBytes ?? 0,
                proc.PeakWorkingSet64);
        }
        finally
        {
            compReader?.Dispose();
        }
    }

    private sealed record AttributionSummary(
        double TotalMs,
        double DecodeShare,
        double CrcShare,
        double HashShare,
        double ReadShare,
        double EnvelopeShare,
        double AllocCopyShare,
        double LookupShare);

    private static AttributionSummary MeasureStageAttribution(
        string imagePath,
        HashSuiteId suite,
        A24dCorpusGenerator.ChunkRecord[] chunks,
        int[] randomSchedule)
    {
        var profile = new ReaderOperationProfile();
        using var stream = File.OpenRead(imagePath);
        using var reader = new A24dPackReader(stream, suite, null, acceleratedCrc: true, profile: profile);
        reader.VerifyAll();
        _ = profile.Drain(); // discard verify stages

        // Warm once, then profile 3 passes over randomSchedule for clean resolution
        for (int pass = 0; pass < 4; pass++)
        {
            reader.ClearCache();
            foreach (int idx in randomSchedule)
            {
                var c = chunks[idx];
                _ = reader.Read(c.KeyHex, c.Bytes.Length, useCache: false);
            }

            if (pass == 0)
            {
                _ = profile.Drain();
            }
        }

        var counters = profile.Drain();
        long Ticks(ReaderOperationProfile.Stage stage) =>
            counters.FirstOrDefault(c => c.Name == stage.ToString())?.Ticks ?? 0;
        long decode = Ticks(ReaderOperationProfile.Stage.ZstdDecode);
        long crc = Ticks(ReaderOperationProfile.Stage.StoredCrc);
        long hash = Ticks(ReaderOperationProfile.Stage.LogicalHash);
        long read = Ticks(ReaderOperationProfile.Stage.PayloadRead);
        long env = Ticks(ReaderOperationProfile.Stage.ZstdEnvelope);
        long allocCopy = Ticks(ReaderOperationProfile.Stage.OutputAlloc) + Ticks(ReaderOperationProfile.Stage.OutputCopy);
        long lookup = Ticks(ReaderOperationProfile.Stage.Lookup);
        long total = decode + crc + hash + read + env + allocCopy + lookup;
        double denom = Math.Max(total, 1);
        return new AttributionSummary(
            total * 1000.0 / Stopwatch.Frequency,
            decode / denom,
            crc / denom,
            hash / denom,
            read / denom,
            env / denom,
            allocCopy / denom,
            lookup / denom);
    }

    private static string ComputeScheduleSha256(A24dCorpusGenerator.ChunkRecord[] chunks, int[] schedule)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (int idx in schedule)
        {
            hash.AppendData(chunks[idx].Bytes);
        }

        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }
}
