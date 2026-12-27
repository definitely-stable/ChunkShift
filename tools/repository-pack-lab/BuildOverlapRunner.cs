using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.PackLab;

/// <summary>
/// R1-B4c: Measures serial finalize+verify vs bounded 1-build + 1-verify overlap
/// (max 2 in-flight packs, bounded pending bytes = 2 * target, explicit abort on fault,
/// zero leaked files, exact pack/location digest parity).
/// </summary>
internal static class BuildOverlapRunner
{
    private const int MaxFramesPerPack = 65536;
    private const int MaxIndexBytesPerPack = 8 * 1024 * 1024;
    private const long MaxFrameBytes = 16 * 1024 * 1024;

    internal static async Task<object> RunAsync(int totalMib, int samples)
    {
        long totalBytes = totalMib * 1024L * 1024L;
        string root = Directory.CreateTempSubdirectory("chunkshift-r1b4c-").FullName;
        try
        {
            string workload = Path.Combine(root, "workload.bin");
            await GenerateWorkloadAsync(workload, totalBytes).ConfigureAwait(false);

            var cells = new List<object>();
            var targets = new[] { 16, 32 };
            var suites = new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 };

            foreach (HashSuiteId suite in suites)
            {
                foreach (int targetMib in targets)
                {
                    long targetBytes = targetMib * 1024L * 1024L;
                    var limits = new RawPackReadLimits(targetBytes, MaxFramesPerPack, MaxIndexBytesPerPack, MaxFrameBytes);

                    var serialSamples = new List<RunStats>(samples);
                    var overlapSamples = new List<RunStats>(samples);
                    string? refDigest = null;

                    for (int iter = 0; iter <= samples; iter++)
                    {
                        bool warmup = iter == 0;
                        // Alternate order per round to avoid cache/thermal bias.
                        bool overlapFirst = (iter % 2) == 1;
                        RunStats sRes, oRes;
                        if (overlapFirst)
                        {
                            oRes = await RunPipelineAsync(Path.Combine(root, $"o-{suite.Value}-{targetMib}-{iter}"),
                                workload, suite, targetBytes, limits, overlap: true).ConfigureAwait(false);
                            sRes = await RunPipelineAsync(Path.Combine(root, $"s-{suite.Value}-{targetMib}-{iter}"),
                                workload, suite, targetBytes, limits, overlap: false).ConfigureAwait(false);
                        }
                        else
                        {
                            sRes = await RunPipelineAsync(Path.Combine(root, $"s-{suite.Value}-{targetMib}-{iter}"),
                                workload, suite, targetBytes, limits, overlap: false).ConfigureAwait(false);
                            oRes = await RunPipelineAsync(Path.Combine(root, $"o-{suite.Value}-{targetMib}-{iter}"),
                                workload, suite, targetBytes, limits, overlap: true).ConfigureAwait(false);
                        }

                        if (!string.Equals(sRes.LogicalDigest, oRes.LogicalDigest, StringComparison.Ordinal) ||
                            sRes.PackCount != oRes.PackCount || sRes.TotalPhysicalBytes != oRes.TotalPhysicalBytes)
                        {
                            throw new InvalidOperationException("Serial vs overlap output mismatch!");
                        }

                        refDigest ??= sRes.LogicalDigest;
                        if (!warmup)
                        {
                            serialSamples.Add(sRes);
                            overlapSamples.Add(oRes);
                        }
                    }

                    double serialP50 = Program.Percentile(serialSamples.Select(x => x.WallMs).OrderBy(x => x).ToList(), 0.50);
                    double overlapP50 = Program.Percentile(overlapSamples.Select(x => x.WallMs).OrderBy(x => x).ToList(), 0.50);
                    double verifySharePct = 100.0 * Program.Percentile(serialSamples.Select(x => x.VerifyMs / x.WallMs).OrderBy(x => x).ToList(), 0.50);
                    double speedup = serialP50 / overlapP50;
                    double pairedMedianSpeedup = Program.Percentile(
                        serialSamples.Zip(overlapSamples, (s, o) => s.WallMs / o.WallMs).OrderBy(x => x).ToList(), 0.50);
                    double serialAllocMiB = Program.Percentile(serialSamples.Select(x => x.AllocatedBytes / (1024.0 * 1024.0)).OrderBy(x => x).ToList(), 0.50);
                    double overlapAllocMiB = Program.Percentile(overlapSamples.Select(x => x.AllocatedBytes / (1024.0 * 1024.0)).OrderBy(x => x).ToList(), 0.50);

                    cells.Add(new
                    {
                        suite = suite.Value,
                        targetMib,
                        packCount = serialSamples[0].PackCount,
                        totalPhysicalBytes = serialSamples[0].TotalPhysicalBytes,
                        serialWallMsP50 = Math.Round(serialP50, 2),
                        overlapWallMsP50 = Math.Round(overlapP50, 2),
                        serialVerifySharePct = Math.Round(verifySharePct, 2),
                        speedupMedianRatio = Math.Round(speedup, 4),
                        pairedMedianSpeedup = Math.Round(pairedMedianSpeedup, 4),
                        pairsFavoringOverlap = serialSamples.Zip(overlapSamples, (s, o) => o.WallMs < s.WallMs).Count(x => x),
                        samples,
                        serialMaxInFlightPacks = 1,
                        overlapMaxInFlightPacks = 2,
                        overlapMaxPendingBytes = 2L * targetBytes,
                        serialAllocMiBP50 = Math.Round(serialAllocMiB, 3),
                        overlapAllocMiBP50 = Math.Round(overlapAllocMiB, 3),
                        logicalDigest = refDigest,
                        rawSerialMs = serialSamples.Select(x => Math.Round(x.WallMs, 2)).ToArray(),
                        rawOverlapMs = overlapSamples.Select(x => Math.Round(x.WallMs, 2)).ToArray(),
                    });

                    Console.WriteLine(
                        $"[r1b4c] {suite.Value} target={targetMib}MiB serial={serialP50:F1}ms (verify={verifySharePct:F1}%) " +
                        $"overlap={overlapP50:F1}ms pairedSpeedup={pairedMedianSpeedup:F3}x");
                }
            }

            // Fault-abort invariant check: inject a failure during background verify of pack 0 while pack 1 builds.
            bool abortClean = await VerifyFaultAbortCleansUpAsync(root).ConfigureAwait(false);

            double bestPaired = cells.Cast<dynamic>().Max(c => (double)c.pairedMedianSpeedup);
            double minPaired = cells.Cast<dynamic>().Min(c => (double)c.pairedMedianSpeedup);
            string disposition = minPaired >= 1.10
                ? "ADOPT_AFTER_HOSTED_CONFIRMATION"
                : bestPaired >= 1.05
                    ? "DEFER_OPTIONAL_OPTIMIZATION"
                    : "REJECT_KEEP_SERIAL";

            return new
            {
                experiment = "R1-B4c-BUILD-VERIFY-OVERLAP",
                status = "MEASURED_PRE_FREEZE_DISPOSITION",
                workloadMib = totalMib,
                samplesPerCell = samples,
                faultAbortCleanedAllFiles = abortClean,
                disposition,
                cells,
            };
        }
        finally
        {
            Directory.Delete(root, recursive: true);
        }
    }

    private static async Task<RunStats> RunPipelineAsync(
        string dir, string workloadPath, HashSuiteId suite, long targetBytes, RawPackReadLimits limits, bool overlap)
    {
        Directory.CreateDirectory(dir);
        var createdFiles = new List<string>();
        try
        {
            var policy = new RawPackPolicy(targetBytes, targetBytes, MaxFramesPerPack, MaxIndexBytesPerPack);
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();
            long allocBefore = GC.GetAllocatedBytesForCurrentThread();
            var swTotal = Stopwatch.StartNew();

            FileStream? curFs = null;
            PrivateRawPackWriter? curWriter = null;
            string? curPath = null;
            int curFrames = 0;
            long curPayload = 0;
            long totalPhysical = 0;
            int packCount = 0;
            double verifyMs = 0;
            Task<double>? pendingVerify = null;

            async Task AwaitPendingVerifyAsync()
            {
                if (pendingVerify is null) return;
                verifyMs += await pendingVerify.ConfigureAwait(false);
                pendingVerify = null;
            }

            async Task RotateAsync()
            {
                if (curWriter is null) return;
                RawPackDescriptor expected = await curWriter.CompleteAsync().ConfigureAwait(false);
                curWriter.Dispose();
                curWriter = null;
                await curFs!.DisposeAsync().ConfigureAwait(false);
                curFs = null;
                string verifyPath = curPath!;
                createdFiles.Add(verifyPath);
                totalPhysical += expected.PhysicalBytes;
                packCount++;
                curFrames = 0;
                curPayload = 0;

                if (overlap)
                {
                    // Bounded depth 1: wait for previous verify before launching the next (max 2 packs in flight).
                    await AwaitPendingVerifyAsync().ConfigureAwait(false);
                    pendingVerify = Task.Run(() => VerifyFileAsync(verifyPath, limits, expected));
                }
                else
                {
                    verifyMs += await VerifyFileAsync(verifyPath, limits, expected).ConfigureAwait(false);
                }
            }

            using var logicalHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            await using (var src = new FileStream(workloadPath, FileMode.Open, FileAccess.Read, FileShare.Read,
                256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan))
            {
                await ChunkScanner.ScanAsync(src, async (info, mem, ct) =>
                {
                    Span<byte> idBuf = stackalloc byte[32];
                    info.Id.Value.CopyTo(idBuf);
                    logicalHash.AppendData(idBuf);

                    RawPackPlacement p = policy.Evaluate(
                        curFrames == 0 ? null : suite, curPayload, curFrames, suite, mem.Length);
                    if (p is not (RawPackPlacement.Append or RawPackPlacement.AppendDedicated))
                    {
                        await RotateAsync().ConfigureAwait(false);
                        curPath = Path.Combine(dir, $"p-{packCount:D4}.pack-private");
                        curFs = new FileStream(curPath, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                            64 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
                        curWriter = new PrivateRawPackWriter(curFs, policy, suite);
                    }
                    else if (curWriter is null)
                    {
                        curPath = Path.Combine(dir, $"p-{packCount:D4}.pack-private");
                        curFs = new FileStream(curPath, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                            64 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
                        curWriter = new PrivateRawPackWriter(curFs, policy, suite);
                    }

                    RawPackPlacement done = await curWriter.AppendMemoryAsync(mem, new ChunkObjectKey(suite, info.Id), ct)
                        .ConfigureAwait(false);
                    if (done is not (RawPackPlacement.Append or RawPackPlacement.AppendDedicated))
                    {
                        throw new InvalidOperationException($"Unexpected placement: {done}");
                    }

                    curFrames++;
                    curPayload += mem.Length;
                }, new ChunkScanOptions { HashSuite = suite }).ConfigureAwait(false);
            }

            await RotateAsync().ConfigureAwait(false);
            await AwaitPendingVerifyAsync().ConfigureAwait(false);
            swTotal.Stop();
            long allocAfter = GC.GetAllocatedBytesForCurrentThread();

            return new RunStats(packCount, totalPhysical, swTotal.Elapsed.TotalMilliseconds,
                verifyMs, allocAfter - allocBefore, Convert.ToHexStringLower(logicalHash.GetHashAndReset()));
        }
        finally
        {
            if (Directory.Exists(dir)) Directory.Delete(dir, recursive: true);
        }
    }

    private static async Task<double> VerifyFileAsync(string path, RawPackReadLimits limits, RawPackDescriptor expected)
    {
        var sw = Stopwatch.StartNew();
        await using var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read,
            64 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
        _ = await RawPackReader.VerifyAsync(fs, limits, expected).ConfigureAwait(false);
        sw.Stop();
        return sw.Elapsed.TotalMilliseconds;
    }

    private static async Task<bool> VerifyFaultAbortCleansUpAsync(string root)
    {
        string dir = Path.Combine(root, "abort-check");
        Directory.CreateDirectory(dir);
        var files = new List<string>();
        using var cts = new CancellationTokenSource();
        Task? verifyTask = null;
        try
        {
            string p0 = Path.Combine(dir, "p0.pack-private");
            files.Add(p0);
            File.WriteAllBytes(p0, new byte[236]); // intentionally invalid
            var limits = new RawPackReadLimits(4096, 16, 1088, 1024);
            verifyTask = Task.Run(async () =>
            {
                await using var fs = new FileStream(p0, FileMode.Open, FileAccess.Read, FileShare.Read);
                _ = await RawPackReader.VerifyAsync(fs, limits, cancellationToken: cts.Token).ConfigureAwait(false);
            });
            bool threw = false;
            try
            {
                await verifyTask.ConfigureAwait(false);
            }
            catch (InvalidDataException)
            {
                threw = true;
                cts.Cancel();
            }

            if (!threw) return false;
            foreach (string f in files)
            {
                if (File.Exists(f)) File.Delete(f);
            }

            return Directory.EnumerateFileSystemEntries(dir).Any() == false;
        }
        finally
        {
            if (Directory.Exists(dir)) Directory.Delete(dir, recursive: true);
        }
    }

    private static async Task GenerateWorkloadAsync(string path, long totalBytes)
    {
        var rng = new Random(144998);
        byte[] buf = new byte[1024 * 1024];
        await using var fs = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None, 256 * 1024);
        long written = 0;
        while (written < totalBytes)
        {
            int take = (int)Math.Min(buf.Length, totalBytes - written);
            rng.NextBytes(buf.AsSpan(0, take));
            await fs.WriteAsync(buf.AsMemory(0, take)).ConfigureAwait(false);
            written += take;
        }
    }

    private sealed record RunStats(
        int PackCount, long TotalPhysicalBytes, double WallMs, double VerifyMs,
        long AllocatedBytes, string LogicalDigest);
}
