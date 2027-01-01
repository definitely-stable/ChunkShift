using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

internal static partial class Program
{
    // Both arms prepare the same records and compare both outputs in every
    // process. Zero sessions exercises just this witness, without timing.
    private static async Task MatchedAsync(
        string path, string mode, HashSuiteId suite, bool bidx, int sessions, string runId)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(sessions);
        Require(mode is "ready" or "create", "Expected ready or create");
        byte[] content = await File.ReadAllBytesAsync(path);
        string inputSha256 = Convert.ToHexString(SHA256.HashData(content));
        Pair[] pairs = await ScanPairsAsync(content, suite);
        Require(content.Length switch
        {
            1 << 20 => pairs.Length is >= 1 and <= 64,
            384 << 20 => pairs.Length > Capacity,
            _ => false,
        }, "Expected a short 1 MiB or multi-block 384 MiB input");

        var options = new ManifestCreationOptions { HashSuite = suite, IncludeBlockIndex = bidx };
        var (expected, calls, sha256) = await CheckMatchedAsync(content, pairs, suite, bidx, options);
        using var output = new WindowStream(pairs.Length);
        int warmup = Math.Min(mode == "ready" ? 8 : 1, sessions);
        int idleMs = sessions == 0 ? 0 : 1000;
        Snapshot? before = null, after = null, idle = null;
        double? wallSeconds = null, cpuSeconds = null, idleSeconds = null;
        long? allocatedBytes = null;
        if (sessions > 0)
        {
            await BatchAsync(warmup);
            using var process = Process.GetCurrentProcess();
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();
            before = Snapshot.Take(process);
            long cpuBefore = process.TotalProcessorTime.Ticks;
            long allocatedBefore = GC.GetTotalAllocatedBytes(precise: true);
            long start = Stopwatch.GetTimestamp();
            await BatchAsync(sessions);
            long finish = Stopwatch.GetTimestamp();
            long allocatedAfter = GC.GetTotalAllocatedBytes(precise: true);
            long cpuAfter = process.TotalProcessorTime.Ticks;
            after = Snapshot.Take(process);
            long idleStart = Stopwatch.GetTimestamp();
            await Task.Delay(idleMs);
            idle = Snapshot.Take(process);
            idleSeconds = Stopwatch.GetElapsedTime(idleStart).TotalSeconds;
            wallSeconds = Stopwatch.GetElapsedTime(start, finish).TotalSeconds;
            cpuSeconds = (cpuAfter - cpuBefore) / (double)TimeSpan.TicksPerSecond;
            allocatedBytes = allocatedAfter - allocatedBefore;
        }

