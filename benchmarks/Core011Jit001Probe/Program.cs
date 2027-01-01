using System.Buffers.Binary;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using ChunkShift;
using ChunkShift.Primitives;

namespace Core011Jit001Probe;

internal static class Program
{
    private static int Main(string[] args)
    {
        long tMain = Stopwatch.GetTimestamp();

        if (args.Length is < 4 or > 6)
        {
            Console.Error.WriteLine(
                "usage: Core011Jit001Probe <file> <blake3|sha256> <scan|manifest> " +
                "<cold|steady-mem|steady-file> [warmupCalls] [measureCalls]");
            return 2;
        }

        string filePath = args[0];
        HashSuiteId suite = args[1] switch
        {
            "blake3" => HashSuiteIds.Blake3256V1,
            "sha256" => HashSuiteIds.Sha256V1,
            _ => throw new ArgumentException($"Unsupported suite '{args[1]}'."),
        };

        string op = args[2];
        string mode = args[3];
        int warmupCalls = args.Length >= 5 ? int.Parse(args[4], CultureInfo.InvariantCulture) : 0;
        int measureCalls = args.Length >= 6 ? int.Parse(args[5], CultureInfo.InvariantCulture) : 1;

        return mode switch
        {
            "cold" when op == "scan" => RunColdScan(filePath, suite, tMain),
            "cold" when op == "manifest" => RunColdManifest(filePath, suite, tMain),
            "steady-mem" when op == "manifest" => RunSteadyManifest(filePath, suite, inMemory: true, warmupCalls, measureCalls, tMain),
            "steady-file" when op == "manifest" => RunSteadyManifest(filePath, suite, inMemory: false, warmupCalls, measureCalls, tMain),
            "steady-mem" when op == "scan" => RunSteadyScan(filePath, suite, inMemory: true, warmupCalls, measureCalls, tMain),
            "steady-file" when op == "scan" => RunSteadyScan(filePath, suite, inMemory: false, warmupCalls, measureCalls, tMain),
            _ => throw new ArgumentException($"Unsupported op/mode '{op}'/'{mode}'."),
        };
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int RunColdScan(string filePath, HashSuiteId suite, long tMain)
    {
        var sink = new ScanSink();
        var options = new ChunkScanOptions { HashSuite = suite };

        using (var stream = new FileStream(
            filePath,
            FileMode.Open,
            FileAccess.Read,
            FileShare.Read,
            bufferSize: 0,
            FileOptions.SequentialScan))
        {
            ChunkScanner.ScanAsync(stream, sink.OnChunkAsync, options).GetAwaiter().GetResult();
        }

        long tDone = Stopwatch.GetTimestamp();
        long workingSet = Environment.WorkingSet;
        long allocated = GC.GetTotalAllocatedBytes(precise: false);
        long freq = Stopwatch.Frequency;

        string line = string.Create(
            CultureInfo.InvariantCulture,
            $"ok=1;kind=cold-scan;freq={freq};tMain={tMain};tFirst={sink.FirstChunkTick};tDone={tDone};" +
            $"chunks={sink.Count};bytes={sink.TotalBytes};firstLen={sink.FirstChunkLength};" +
            $"firstId={sink.FirstChunkId};fold={sink.Fold:x16};" +
            $"ws={workingSet};alloc={allocated};dyn={RuntimeFeature.IsDynamicCodeCompiled};" +
            $"fw={RuntimeInformation.FrameworkDescription};arch={RuntimeInformation.ProcessArchitecture}");
        Console.WriteLine(line);
        return 0;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int RunColdManifest(string filePath, HashSuiteId suite, long tMain)
    {
        var options = new ManifestCreationOptions { HashSuite = suite };
        ManifestInfo info;

        using (var stream = new FileStream(
            filePath,
            FileMode.Open,
            FileAccess.Read,
            FileShare.Read,
            bufferSize: 0,
            FileOptions.SequentialScan))
        {
            info = ChunkManifest.CreateAsync(stream, Stream.Null, options).GetAwaiter().GetResult();
        }

        long tDone = Stopwatch.GetTimestamp();
        long workingSet = Environment.WorkingSet;
        long allocated = GC.GetTotalAllocatedBytes(precise: false);
        long freq = Stopwatch.Frequency;

        string line = string.Create(
            CultureInfo.InvariantCulture,
            $"ok=1;kind=cold-manifest;freq={freq};tMain={tMain};tFirst=0;tDone={tDone};" +
            $"chunks={info.ChunkCount};bytes={info.ContentLength};phys={info.PhysicalLength};" +
            $"manifestId={info.ManifestId};fileDigest={info.FileDigest.ToHexLower()};" +
            $"ws={workingSet};alloc={allocated};dyn={RuntimeFeature.IsDynamicCodeCompiled};" +
            $"fw={RuntimeInformation.FrameworkDescription};arch={RuntimeInformation.ProcessArchitecture}");
        Console.WriteLine(line);
        return 0;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int RunSteadyManifest(
        string filePath,
        HashSuiteId suite,
        bool inMemory,
        int warmupCalls,
        int measureCalls,
        long tMain)
    {
        byte[]? data = inMemory ? File.ReadAllBytes(filePath) : null;
        var options = new ManifestCreationOptions { HashSuite = suite };
        ManifestInfo? expected = null;

        int half = warmupCalls / 2;
        for (int i = 0; i < warmupCalls; i++)
        {
            ManifestInfo current = ExecuteManifestOnce(filePath, data, options);
            expected ??= current;
            VerifyManifestMatch(expected, current);

            if (i + 1 == half)
            {
                Thread.Sleep(150);
            }
        }

        if (warmupCalls > 0)
        {
            Thread.Sleep(250);
        }

        double[] wallMs = new double[measureCalls];
        double freqMs = 1000.0 / Stopwatch.Frequency;
        long allocBefore = GC.GetTotalAllocatedBytes(precise: false);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        long totalBefore = Stopwatch.GetTimestamp();

        for (int i = 0; i < measureCalls; i++)
        {
            long s0 = Stopwatch.GetTimestamp();
            ManifestInfo current = ExecuteManifestOnce(filePath, data, options);
            long s1 = Stopwatch.GetTimestamp();
            wallMs[i] = (s1 - s0) * freqMs;

            expected ??= current;
            VerifyManifestMatch(expected, current);
        }

        long totalAfter = Stopwatch.GetTimestamp();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: false);
        long workingSet = Environment.WorkingSet;

        double totalWallMs = (totalAfter - totalBefore) * freqMs;
        double totalCpuMs = (cpuAfter - cpuBefore).TotalMilliseconds;
        string samples = FormatSamples(wallMs);

        string line = string.Create(
            CultureInfo.InvariantCulture,
            $"ok=1;kind=steady-{(inMemory ? "mem" : "file")}-manifest;freq={Stopwatch.Frequency};" +
            $"tMain={tMain};tDone={totalAfter};chunks={expected!.ChunkCount};bytes={expected.ContentLength};" +
            $"phys={expected.PhysicalLength};manifestId={expected.ManifestId};" +
            $"fileDigest={expected.FileDigest.ToHexLower()};" +
            $"warmups={warmupCalls};measures={measureCalls};totalWallMs={totalWallMs:F4};" +
            $"totalCpuMs={totalCpuMs:F4};allocDelta={allocAfter - allocBefore};ws={workingSet};" +
            $"dyn={RuntimeFeature.IsDynamicCodeCompiled};fw={RuntimeInformation.FrameworkDescription};" +
            $"samples={samples}");
        Console.WriteLine(line);
        return 0;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int RunSteadyScan(
        string filePath,
        HashSuiteId suite,
        bool inMemory,
        int warmupCalls,
        int measureCalls,
        long tMain)
    {
        byte[]? data = inMemory ? File.ReadAllBytes(filePath) : null;
        var options = new ChunkScanOptions { HashSuite = suite };
        var sink = new ScanSink();
        long expCount = 0, expBytes = 0;
        ulong expFold = 0;
        int expFirstLen = 0;
        ChunkId expFirstId = default;

        int half = warmupCalls / 2;
        for (int i = 0; i < warmupCalls; i++)
        {
            sink.Reset();
            ExecuteScanOnce(filePath, data, options, sink);
            if (i == 0)
            {
                expCount = sink.Count;
                expBytes = sink.TotalBytes;
                expFold = sink.Fold;
                expFirstLen = sink.FirstChunkLength;
                expFirstId = sink.FirstChunkId;
            }
            else if (sink.Count != expCount || sink.TotalBytes != expBytes || sink.Fold != expFold)
            {
                throw new InvalidOperationException("Scan output mismatch during warmup.");
            }

            if (i + 1 == half)
            {
                Thread.Sleep(150);
            }
        }

        if (warmupCalls > 0)
        {
            Thread.Sleep(250);
        }

        double[] wallMs = new double[measureCalls];
        double freqMs = 1000.0 / Stopwatch.Frequency;
        long allocBefore = GC.GetTotalAllocatedBytes(precise: false);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        long totalBefore = Stopwatch.GetTimestamp();

        for (int i = 0; i < measureCalls; i++)
        {
            sink.Reset();
            long s0 = Stopwatch.GetTimestamp();
            ExecuteScanOnce(filePath, data, options, sink);
            long s1 = Stopwatch.GetTimestamp();
            wallMs[i] = (s1 - s0) * freqMs;

            if (i == 0 && warmupCalls == 0)
            {
                expCount = sink.Count;
                expBytes = sink.TotalBytes;
                expFold = sink.Fold;
                expFirstLen = sink.FirstChunkLength;
                expFirstId = sink.FirstChunkId;
            }
            else if (sink.Count != expCount || sink.TotalBytes != expBytes || sink.Fold != expFold)
            {
                throw new InvalidOperationException("Scan output mismatch during measurement.");
            }
        }

        long totalAfter = Stopwatch.GetTimestamp();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: false);
        long workingSet = Environment.WorkingSet;

        double totalWallMs = (totalAfter - totalBefore) * freqMs;
        double totalCpuMs = (cpuAfter - cpuBefore).TotalMilliseconds;
        string samples = FormatSamples(wallMs);

        string line = string.Create(
            CultureInfo.InvariantCulture,
            $"ok=1;kind=steady-{(inMemory ? "mem" : "file")}-scan;freq={Stopwatch.Frequency};" +
            $"tMain={tMain};tDone={totalAfter};chunks={expCount};bytes={expBytes};" +
            $"firstLen={expFirstLen};firstId={expFirstId};fold={expFold:x16};" +
            $"warmups={warmupCalls};measures={measureCalls};totalWallMs={totalWallMs:F4};" +
            $"totalCpuMs={totalCpuMs:F4};allocDelta={allocAfter - allocBefore};ws={workingSet};" +
            $"dyn={RuntimeFeature.IsDynamicCodeCompiled};fw={RuntimeInformation.FrameworkDescription};" +
            $"samples={samples}");
        Console.WriteLine(line);
        return 0;
    }

    private static ManifestInfo ExecuteManifestOnce(
        string filePath,
        byte[]? data,
        ManifestCreationOptions options)
    {
        if (data is not null)
        {
            using var mem = new MemoryStream(data, writable: false);
            return ChunkManifest.CreateAsync(mem, Stream.Null, options).GetAwaiter().GetResult();
        }

        using var file = new FileStream(
            filePath,
            FileMode.Open,
            FileAccess.Read,
            FileShare.Read,
            bufferSize: 0,
            FileOptions.SequentialScan);
        return ChunkManifest.CreateAsync(file, Stream.Null, options).GetAwaiter().GetResult();
    }

    private static void ExecuteScanOnce(
        string filePath,
        byte[]? data,
        ChunkScanOptions options,
        ScanSink sink)
    {
        if (data is not null)
        {
            using var mem = new MemoryStream(data, writable: false);
            ChunkScanner.ScanAsync(mem, sink.OnChunkAsync, options).GetAwaiter().GetResult();
            return;
        }

        using var file = new FileStream(
            filePath,
            FileMode.Open,
            FileAccess.Read,
            FileShare.Read,
            bufferSize: 0,
            FileOptions.SequentialScan);
        ChunkScanner.ScanAsync(file, sink.OnChunkAsync, options).GetAwaiter().GetResult();
    }

    private static void VerifyManifestMatch(ManifestInfo expected, ManifestInfo current)
    {
        if (current.ManifestId != expected.ManifestId ||
            current.FileDigest != expected.FileDigest ||
            current.ChunkCount != expected.ChunkCount ||
            current.ContentLength != expected.ContentLength ||
            current.PhysicalLength != expected.PhysicalLength)
        {
            throw new InvalidOperationException("Manifest output mismatch across iterations.");
        }
    }

    private static string FormatSamples(double[] wallMs)
    {
        var sb = new System.Text.StringBuilder(wallMs.Length * 10);
        for (int i = 0; i < wallMs.Length; i++)
        {
            if (i != 0)
            {
                sb.Append(',');
            }

            sb.Append(wallMs[i].ToString("F4", CultureInfo.InvariantCulture));
        }

        return sb.ToString();
    }

    private sealed class ScanSink
    {
        internal long FirstChunkTick { get; private set; }
        internal long Count { get; private set; }
        internal long TotalBytes { get; private set; }
        internal int FirstChunkLength { get; private set; }
        internal ChunkId FirstChunkId { get; private set; }
        internal ulong Fold { get; private set; } = 0x9E37_79B9_7F4A_7C15UL;

        internal void Reset()
        {
            FirstChunkTick = 0;
            Count = 0;
            TotalBytes = 0;
            FirstChunkLength = 0;
            FirstChunkId = default;
            Fold = 0x9E37_79B9_7F4A_7C15UL;
        }

        internal ValueTask OnChunkAsync(
            ChunkInfo chunk,
            ReadOnlyMemory<byte> content,
            CancellationToken cancellationToken)
        {
            if (Count == 0)
            {
                FirstChunkTick = Stopwatch.GetTimestamp();
                FirstChunkLength = chunk.Length;
                FirstChunkId = chunk.Id;
            }

            Count++;
            TotalBytes += chunk.Length;

            Span<byte> idBytes = stackalloc byte[32];
            chunk.Id.Value.CopyTo(idBytes);
            ulong h = Fold;
            h = Mix(h ^ (ulong)chunk.Offset);
            h = Mix(h ^ (ulong)(uint)chunk.Length);
            h = Mix(h ^ BinaryPrimitives.ReadUInt64LittleEndian(idBytes[..8]));
            h = Mix(h ^ BinaryPrimitives.ReadUInt64LittleEndian(idBytes.Slice(8, 8)));
            h = Mix(h ^ BinaryPrimitives.ReadUInt64LittleEndian(idBytes.Slice(16, 8)));
            h = Mix(h ^ BinaryPrimitives.ReadUInt64LittleEndian(idBytes.Slice(24, 8)));
            Fold = h;

            return ValueTask.CompletedTask;
        }

        [MethodImpl(MethodImplOptions.AggressiveInlining)]
        private static ulong Mix(ulong z)
        {
            z += 0x9E37_79B9_7F4A_7C15UL;
            z = (z ^ (z >> 30)) * 0xBF58_476D_1CE4_E5B9UL;
            z = (z ^ (z >> 27)) * 0x94D0_49BB_1331_11EBUL;
            return z ^ (z >> 31);
        }
    }
}
