using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.PackLab;

internal static class PackSizeMatrixRunner
{
    private static readonly int[] TargetMibValues = [16, 32, 64, 128];
    private const int RandomReadProbes = 256;
    private const int MaxFramesPerPack = 65536;
    private const int MaxIndexBytesPerPack = 8 * 1024 * 1024;
    private const long MaxFrameBytes = 16 * 1024 * 1024;

    internal static async Task<object> RunAsync(int totalMib, int samples)
    {
        long totalBytes = totalMib * 1024L * 1024L;
        string workRoot = Directory.CreateTempSubdirectory("chunkshift-pack-matrix-").FullName;
        try
        {
            // Build deterministic multi-kind workload file once (code/text + structured binary + incompressible random).
            string workloadPath = Path.Combine(workRoot, "workload.bin");
            string workloadSha256 = await GenerateWorkloadAsync(workloadPath, totalBytes).ConfigureAwait(false);

            var cells = new List<object>();
            var suites = new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 };
            foreach (HashSuiteId suite in suites)
            {
                // Chunk once with real Core ChunkScanner to lock exact ChunkIds and verify equivalence across all targets.
                var chunks = await ScanWorkloadChunksAsync(workloadPath, suite).ConfigureAwait(false);
                string logicalSequenceSha = ComputeSequenceDigest(chunks);

                foreach (int targetMib in TargetMibValues)
                {
                    long targetBytes = targetMib * 1024L * 1024L;
                    var limits = new RawPackReadLimits(
                        targetBytes, MaxFramesPerPack, MaxIndexBytesPerPack, MaxFrameBytes);

                    // 1 warmup + N measured samples.
                    var measured = new List<SampleMetrics>(samples);
                    string? baselinePackLayoutDigest = null;
                    int packCount = 0;
                    long totalPhysical = 0;
                    long totalPayload = 0;
                    long totalIndexBytes = 0;
                    long totalFixedBytes = 0;
                    int minFrames = int.MaxValue;
                    int maxFrames = 0;

                    for (int iter = 0; iter <= samples; iter++)
                    {
                        bool isWarmup = iter == 0;
                        string iterDir = Path.Combine(workRoot, $"run-{suite.Value}-{targetMib}-{iter}");
                        Directory.CreateDirectory(iterDir);
                        try
                        {
                            SampleMetrics m = await RunOneAsync(
                                iterDir, workloadPath, suite, targetBytes, limits, chunks).ConfigureAwait(false);

                            if (!string.Equals(m.SequenceDigest, logicalSequenceSha, StringComparison.Ordinal))
                            {
                                throw new InvalidOperationException("Chunk sequence digest diverged!");
                            }

                            baselinePackLayoutDigest ??= m.OutputContentDigest;
                            if (!string.Equals(baselinePackLayoutDigest, m.OutputContentDigest, StringComparison.Ordinal))
                            {
                                throw new InvalidOperationException("Pack content digest diverged across samples!");
                            }

                            if (!isWarmup)
                            {
                                measured.Add(m);
                                packCount = m.PackCount;
                                totalPhysical = m.TotalPhysicalBytes;
                                totalPayload = m.TotalPayloadBytes;
                                totalIndexBytes = m.TotalIndexBytes;
                                totalFixedBytes = m.TotalFixedBytes;
                                minFrames = m.MinFramesPerPack;
                                maxFrames = m.MaxFramesPerPack;
                            }
                        }
                        finally
                        {
                            Directory.Delete(iterDir, recursive: true);
                        }
                    }

                    double ingestP50Ms = Median(measured.Select(x => x.IngestMs));
                    double ingestP95Ms = P95(measured.Select(x => x.IngestMs));
                    double ingestGibPerSec = (totalPayload / (1024.0 * 1024.0 * 1024.0)) / (ingestP50Ms / 1000.0);
                    double finalizeP50Ms = Median(measured.SelectMany(x => x.FinalizeMsList));
                    double finalizeP95Ms = P95(measured.SelectMany(x => x.FinalizeMsList));
                    double randReadP50Us = Median(measured.SelectMany(x => x.RandomReadUsList));
                    double randReadP95Us = P95(measured.SelectMany(x => x.RandomReadUsList));
                    double restoreP50Ms = Median(measured.Select(x => x.RestoreMs));
                    double restoreP95Ms = P95(measured.Select(x => x.RestoreMs));
                    double restoreGibPerSec = (totalPayload / (1024.0 * 1024.0 * 1024.0)) / (restoreP50Ms / 1000.0);
                    double rebuildP50Ms = Median(measured.Select(x => x.RebuildMs));
                    double rebuildP95Ms = P95(measured.Select(x => x.RebuildMs));
                    double rebuildGibPerSec = (totalPhysical / (1024.0 * 1024.0 * 1024.0)) / (rebuildP50Ms / 1000.0);
                    double rebuildAccelP50Ms = Median(measured.Select(x => x.VerifyAccelCrcMs));
                    double rebuildAccelGibPerSec = (totalPhysical / (1024.0 * 1024.0 * 1024.0)) / (rebuildAccelP50Ms / 1000.0);
                    double allocMiBP50 = Median(measured.Select(x => x.IngestAllocatedBytes / (1024.0 * 1024.0)));
                    double peakWorkingSetMiB = measured.Max(x => x.PeakWorkingSetBytes / (1024.0 * 1024.0));
                    double indexBytesPerChunk = (double)totalIndexBytes / chunks.Count;
                    double totalOverheadBytesPerChunk = (double)(totalIndexBytes + totalFixedBytes) / chunks.Count;
                    double writeAmp = (double)totalPhysical / totalPayload;

                    cells.Add(new
                    {
                        suite = suite.Value,
                        targetMib,
                        samples,
                        workloadLogicalBytes = totalPayload,
                        chunkCount = chunks.Count,
                        packCount,
                        minFramesPerPack = minFrames,
                        maxFramesPerPack = maxFrames,
                        totalPhysicalBytes = totalPhysical,
                        totalIndexBytes,
                        totalFixedBytes,
                        overheadBytes = totalIndexBytes + totalFixedBytes,
                        overheadPct = 100.0 * (totalIndexBytes + totalFixedBytes) / totalPayload,
                        indexBytesPerChunk = Math.Round(indexBytesPerChunk, 3),
                        totalOverheadBytesPerChunk = Math.Round(totalOverheadBytesPerChunk, 3),
                        writeAmplification = Math.Round(writeAmp, 6),
                        frameCeilingUtilizationPct = Math.Round(100.0 * maxFrames / MaxFramesPerPack, 3),
                        indexCeilingUtilizationPct = Math.Round(100.0 * (maxFrames * RawPackLayout.IndexBytesPerFrame) / MaxIndexBytesPerPack, 3),
                        ingestMsP50 = Math.Round(ingestP50Ms, 3),
                        ingestMsP95 = Math.Round(ingestP95Ms, 3),
                        ingestGibPerSecP50 = Math.Round(ingestGibPerSec, 4),
                        finalizeMsP50 = Math.Round(finalizeP50Ms, 3),
                        finalizeMsP95 = Math.Round(finalizeP95Ms, 3),
                        randomReadUsP50 = Math.Round(randReadP50Us, 2),
                        randomReadUsP95 = Math.Round(randReadP95Us, 2),
                        sequentialRestoreMsP50 = Math.Round(restoreP50Ms, 3),
                        sequentialRestoreMsP95 = Math.Round(restoreP95Ms, 3),
                        sequentialRestoreGibPerSecP50 = Math.Round(restoreGibPerSec, 4),
                        rebuildPortableCrcMsP50 = Math.Round(rebuildP50Ms, 3),
                        rebuildPortableCrcMsP95 = Math.Round(rebuildP95Ms, 3),
                        rebuildPortableCrcGibPerSecP50 = Math.Round(rebuildGibPerSec, 4),
                        verifyAccelCrcMsP50 = Math.Round(rebuildAccelP50Ms, 3),
                        verifyAccelCrcGibPerSecP50 = Math.Round(rebuildAccelGibPerSec, 4),
                        acceleratedCrcBackend = RawPackCrc32C.AcceleratedBackend,
                        ingestAllocatedMiBP50 = Math.Round(allocMiBP50, 3),
                        peakWorkingSetMiB = Math.Round(peakWorkingSetMiB, 3),
                        sequenceDigest = logicalSequenceSha,
                        outputContentDigest = baselinePackLayoutDigest,
                        rawIngestSamplesMs = measured.Select(x => Math.Round(x.IngestMs, 3)).ToArray(),
                        rawRebuildSamplesMs = measured.Select(x => Math.Round(x.RebuildMs, 3)).ToArray(),
                        rawRestoreSamplesMs = measured.Select(x => Math.Round(x.RestoreMs, 3)).ToArray(),
                    });

                    Console.WriteLine(
                        $"[pack-matrix] {suite.Value} target={targetMib}MiB packs={packCount} " +
                        $"ingest={ingestGibPerSec:F3} GiB/s rebuild={rebuildGibPerSec:F3} (accelCrc={rebuildAccelGibPerSec:F3}) GiB/s " +
                        $"restore={restoreGibPerSec:F3} GiB/s idx={indexBytesPerChunk:F1}B/chunk finalize={finalizeP50Ms:F2}ms");
                }
            }

            return new
            {
                experiment = "REPO-PACK-001",
                status = "PROVISIONAL_PRE_FREEZE_MEASUREMENT",
                environment = new
                {
                    os = System.Runtime.InteropServices.RuntimeInformation.OSDescription,
                    arch = System.Runtime.InteropServices.RuntimeInformation.ProcessArchitecture.ToString(),
                    framework = System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription,
                    logicalProcessors = Environment.ProcessorCount,
                    crcAcceleratedBackend = RawPackCrc32C.AcceleratedBackend,
                },
                workloadBytes = totalBytes,
                workloadSha256,
                samplesPerCell = samples,
                warmupPerCell = 1,
                hardCeilings = new
                {
                    maxFramesPerPack = MaxFramesPerPack,
                    maxIndexBytesPerPack = MaxIndexBytesPerPack,
                    maxFrameBytes = MaxFrameBytes,
                },
                cells,
            };
        }
        finally
        {
            Directory.Delete(workRoot, recursive: true);
        }
    }

    private static async Task<SampleMetrics> RunOneAsync(
        string iterDir,
        string workloadPath,
        HashSuiteId suite,
        long targetBytes,
        RawPackReadLimits limits,
        List<ChunkSlice> chunks)
    {
        var policy = new RawPackPolicy(targetBytes, targetBytes, MaxFramesPerPack, MaxIndexBytesPerPack);
        var packPaths = new List<string>();
        var packIds = new List<RawPackId>();
        var finalizeMsList = new List<double>();
        long totalPhysical = 0;
        long totalPayload = 0;
        long totalIndex = 0;
        long totalFixed = 0;
        int minFrames = int.MaxValue;
        int maxFrames = 0;

        GC.Collect();
        GC.WaitForPendingFinalizers();
        GC.Collect();
        long allocBefore = GC.GetAllocatedBytesForCurrentThread();
        var swIngest = Stopwatch.StartNew();

        // Build packs with direct ChunkScanner + PrivateRawPackWriter (owned/borrowed memory path)
        // to measure pure pack-target sensitivity with per-pack finalization timings.
        FileStream? currentFs = null;
        PrivateRawPackWriter? currentWriter = null;
        string? currentPath = null;
        int currentFrames = 0;
        long currentPayload = 0;

        async Task CloseCurrentAsync()
        {
            if (currentWriter is null) return;
            var swFin = Stopwatch.StartNew();
            RawPackDescriptor desc = await currentWriter.CompleteAsync().ConfigureAwait(false);
            swFin.Stop();
            finalizeMsList.Add(swFin.Elapsed.TotalMilliseconds);
            currentWriter.Dispose();
            currentWriter = null;
            await currentFs!.DisposeAsync().ConfigureAwait(false);
            currentFs = null;
            packPaths.Add(currentPath!);
            packIds.Add(desc.PackId);
            totalPhysical += desc.PhysicalBytes;
            int idxBytes = desc.FrameCount * RawPackLayout.IndexBytesPerFrame;
            totalIndex += idxBytes;
            totalFixed += RawPackLayout.FixedBytes;
            totalPayload += desc.PhysicalBytes - idxBytes - RawPackLayout.FixedBytes;
            minFrames = Math.Min(minFrames, desc.FrameCount);
            maxFrames = Math.Max(maxFrames, desc.FrameCount);
            currentFrames = 0;
            currentPayload = 0;
        }

        using var seqHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        using var contentHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        await using (var src = new FileStream(workloadPath, FileMode.Open, FileAccess.Read, FileShare.Read,
            256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan))
        {
            await ChunkScanner.ScanAsync(src, async (info, mem, ct) =>
            {
                var key = new ChunkObjectKey(suite, info.Id);
                Span<byte> idBuf = stackalloc byte[32];
                info.Id.Value.CopyTo(idBuf);
                seqHash.AppendData(idBuf);
                contentHash.AppendData(mem.Span);

                RawPackPlacement placement = policy.Evaluate(
                    currentFrames == 0 ? null : suite, currentPayload, currentFrames, suite, mem.Length);
                if (placement is not (RawPackPlacement.Append or RawPackPlacement.AppendDedicated))
                {
                    await CloseCurrentAsync().ConfigureAwait(false);
                    currentPath = Path.Combine(iterDir, $"pack-{packPaths.Count:D4}.pack-private");
                    currentFs = new FileStream(currentPath, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                        64 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
                    currentWriter = new PrivateRawPackWriter(currentFs, policy, suite);
                }
                else if (currentWriter is null)
                {
                    currentPath = Path.Combine(iterDir, $"pack-{packPaths.Count:D4}.pack-private");
                    currentFs = new FileStream(currentPath, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                        64 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
                    currentWriter = new PrivateRawPackWriter(currentFs, policy, suite);
                }

                RawPackPlacement done = await currentWriter.AppendMemoryAsync(mem, key, ct).ConfigureAwait(false);
                if (done is not (RawPackPlacement.Append or RawPackPlacement.AppendDedicated))
                {
                    throw new InvalidOperationException($"Unexpected placement: {done}");
                }

                currentFrames++;
                currentPayload += mem.Length;
            }, new ChunkScanOptions { HashSuite = suite }).ConfigureAwait(false);
        }

        await CloseCurrentAsync().ConfigureAwait(false);
        swIngest.Stop();
        long allocAfter = GC.GetAllocatedBytesForCurrentThread();
        long peakWs = Process.GetCurrentProcess().PeakWorkingSet64;

        // Destructive rebuild from packs alone (no derived metadata supplied)
        var rebuildLimits = new RawPackRebuildLimits(limits, 1024, 4L * 1024 * 1024 * 1024, 1_000_000);
        var swRebuild = Stopwatch.StartNew();
        RebuiltPhysicalIndex rebuilt = await RawPackRebuilder.RebuildAsync(packPaths, rebuildLimits).ConfigureAwait(false);
        swRebuild.Stop();

        var rebuiltLocs = rebuilt.GetLocations();
        if (rebuiltLocs.Length != chunks.Count)
        {
            throw new InvalidOperationException($"Rebuilt count {rebuiltLocs.Length} != expected {chunks.Count}");
        }

        // Accelerated CRC32C verification pass (same packs, explicit opt-in research path)
        var swAccel = Stopwatch.StartNew();
        var verifiedPacks = new List<VerifiedRawPack>(packPaths.Count);
        var pathByPackId = new Dictionary<RawPackId, string>();
        foreach (string p in packPaths)
        {
            await using var fs = new FileStream(p, FileMode.Open, FileAccess.Read, FileShare.Read,
                64 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
            VerifiedRawPack vp = await RawPackReader.VerifyWithCrcAsync(fs, limits, acceleratedCrc: true)
                .ConfigureAwait(false);
            verifiedPacks.Add(vp);
            pathByPackId[vp.Descriptor.PackId] = p;
        }
        swAccel.Stop();

        // Build lookup map pack -> VerifiedRawPack for random probes (simulate GlobalIndex lookup latency)
        var packByKey = new Dictionary<ChunkObjectKey, (string Path, VerifiedRawPack Pack)>(rebuiltLocs.Length);
        var packMap = verifiedPacks.ToDictionary(p => p.Descriptor.PackId, p => p);
        foreach (var loc in rebuiltLocs)
        {
            packByKey[loc.Key] = (pathByPackId[loc.PackId], packMap[loc.PackId]);
        }

        // Random single-chunk reads (256 deterministic probes)
        var probeRng = new Random(991144);
        var randReadUsList = new List<double>(RandomReadProbes);
        var openHandles = new Dictionary<string, FileStream>();
        try
        {
            for (int i = 0; i < RandomReadProbes; i++)
            {
                var target = chunks[probeRng.Next(chunks.Count)];
                var (path, vp) = packByKey[target.Key];
                if (!openHandles.TryGetValue(path, out var fs))
                {
                    fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read,
                        16 * 1024, FileOptions.Asynchronous | FileOptions.RandomAccess);
                    openHandles[path] = fs;
                }

                var swOne = Stopwatch.StartNew();
                byte[] bytes = await vp.ReadFrameAsync(fs, target.Key, target.Length).ConfigureAwait(false);
                swOne.Stop();
                if (bytes.Length != target.Length) throw new InvalidOperationException("Random read length mismatch.");
                randReadUsList.Add(swOne.Elapsed.TotalMicroseconds);
            }
        }
        finally
        {
            foreach (var fs in openHandles.Values) await fs.DisposeAsync().ConfigureAwait(false);
        }

        // Sequential restore in physical pack order
        using var restoreHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        var swRestore = Stopwatch.StartNew();
        for (int i = 0; i < packPaths.Count; i++)
        {
            var vp = verifiedPacks[i];
            await using var fs = new FileStream(packPaths[i], FileMode.Open, FileAccess.Read, FileShare.Read,
                64 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
            foreach (var loc in vp.GetLocations())
            {
                byte[] bytes = await vp.ReadFrameAsync(fs, loc.Key, (int)loc.Length).ConfigureAwait(false);
                restoreHash.AppendData(bytes);
            }
        }
        swRestore.Stop();

        string seqDigest = Convert.ToHexStringLower(seqHash.GetHashAndReset());
        string contentDigest = Convert.ToHexStringLower(contentHash.GetHashAndReset());
        string restoreDigest = Convert.ToHexStringLower(restoreHash.GetHashAndReset());
        if (!string.Equals(contentDigest, restoreDigest, StringComparison.Ordinal))
        {
            throw new InvalidOperationException("Sequential restore content digest mismatch!");
        }

        return new SampleMetrics(
            packPaths.Count,
            totalPhysical,
            totalPayload,
            totalIndex,
            totalFixed,
            minFrames,
            maxFrames,
            swIngest.Elapsed.TotalMilliseconds,
            finalizeMsList,
            randReadUsList,
            swRestore.Elapsed.TotalMilliseconds,
            swRebuild.Elapsed.TotalMilliseconds,
            swAccel.Elapsed.TotalMilliseconds,
            allocAfter - allocBefore,
            peakWs,
            seqDigest,
            contentDigest);
    }

    private static async Task<string> GenerateWorkloadAsync(string path, long totalBytes)
    {
        // Deterministic mix: 40% code/text-like, 35% structured binary, 25% incompressible random.
        // Ensures realistic FastCDC cut behavior AND no accidental duplicate chunks within one version.
        var rng = new Random(144001);
        byte[] block = new byte[1024 * 1024];
        using var sha = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        await using var fs = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None, 256 * 1024);
        long written = 0;
        int blockIdx = 0;
        while (written < totalBytes)
        {
            int take = (int)Math.Min(block.Length, totalBytes - written);
            int mode = blockIdx % 20;
            if (mode < 8)
            {
                // Text/source-like with unique block prefix/counter so chunks are unique.
                for (int i = 0; i < take; i++)
                {
                    int mod = i % 64;
                    block[i] = mod == 63 ? (byte)'\n' : (byte)('a' + ((i + blockIdx * 13 + (i / 64) * 7) % 26));
                }
                BitConverter.TryWriteBytes(block.AsSpan(0, 4), blockIdx);
                for (int pos = 0; pos < take; pos += 4096)
                {
                    BitConverter.TryWriteBytes(block.AsSpan(pos, Math.Min(4, take - pos)), blockIdx * 1000 + pos / 4096);
                }
            }
            else if (mode < 15)
            {
                // Structured binary records (16-byte structs with entropy fields).
                rng.NextBytes(block.AsSpan(0, take));
                for (int pos = 0; pos + 16 <= take; pos += 16)
                {
                    block[pos] = 0x42;
                    block[pos + 1] = 0x00;
                    block[pos + 2] = (byte)(blockIdx & 0xFF);
                    block[pos + 3] = 0x00;
                    block[pos + 8] = 0x00;
                    block[pos + 9] = 0x00;
                }
            }
            else
            {
                // Incompressible random.
                rng.NextBytes(block.AsSpan(0, take));
            }

            await fs.WriteAsync(block.AsMemory(0, take)).ConfigureAwait(false);
            sha.AppendData(block.AsSpan(0, take));
            written += take;
            blockIdx++;
        }

        return Convert.ToHexStringLower(sha.GetHashAndReset());
    }

    private static async Task<List<ChunkSlice>> ScanWorkloadChunksAsync(string path, HashSuiteId suite)
    {
        var list = new List<ChunkSlice>();
        await using var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read,
            256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
        await ChunkScanner.ScanAsync(fs, (info, mem, _) =>
        {
            list.Add(new ChunkSlice(new ChunkObjectKey(suite, info.Id), mem.Length));
            return ValueTask.CompletedTask;
        }, new ChunkScanOptions { HashSuite = suite }).ConfigureAwait(false);
        return list;
    }

    private static string ComputeSequenceDigest(List<ChunkSlice> chunks)
    {
        using var sha = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> buf = stackalloc byte[32];
        foreach (var c in chunks)
        {
            c.Key.ChunkId.Value.CopyTo(buf);
            sha.AppendData(buf);
        }

        return Convert.ToHexStringLower(sha.GetHashAndReset());
    }

    private static double Median(IEnumerable<double> values)
    {
        var s = values.OrderBy(x => x).ToList();
        return Program.Percentile(s, 0.50);
    }

    private static double P95(IEnumerable<double> values)
    {
        var s = values.OrderBy(x => x).ToList();
        return Program.Percentile(s, 0.95);
    }

    private readonly record struct ChunkSlice(ChunkObjectKey Key, int Length);

    private sealed record SampleMetrics(
        int PackCount,
        long TotalPhysicalBytes,
        long TotalPayloadBytes,
        long TotalIndexBytes,
        long TotalFixedBytes,
        int MinFramesPerPack,
        int MaxFramesPerPack,
        double IngestMs,
        List<double> FinalizeMsList,
        List<double> RandomReadUsList,
        double RestoreMs,
        double RebuildMs,
        double VerifyAccelCrcMs,
        long IngestAllocatedBytes,
        long PeakWorkingSetBytes,
        string SequenceDigest,
        string OutputContentDigest);
}