        GC.KeepAlive(content);
        GC.KeepAlive(pairs);
        GC.KeepAlive(output);
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            RunId = runId, Runtime = RuntimeInformation.FrameworkDescription,
            Architecture = RuntimeInformation.ProcessArchitecture.ToString(),
            Environment.ProcessorCount, Suite = suite.Value, Bidx = bidx,
            Mode = mode, Input = Path.GetFileName(path), InputSha256 = inputSha256,
            Count = pairs.Length, Sessions = sessions, Warmup = warmup, PairPeriod = pairs.Length,
            CallsPerSession = calls, BytesPerSession = expected.PhysicalLength,
            expected.ContentLength, expected.ChunkBlockCount, CheckedBytes = true, Sha256 = sha256,
            ManifestId = expected.ManifestId.ToString(), FileDigest = expected.FileDigest.ToHexLower(),
            WallSeconds = wallSeconds, CpuSeconds = cpuSeconds, AllocatedBytes = allocatedBytes,
            Before = before, After = after, IdleMs = idleMs, IdleSeconds = idleSeconds, Idle = idle,
        }));

        async Task BatchAsync(int size)
        {
            for (int i = 0; i < size; i++)
            {
                output.ResetCounters();
                var result = mode == "ready"
                    ? await WritePairsAsync(output, pairs, suite, bidx)
                    : await CreateMatchedAsync(output, content, options);
                Require(result == expected && calls == output.Calls &&
                    (ulong)output.Bytes == expected.PhysicalLength, "Matched writer output changed");
            }
        }
    }

    private static async Task<Pair[]> ScanPairsAsync(byte[] content, HashSuiteId suite)
    {
        using var input = new MemoryStream(content, writable: false);
        var pairs = new List<Pair>();
        long offset = 0;
        await ChunkScanner.ScanAsync(input, (chunk, data, _) =>
        {
            Require(chunk.Index == pairs.Count && chunk.Offset == offset &&
                chunk.Length > 0 && chunk.Length == data.Length, "Noncontiguous scan");
            pairs.Add(new Pair(chunk.Id, checked((uint)chunk.Length)));
            offset = checked(offset + chunk.Length);
            return ValueTask.CompletedTask;
        }, new ChunkScanOptions { HashSuite = suite });
        Require(input.Position == content.Length && offset == content.Length, "Incomplete scan");
        return pairs.ToArray();
    }

    private static async Task<CsmWriteResult> WritePairsAsync(
        Stream output, Pair[] pairs, HashSuiteId suite, bool bidx)
    {
        using var writer = await OpenAsync(output, suite, bidx);
        foreach (var pair in pairs)
        {
            await writer.AppendAsync(pair.Id, pair.Length, CancellationToken.None);
        }
        return await writer.CompleteAsync(CancellationToken.None);
    }

    private static async Task<CsmWriteResult> CreateMatchedAsync(
        Stream output, byte[] content, ManifestCreationOptions options)
    {
        using var input = new MemoryStream(content, writable: false);
        var info = await ChunkManifest.CreateAsync(input, output, options);
        Require(input.Position == content.Length, "Incomplete Create");
        return new CsmWriteResult(
            info.HashSuite, info.ProfileId, info.ProfileFingerprint, info.ManifestId, info.FileDigest,
            checked((ulong)info.ChunkCount), checked((ulong)info.ContentLength),
            checked((ulong)info.PhysicalLength), checked((ulong)info.ChunkBlockCount), info.HasBlockIndex);
    }

    private static async Task<(CsmWriteResult Result, long Calls, string Sha256)> CheckMatchedAsync(
        byte[] content, Pair[] pairs, HashSuiteId suite, bool bidx, ManifestCreationOptions options)
    {
        int blocks = checked((pairs.Length + Capacity - 1) / Capacity);
        // Fixed sections fit in 1 KiB. Each CBLK adds 44 B and at most
        // one 16 B BIDX entry in addition to the 36 B per record.
        int limit = checked(1024 + 60 * blocks + 36 * pairs.Length);
        using var ready = new CapturedManifest(limit);
        using var full = new CapturedManifest(limit);
        var expected = await WritePairsAsync(ready, pairs, suite, bidx);
        var created = await CreateMatchedAsync(full, content, options);
        Require(expected == created && expected.HashSuite == suite && expected.HasBlockIndex == bidx &&
            expected.ChunkCount == (ulong)pairs.Length && expected.ChunkBlockCount == (ulong)blocks &&
            expected.ContentLength == (ulong)content.Length && expected.PhysicalLength == (ulong)ready.Length &&
            ready.Length == full.Length && ready.Calls > 0 && ready.Calls == full.Calls,
            "Ready records and Create disagree");
        int bytes = checked((int)ready.Length);
        Require(ready.GetBuffer().AsSpan(0, bytes).SequenceEqual(full.GetBuffer().AsSpan(0, bytes)),
            "Different CSM bytes");
        ready.Position = 0;
        await VerifyAsync(ready, expected, pairs.Length, pairs);
        return (expected, ready.Calls, Convert.ToHexString(SHA256.HashData(ready.GetBuffer().AsSpan(0, bytes))));
    }

    // Preflight only. The timed loop always uses the same WindowStream.
    private sealed class CapturedManifest(int limit) : MemoryStream(limit)
    {
        internal long Calls { get; private set; }

        public override ValueTask WriteAsync(
            ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            Require(buffer.Length <= Capacity - Position, "Witness exceeded its fixed bound");
            Calls++;
            return base.WriteAsync(buffer, cancellationToken);
        }
    }
}
