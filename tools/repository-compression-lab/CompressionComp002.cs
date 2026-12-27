using System.Buffers.Binary;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;

namespace ChunkShift.Repository.CompressionLab;

// REPO-COMP-002 (E2): Dictionary aging and version holdout study.
// Trains on v1..v3 (bounded sample budget) and evaluates strictly held-out later versions
// v4 (vN+1), v5 (vN+2), v8 (vN+5) across code-text, managed-binary, game-asset-mixed,
// and incompressible-ctrl for both BLAKE3 and SHA-256.
internal static class CompressionComp002
{
    private const int DefaultDictCapacity = 112 * 1024; // 112 KiB standard Zstd dictionary size
    private const int MaxTrainingSampleBytes = 4 * 1024 * 1024; // explicit 4 MiB bounded sample budget
    private const int MaxTrainingSamples = 256;
    private const int RandomRequests = 256;
    private const int MeasuredBlocks = 5;
    private static readonly int[] DictSizeSweep = [32768, 65536, 114688];
    private static readonly int[] EvalVersions = [3, 4, 5, 8]; // v3=in-sample ref, v4=vN+1, v5=vN+2, v8=vN+5

    private static readonly JsonSerializerOptions JsonOpts = new() { WriteIndented = true };

    private sealed record DictArtifact(
        string Name,
        byte[] Bytes,
        string DictIdHex,
        int SampleCount,
        long SampleBytes,
        double TrainWallMs,
        double TrainCpuMs,
        long TrainAllocBytes);

    private static DictArtifact TrainBoundedDictionary(
        string name,
        A24dCorpusGenerator.ChunkRecord[] sourceChunks,
        int dictCapacity,
        bool useFastCover = false)
    {
        // Deterministic bounded sample selection (prefix-spread under MaxTrainingSampleBytes and MaxTrainingSamples).
        var samples = new List<byte[]>();
        long usedBytes = 0;
        int stride = Math.Max(1, sourceChunks.Length / MaxTrainingSamples);
        for (int i = 0; i < sourceChunks.Length && samples.Count < MaxTrainingSamples; i += stride)
        {
            byte[] chunk = sourceChunks[i].Bytes;
            // ZDICT works best with bounded sample slices; slice large chunks into <=16 KiB samples
            // while remaining strictly within MaxTrainingSampleBytes total.
            int sliceLen = Math.Min(chunk.Length, 16384);
            if (usedBytes + sliceLen > MaxTrainingSampleBytes)
            {
                break;
            }

            byte[] sample = sliceLen == chunk.Length ? chunk : chunk.AsSpan(0, sliceLen).ToArray();
            samples.Add(sample);
            usedBytes += sample.Length;
        }

        // If still under budget and stride skipped chunks, top up sequentially
        if (samples.Count < 16)
        {
            samples.Clear();
            usedBytes = 0;
            foreach (var c in sourceChunks)
            {
                for (int off = 0; off < c.Bytes.Length && samples.Count < MaxTrainingSamples; off += 8192)
                {
                    int len = Math.Min(8192, c.Bytes.Length - off);
                    if (len < 256 || usedBytes + len > MaxTrainingSampleBytes)
                    {
                        break;
                    }

                    samples.Add(c.Bytes.AsSpan(off, len).ToArray());
                    usedBytes += len;
                }
            }
        }

        using var proc = Process.GetCurrentProcess();
        proc.Refresh();
        long w0 = Stopwatch.GetTimestamp();
        long c0 = proc.TotalProcessorTime.Ticks;
        long a0 = GC.GetTotalAllocatedBytes(precise: true);

        byte[] dictBytes = useFastCover
            ? DictBuilder.TrainFromBufferFastCover(samples, level: 3, dictCapacity: dictCapacity).ToArray()
            : DictBuilder.TrainFromBuffer(samples, dictCapacity);

        proc.Refresh();
        double wallMs = (Stopwatch.GetTimestamp() - w0) * 1000.0 / Stopwatch.Frequency;
        double cpuMs = (proc.TotalProcessorTime.Ticks - c0) / 10000.0;
        long alloc = GC.GetTotalAllocatedBytes(precise: true) - a0;
        string idHex = A24dPackWriter.ComputeDictionaryIdHex(dictBytes);

        return new DictArtifact(name, dictBytes, idHex, samples.Count, usedBytes, wallMs, cpuMs, alloc);
    }

    private static int[] BuildSchedule(int count)
    {
        int[] order = new int[RandomRequests];
        Span<byte> seed = stackalloc byte[8];
        Span<byte> hash = stackalloc byte[32];
        BinaryPrimitives.WriteInt32LittleEndian(seed, 20261228);
        for (int i = 0; i < order.Length; i++)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed[4..], i);
            SHA256.HashData(seed, hash);
            order[i] = (int)(BinaryPrimitives.ReadUInt32LittleEndian(hash) % (uint)count);
        }

        return order;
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

    private static double Quantile(double[] sorted, double q)
    {
        if (sorted.Length == 0)
        {
            return 0;
        }

        int idx = Math.Clamp((int)Math.Ceiling(q * sorted.Length) - 1, 0, sorted.Length - 1);
        return sorted[idx];
    }

    internal static async Task<int> RunAsync(string outputDir)
    {
        Directory.CreateDirectory(outputDir);
        string retainedDir = Path.Combine(outputDir, "retained-dict-images");
        Directory.CreateDirectory(retainedDir);
        string workDir = Path.Combine(outputDir, "scratch");
        Directory.CreateDirectory(workDir);

        string[] suites = ["blake3", "sha256"];
        var trainingRows = new List<object>();
        var holdoutRows = new List<object>();
        var crossFamilyRows = new List<object>();
        var sizeSweepRows = new List<object>();
        var repackGcRows = new List<object>();
        var retainedFiles = new List<object>();

        try
        {
            foreach (string suiteName in suites)
            {
                HashSuiteId suite = A24dCorpusGenerator.ParseSuite(suiteName);

                // Scan v1..v8 for all 4 families
                var scansByFamily = new Dictionary<string, A24dCorpusGenerator.VersionScan[]>();
                var trainChunksByFamily = new Dictionary<string, A24dCorpusGenerator.ChunkRecord[]>();
                var versionNewChunks = new Dictionary<(string Family, int Version), A24dCorpusGenerator.ChunkRecord[]>();

                foreach (string family in A24dCorpusGenerator.Families)
                {
                    var scans = new A24dCorpusGenerator.VersionScan[8];
                    for (int v = 1; v <= 8; v++)
                    {
                        scans[v - 1] = await A24dCorpusGenerator.ScanVersionAsync(family, v, suiteName).ConfigureAwait(false);
                    }

                    scansByFamily[family] = scans;

                    // Training corpus = deduplicated unique chunks from v1..v3 (N=3)
                    var trainChunks = A24dCorpusGenerator.DeduplicateWindow([scans[0], scans[1], scans[2]]);
                    trainChunksByFamily[family] = trainChunks;

                    // Compute post-dedup unique NEW chunks per evaluation version:
                    // For v3 (in-sample control): chunks unique in v3 not in v1..v2 (or all unique v3 chunks if few new).
                    // For v4, v5, v8 (strictly held-out): unique chunks in vK not present in v1..v(K-1) — realistic incremental release pack!
                    // Also fallback to full deduplicated vK if incremental new set is <16 chunks.
                    var priorKeys = new HashSet<string>(StringComparer.Ordinal);
                    for (int v = 1; v <= 8; v++)
                    {
                        if (EvalVersions.Contains(v))
                        {
                            var newOnly = A24dCorpusGenerator.DeduplicateWindow([scans[v - 1]], excludeKeys: priorKeys);
                            var chosen = newOnly.Length >= 16 ? newOnly : A24dCorpusGenerator.DeduplicateWindow([scans[v - 1]]);
                            versionNewChunks[(family, v)] = chosen;
                        }

                        foreach (var occ in scans[v - 1].Occurrences)
                        {
                            priorKeys.Add(occ.KeyHex);
                        }
                    }
                }

                // Train per-family VersionWindow dictionaries on v1..v3 (112 KiB)
                var versionWindowDicts = new Dictionary<string, DictArtifact>();
                foreach (string family in A24dCorpusGenerator.Families)
                {
                    var dict = TrainBoundedDictionary($"vw-{family}", trainChunksByFamily[family], DefaultDictCapacity);
                    versionWindowDicts[family] = dict;
                    trainingRows.Add(new
                    {
                        suite = suiteName,
                        dict_name = dict.Name,
                        family,
                        strategy = "VersionWindow",
                        dict_bytes = dict.Bytes.Length,
                        dict_id = dict.DictIdHex,
                        sample_count = dict.SampleCount,
                        sample_bytes = dict.SampleBytes,
                        train_wall_ms = Math.Round(dict.TrainWallMs, 2),
                        train_cpu_ms = Math.Round(dict.TrainCpuMs, 2),
                        train_alloc_bytes = dict.TrainAllocBytes,
                    });
                }

                // Train pooled ContentFamily dictionary on v1..v3 of compressible families (code-text + managed-binary + game-asset-mixed)
                var pooledTrain = trainChunksByFamily["code-text"]
                    .Concat(trainChunksByFamily["managed-binary"])
                    .Concat(trainChunksByFamily["game-asset-mixed"])
                    .ToArray();
                var contentFamilyDict = TrainBoundedDictionary("cf-pooled", pooledTrain, DefaultDictCapacity);
                trainingRows.Add(new
                {
                    suite = suiteName,
                    dict_name = contentFamilyDict.Name,
                    family = "pooled-compressible",
                    strategy = "ContentFamily",
                    dict_bytes = contentFamilyDict.Bytes.Length,
                    dict_id = contentFamilyDict.DictIdHex,
                    sample_count = contentFamilyDict.SampleCount,
                    sample_bytes = contentFamilyDict.SampleBytes,
                    train_wall_ms = Math.Round(contentFamilyDict.TrainWallMs, 2),
                    train_cpu_ms = Math.Round(contentFamilyDict.TrainCpuMs, 2),
                    train_alloc_bytes = contentFamilyDict.TrainAllocBytes,
                });

                // Evaluate all 4 strategies (NoDict, PackLocal, VersionWindow, ContentFamily) across all families & versions
                foreach (string family in A24dCorpusGenerator.Families)
                {
                    var vwDict = versionWindowDicts[family];
                    foreach (int v in EvalVersions)
                    {
                        var chunks = versionNewChunks[(family, v)];
                        long rawTotal = chunks.Sum(c => (long)c.Bytes.Length);
                        bool isInSample = v <= 3;
                        string versionLabel = v switch { 3 => "v3 (in-sample)", 4 => "v4 (vN+1)", 5 => "v5 (vN+2)", 8 => "v8 (vN+5)", _ => $"v{v}" };

                        var packLocalDict = TrainBoundedDictionary($"pl-{family}-v{v}", chunks, DefaultDictCapacity);
                        var strategies = new (string Name, byte[]? Dict, DictArtifact? Meta, int AmortizePacks)[]
                        {
                            ("NoDict", null, null, 1),
                            ("PackLocal", packLocalDict.Bytes, packLocalDict, 1),
                            ("VersionWindow", vwDict.Bytes, vwDict, 8),
                            ("ContentFamily", contentFamilyDict.Bytes, contentFamilyDict, 16),
                        };

                        long noDictPhysical = 0;
                        long noDictPayload = 0;
                        int[] schedule = BuildSchedule(chunks.Length);

                        foreach (var (stratName, dictBytes, dictMeta, amortizePacks) in strategies)
                        {
                            string path = Path.Combine(workDir, $"{suiteName}_{family}_v{v}_{stratName}.cslab3");
                            if (File.Exists(path))
                            {
                                File.Delete(path);
                            }

                            // Measure encode (3 runs)
                            var encMibSamples = new List<double>();
                            var encCpuSamples = new List<double>();
                            A24dWriteSummary? summary = null;
                            for (int r = 0; r < 3; r++)
                            {
                                if (File.Exists(path))
                                {
                                    File.Delete(path);
                                }

                                using var proc = Process.GetCurrentProcess();
                                proc.Refresh();
                                long w0 = Stopwatch.GetTimestamp();
                                long c0 = proc.TotalProcessorTime.Ticks;
                                summary = A24dPackWriter.Write(path, suite, chunks, new A24dWriteOptions(262144, 1, 3, 0, dictBytes, true));
                                proc.Refresh();
                                double wallSec = (Stopwatch.GetTimestamp() - w0) / (double)Stopwatch.Frequency;
                                encMibSamples.Add((rawTotal / 1048576.0) / Math.Max(wallSec, 1e-9));
                                encCpuSamples.Add((proc.TotalProcessorTime.Ticks - c0) / 10000.0);
                            }

                            if (stratName == "NoDict")
                            {
                                noDictPhysical = summary!.PhysicalBytes;
                                noDictPayload = summary.PayloadBytes;
                            }

                            // Measure cold-open (includes LoadDictionary) + warmed random p50/p95 + sequential restore (5 blocks)
                            var openMsSamples = new List<double>();
                            var randP50Samples = new List<double>();
                            var randP95Samples = new List<double>();
                            var seqMibSamples = new List<double>();
                            var seqCpuSamples = new List<double>();

                            for (int b = -1; b < MeasuredBlocks; b++)
                            {
                                using var proc = Process.GetCurrentProcess();
                                using var fs = File.OpenRead(path);
                                long o0 = Stopwatch.GetTimestamp();
                                using var reader = new A24dPackReader(fs, suite, dictBytes, acceleratedCrc: true);
                                double openMs = (Stopwatch.GetTimestamp() - o0) * 1000.0 / Stopwatch.Frequency;
                                reader.VerifyAll();

                                double[] lat = new double[schedule.Length];
                                for (int i = 0; i < schedule.Length; i++)
                                {
                                    var c = chunks[schedule[i]];
                                    long t0 = Stopwatch.GetTimestamp();
                                    var res = reader.Read(c.KeyHex, c.Bytes.Length, useCache: false);
                                    lat[i] = (Stopwatch.GetTimestamp() - t0) * 1_000_000.0 / Stopwatch.Frequency;
                                    if (!res.Bytes.AsSpan().SequenceEqual(c.Bytes))
                                    {
                                        throw new InvalidDataException("Decoded chunk mismatch.");
                                    }
                                }

                                Array.Sort(lat);

                                proc.Refresh();
                                long sCpu0 = proc.TotalProcessorTime.Ticks;
                                long sWall0 = Stopwatch.GetTimestamp();
                                foreach (var c in chunks)
                                {
                                    var res = reader.Read(c.KeyHex, c.Bytes.Length, useCache: false);
                                    if (res.Bytes.Length != c.Bytes.Length)
                                    {
                                        throw new InvalidDataException("Sequential length mismatch.");
                                    }
                                }

                                double seqSec = (Stopwatch.GetTimestamp() - sWall0) / (double)Stopwatch.Frequency;
                                proc.Refresh();
                                double seqCpu = (proc.TotalProcessorTime.Ticks - sCpu0) / 10000.0;

                                if (b >= 0)
                                {
                                    openMsSamples.Add(openMs);
                                    randP50Samples.Add(Quantile(lat, 0.50));
                                    randP95Samples.Add(Quantile(lat, 0.95));
                                    seqMibSamples.Add((rawTotal / 1048576.0) / Math.Max(seqSec, 1e-9));
                                    seqCpuSamples.Add(seqCpu);
                                }
                            }

                            int dictByteCost = dictBytes?.Length ?? 0;
                            long netUnamortized = summary!.PhysicalBytes + dictByteCost;
                            long netAmortized = summary.PhysicalBytes + (dictByteCost / amortizePacks);
                            double payloadDeltaVsNoDictPct = (1.0 - (double)summary.PayloadBytes / noDictPayload) * 100.0;
                            double netUnamortizedDeltaPct = (1.0 - (double)netUnamortized / noDictPhysical) * 100.0;
                            double netAmortizedDeltaPct = (1.0 - (double)netAmortized / noDictPhysical) * 100.0;

                            holdoutRows.Add(new
                            {
                                suite = suiteName,
                                family,
                                version = v,
                                version_label = versionLabel,
                                in_sample = isInSample,
                                strategy = stratName,
                                chunks = chunks.Length,
                                raw_bytes = rawTotal,
                                payload_bytes = summary.PayloadBytes,
                                physical_bytes = summary.PhysicalBytes,
                                raw_fallback_chunks = summary.RawGroupCount,
                                dict_bytes = dictByteCost,
                                dict_id = summary.DictionaryIdHex,
                                net_unamortized_bytes = netUnamortized,
                                net_amortized_bytes = netAmortized,
                                amortize_packs = amortizePacks,
                                payload_gain_vs_nodict_pct = Math.Round(payloadDeltaVsNoDictPct, 3),
                                net_unamortized_gain_pct = Math.Round(netUnamortizedDeltaPct, 3),
                                net_amortized_gain_pct = Math.Round(netAmortizedDeltaPct, 3),
                                train_wall_ms = Math.Round(dictMeta?.TrainWallMs ?? 0, 2),
                                train_alloc_bytes = dictMeta?.TrainAllocBytes ?? 0,
                                encode_mib_s = Math.Round(Median(encMibSamples), 2),
                                encode_cpu_ms = Math.Round(Median(encCpuSamples), 2),
                                open_with_dict_ms = Math.Round(Median(openMsSamples), 3),
                                rand_p50_us = Math.Round(Median(randP50Samples), 2),
                                rand_p95_us = Math.Round(Median(randP95Samples), 2),
                                seq_mib_s = Math.Round(Median(seqMibSamples), 2),
                                seq_cpu_ms = Math.Round(Median(seqCpuSamples), 2),
                                dict_cache_hit_ratio_1pack = dictByteCost > 0 ? Math.Round(1.0 - 1.0 / chunks.Length, 4) : 0.0,
                                dict_cache_hit_ratio_16packs = dictByteCost > 0 ? Math.Round(1.0 - 1.0 / (chunks.Length * 16.0), 5) : 0.0,
                            });

                            // Retain v4 (vN+1) VersionWindow + NoDict images on code-text & managed-binary for independent Python 3.14 oracle!
                            if (v == 4 && family is "code-text" or "managed-binary" && stratName is "NoDict" or "VersionWindow")
                            {
                                string destImg = Path.Combine(retainedDir, $"{suiteName}_{family}_v4_{stratName}.cslab3");
                                File.Copy(path, destImg, overwrite: true);
                                string? destDictName = null;
                                if (dictBytes is not null)
                                {
                                    destDictName = $"{suiteName}_{family}_vw.zdict";
                                    string destDictPath = Path.Combine(retainedDir, destDictName);
                                    if (!File.Exists(destDictPath))
                                    {
                                        File.WriteAllBytes(destDictPath, dictBytes);
                                    }
                                }

                                using var logicalHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
                                foreach (var c in chunks)
                                {
                                    logicalHash.AppendData(c.Bytes);
                                }

                                retainedFiles.Add(new
                                {
                                    suite = suiteName,
                                    family,
                                    version = v,
                                    strategy = stratName,
                                    image_file = Path.GetFileName(destImg),
                                    dict_file = destDictName,
                                    dict_id = summary.DictionaryIdHex,
                                    physical_bytes = summary.PhysicalBytes,
                                    raw_bytes = rawTotal,
                                    chunks = chunks.Length,
                                    file_sha256 = summary.FileSha256,
                                    logical_sha256 = Convert.ToHexStringLower(logicalHash.GetHashAndReset()),
                                });
                            }

                            File.Delete(path);
                        }
                    }
                }

                // Cross-family mismatch check: apply code-text v1..v3 dict to managed-binary v4 and incompressible-ctrl v4
                foreach (string targetFamily in new[] { "managed-binary", "game-asset-mixed", "incompressible-ctrl" })
                {
                    var targetChunks = versionNewChunks[(targetFamily, 4)];
                    long rawTotal = targetChunks.Sum(c => (long)c.Bytes.Length);
                    string pNo = Path.Combine(workDir, $"xf_{suiteName}_{targetFamily}_no.cslab3");
                    string pMis = Path.Combine(workDir, $"xf_{suiteName}_{targetFamily}_mis.cslab3");
                    var sNo = A24dPackWriter.Write(pNo, suite, targetChunks, new A24dWriteOptions(262144, 1, 3, 0, null, true));
                    var sMis = A24dPackWriter.Write(pMis, suite, targetChunks, new A24dWriteOptions(262144, 1, 3, 0, versionWindowDicts["code-text"].Bytes, true));
                    File.Delete(pNo);
                    File.Delete(pMis);
                    crossFamilyRows.Add(new
                    {
                        suite = suiteName,
                        dict_family = "code-text",
                        target_family = targetFamily,
                        target_version = 4,
                        raw_bytes = rawTotal,
                        nodict_payload_bytes = sNo.PayloadBytes,
                        mismatched_dict_payload_bytes = sMis.PayloadBytes,
                        payload_gain_pct = Math.Round((1.0 - (double)sMis.PayloadBytes / sNo.PayloadBytes) * 100.0, 3),
                        mismatched_raw_fallbacks = sMis.RawGroupCount,
                    });
                }

                // Dictionary size & FastCover sensitivity on code-text & managed-binary v4 (blake3)
                if (suiteName == "blake3")
                {
                    foreach (string family in new[] { "code-text", "managed-binary" })
                    {
                        var targetChunks = versionNewChunks[(family, 4)];
                        string pBase = Path.Combine(workDir, $"sz_{family}_no.cslab3");
                        var sBase = A24dPackWriter.Write(pBase, suite, targetChunks, new A24dWriteOptions(262144, 1, 3, 0, null, true));
                        File.Delete(pBase);

                        foreach (int cap in DictSizeSweep)
                        {
                            foreach (bool fastCover in new[] { false, true })
                            {
                                var d = TrainBoundedDictionary($"sz-{family}-{cap}-{(fastCover ? "fc" : "cov")}", trainChunksByFamily[family], cap, fastCover);
                                string p = Path.Combine(workDir, $"sz_{family}_{cap}_{fastCover}.cslab3");
                                var s = A24dPackWriter.Write(p, suite, targetChunks, new A24dWriteOptions(262144, 1, 3, 0, d.Bytes, true));
                                File.Delete(p);
                                sizeSweepRows.Add(new
                                {
                                    family,
                                    algorithm = fastCover ? "TrainFromBufferFastCover" : "TrainFromBuffer",
                                    dict_capacity = cap,
                                    actual_dict_bytes = d.Bytes.Length,
                                    train_wall_ms = Math.Round(d.TrainWallMs, 2),
                                    nodict_payload_bytes = sBase.PayloadBytes,
                                    dict_payload_bytes = s.PayloadBytes,
                                    payload_gain_pct = Math.Round((1.0 - (double)s.PayloadBytes / sBase.PayloadBytes) * 100.0, 3),
                                    net_1pack_gain_pct = Math.Round((1.0 - (double)(s.PhysicalBytes + d.Bytes.Length) / sBase.PhysicalBytes) * 100.0, 3),
                                });
                            }
                        }
                    }
                }

                // Copy-through repack & GC dictionary reachability proof (code-text v4)
                {
                    var chunksV4 = versionNewChunks[("code-text", 4)];
                    var dictVw = versionWindowDicts["code-text"];
                    var dictPl = TrainBoundedDictionary("repack-pl-v4", chunksV4, DefaultDictCapacity);
                    string srcVwPath = Path.Combine(workDir, $"repack_src_{suiteName}_vw.cslab3");
                    _ = A24dPackWriter.Write(srcVwPath, suite, chunksV4, new A24dWriteOptions(262144, 1, 3, 0, dictVw.Bytes, true));

                    var liveAll = chunksV4.Select(c => c.KeyHex).ToHashSet(StringComparer.Ordinal);
                    string dstSame = Path.Combine(workDir, $"repack_dst_{suiteName}_same.cslab3");
                    string dstDiff = Path.Combine(workDir, $"repack_dst_{suiteName}_diff.cslab3");
                    string dstDrop = Path.Combine(workDir, $"repack_dst_{suiteName}_drop.cslab3");
                    A24dRepacker.RepackResult resSame, resDiff, resDrop;
                    using (var srcFs = File.OpenRead(srcVwPath))
                    using (var srcReader = new A24dPackReader(srcFs, suite, dictVw.Bytes, acceleratedCrc: true))
                    {
                        srcReader.VerifyAll();

                        // Case 1: Same immutable DictionaryId -> pure copy-through (0 decode/re-encode)
                        resSame = A24dRepacker.Repack(dstSame, srcReader, suite, liveAll, allowCopyThrough: true, 3, dictVw.Bytes, true);
                        using (var fs = File.OpenRead(dstSame))
                        using (var r = new A24dPackReader(fs, suite, dictVw.Bytes, acceleratedCrc: true))
                        {
                            r.VerifyAll();
                        }

                        // Case 2: Different DictionaryId (merging into pack-local or rotated dict) -> forced decode+re-encode (0 copy-through!)
                        resDiff = A24dRepacker.Repack(dstDiff, srcReader, suite, liveAll, allowCopyThrough: true, 3, dictPl.Bytes, true);
                        using (var fs = File.OpenRead(dstDiff))
                        using (var r = new A24dPackReader(fs, suite, dictPl.Bytes, acceleratedCrc: true))
                        {
                            r.VerifyAll();
                        }

                        // Case 3: Dropping dictionary (migrating to dictionary-free) -> forced decode+re-encode
                        resDrop = A24dRepacker.Repack(dstDrop, srcReader, suite, liveAll, allowCopyThrough: true, 3, null, true);
                        using (var fs = File.OpenRead(dstDrop))
                        using (var r = new A24dPackReader(fs, suite, null, acceleratedCrc: true))
                        {
                            r.VerifyAll();
                        }
                    }

                    // GC reachability proof: verify opening dstSame with missing or wrong dictionary FAILS CLOSED
                    bool missingRejected = false, wrongRejected = false;
                    using (var fs = File.OpenRead(dstSame))
                    {
                        try { using var _ = new A24dPackReader(fs, suite, null, true); }
                        catch (InvalidDataException) { missingRejected = true; }
                    }

                    using (var fs = File.OpenRead(dstSame))
                    {
                        try { using var _ = new A24dPackReader(fs, suite, dictPl.Bytes, true); }
                        catch (InvalidDataException) { wrongRejected = true; }
                    }

                    if (!missingRejected || !wrongRejected)
                    {
                        throw new InvalidDataException("Dictionary GC/identity fail-closed check failed.");
                    }

                    repackGcRows.Add(new
                    {
                        suite = suiteName,
                        scenario = "same-dict-copy-through",
                        groups_copied = resSame.GroupsCopied,
                        groups_rewritten = resSame.GroupsRewritten,
                        wall_ms = Math.Round(resSame.ElapsedMs, 3),
                        cpu_ms = Math.Round(resSame.CpuMs, 3),
                        logical_gib_s = Math.Round((resSame.RetainedRawBytes / (1024.0 * 1024.0 * 1024.0)) / Math.Max(resSame.ElapsedMs / 1000.0, 1e-9), 3),
                        gc_missing_dict_rejected = missingRejected,
                        gc_wrong_dict_rejected = wrongRejected,
                    });
                    repackGcRows.Add(new
                    {
                        suite = suiteName,
                        scenario = "cross-dict-forced-rewrite",
                        groups_copied = resDiff.GroupsCopied,
                        groups_rewritten = resDiff.GroupsRewritten,
                        wall_ms = Math.Round(resDiff.ElapsedMs, 3),
                        cpu_ms = Math.Round(resDiff.CpuMs, 3),
                        logical_gib_s = Math.Round((resDiff.RetainedRawBytes / (1024.0 * 1024.0 * 1024.0)) / Math.Max(resDiff.ElapsedMs / 1000.0, 1e-9), 3),
                    });
                    repackGcRows.Add(new
                    {
                        suite = suiteName,
                        scenario = "drop-dict-to-nodict-rewrite",
                        groups_copied = resDrop.GroupsCopied,
                        groups_rewritten = resDrop.GroupsRewritten,
                        wall_ms = Math.Round(resDrop.ElapsedMs, 3),
                        cpu_ms = Math.Round(resDrop.CpuMs, 3),
                        logical_gib_s = Math.Round((resDrop.RetainedRawBytes / (1024.0 * 1024.0 * 1024.0)) / Math.Max(resDrop.ElapsedMs / 1000.0, 1e-9), 3),
                    });

                    File.Delete(srcVwPath);
                    File.Delete(dstSame);
                    File.Delete(dstDiff);
                    File.Delete(dstDrop);
                }
            }

            var report = new
            {
                phase = "REPO_COMP_002_DICT_AGING_HOLDOUT",
                timestamp_utc = DateTime.UtcNow.ToString("O"),
                runtime = RuntimeInformation.FrameworkDescription,
                os = RuntimeInformation.OSDescription,
                arch = RuntimeInformation.ProcessArchitecture.ToString(),
                zstdsharp_version = typeof(DictBuilder).Assembly.GetName().Version?.ToString(),
                zstdsharp_apis = new[]
                {
                    "ZstdSharp.DictBuilder.TrainFromBuffer(IEnumerable<byte[]>, int)",
                    "ZstdSharp.DictBuilder.TrainFromBufferFastCover(IEnumerable<byte[]>, int, int)",
                    "ZstdSharp.Compressor.LoadDictionary(ReadOnlySpan<byte>)",
                    "ZstdSharp.Decompressor.LoadDictionary(ReadOnlySpan<byte>)",
                },
                train_versions = "v1..v3",
                eval_versions = EvalVersions,
                default_dict_capacity = DefaultDictCapacity,
                max_training_sample_bytes = MaxTrainingSampleBytes,
                training = trainingRows,
                holdout = holdoutRows,
                cross_family_mismatch = crossFamilyRows,
                dict_size_and_algorithm_sweep = sizeSweepRows,
                repack_and_gc = repackGcRows,
                retained_files = retainedFiles,
            };

            string reportPath = Path.Combine(outputDir, "comp002-results.json");
            File.WriteAllText(reportPath, JsonSerializer.Serialize(report, JsonOpts));
            Console.WriteLine($"REPO-COMP-002 complete: {holdoutRows.Count} holdout rows, {retainedFiles.Count} retained images -> {reportPath}");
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
}
