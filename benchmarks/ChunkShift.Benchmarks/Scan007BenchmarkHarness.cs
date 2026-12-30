using System.Buffers;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using ChunkShift.Benchmarks.Lab;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Primitives;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Benchmarks;

/// <summary>
/// CORE011-SCAN-007 (#153 + #152) research, exactness, and benchmark harness:
/// Exact speculative parallel cutting + hashing of seekable sources (FileStream via RandomAccess,
/// MemoryStream / generic seekable Stream) with bounded memory waves, stitch-buffer handling,
/// adversarial all-zero/periodic guards, SCAN-006 comparison, and #152 multi-file concurrency lane.
/// </summary>
internal static class Scan007BenchmarkHarness
{
    private const int DefaultSegmentBytes = 2 * 1024 * 1024; // 2 MiB per segment

    internal sealed class SpeculativeTelemetry
    {
        public long WastedSpeculativeBytes;
        public long SpeculativeHashSkippedBytes;
        public long BytesCopied;
        public long PeakPooledBytes;
        public int SegmentsTotal;
        public int SegmentsSpeculative;
        public int SegmentsConverged;
        public List<int> ConvergenceDistances { get; } = [];
    }

    internal readonly record struct SpeculativeChunk(int Start, int Length, ChunkId Id, bool HasHash);

    internal sealed class GlobalWorkerBudget
    {
        private int _available;

        public GlobalWorkerBudget(int totalSlots)
        {
            _available = Math.Max(0, totalSlots);
        }

        public int TryAcquire(int requested)
        {
            while (true)
            {
                int current = Volatile.Read(ref _available);
                int grant = Math.Min(current, requested);
                if (grant <= 0) return 0;
                if (Interlocked.CompareExchange(ref _available, current - grant, current) == current)
                {
                    return grant;
                }
            }
        }

        public void Release(int count)
        {
            if (count > 0) Interlocked.Add(ref _available, count);
        }
    }

    public static int Run(string[] args)
    {
        int rounds = GetIntArg(args, "--rounds", 7);
        int segmentMiB = GetIntArg(args, "--segment-mib", 2);
        int segmentBytes = segmentMiB * 1024 * 1024;
        int singleSizeMiB = GetIntArg(args, "--size-mib", 64);
        int largeSizeMiB = GetIntArg(args, "--large-mib", 256);

        Console.WriteLine("=== CORE011-SCAN-007 Environment ===");
        Console.WriteLine($"Runtime: {RuntimeInformation.FrameworkDescription}");
        Console.WriteLine($"OS: {RuntimeInformation.OSDescription}");
        Console.WriteLine($"Arch: {RuntimeInformation.ProcessArchitecture}, LogicalCores: {Environment.ProcessorCount}");
        Console.WriteLine($"SegmentSize: {segmentMiB} MiB, Rounds: {rounds}, SingleSize: {singleSizeMiB} MiB, LargeSize: {largeSizeMiB} MiB");
        Console.WriteLine();

        FastCdcProfile profile = FastCdcProfile.CreateStable64K();
        var kernelProfile = ChunkingKernelProfile.FastCdcGear(profile);

        string workspace = Path.Combine(Path.GetTempPath(), "chunkshift-scan007-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(workspace);

        try
        {
            // Prepare deterministic payloads
            byte[] data64 = new byte[singleSizeMiB * 1024 * 1024];
            new DeterministicPrng(0x5CA7_0007_2026UL).Fill(data64);
            string file64 = Path.Combine(workspace, $"random-{singleSizeMiB}m.bin");
            File.WriteAllBytes(file64, data64);

            byte[] data16 = data64[..(16 * 1024 * 1024)];
            byte[] allZero16 = new byte[16 * 1024 * 1024];
            byte[] periodic16 = new byte[16 * 1024 * 1024];
            for (int i = 0; i < periodic16.Length; i++)
            {
                periodic16[i] = (byte)((i * 37 + 13) % 17);
            }
            string fileZero16 = Path.Combine(workspace, "zero-16m.bin");
            string filePeriodic16 = Path.Combine(workspace, "periodic-16m.bin");
            File.WriteAllBytes(fileZero16, allZero16);
            File.WriteAllBytes(filePeriodic16, periodic16);

            // Step 1: Exactness Verification
            Console.WriteLine("=== Step 1: 100% Exactness Verification (BLAKE3 & SHA-256, K=1/2/4/8, edge offsets, adversarial) ===");
            VerifyExactness(data16, allZero16, periodic16, fileZero16, filePeriodic16, file64, kernelProfile, segmentBytes);

            // Prepare large file (stream-written from data64 chunks without holding 256 MiB in RAM)
            string fileLarge = Path.Combine(workspace, $"random-{largeSizeMiB}m.bin");
            WriteLargeDeterministicFile(fileLarge, largeSizeMiB, 0x5CA7_BEEF_2026UL);

            // Prepare multi-file concurrency corpus (8 x 32 MiB = 256 MiB aggregate, and 4 x 64 MiB = 256 MiB aggregate)
            string[] files4x64 = new string[4];
            for (int i = 0; i < 4; i++)
            {
                files4x64[i] = Path.Combine(workspace, $"mf4-{i}.bin");
                WriteLargeDeterministicFile(files4x64[i], 64, 0x5CA7_4000_0000UL + (ulong)i);
            }
            string[] files8x32 = new string[8];
            for (int i = 0; i < 8; i++)
            {
                files8x32[i] = Path.Combine(workspace, $"mf8-{i}.bin");
                WriteLargeDeterministicFile(files8x32[i], 32, 0x5CA7_8000_0000UL + (ulong)i);
            }

            // Step 2: Single-File Scaling (64 MiB FileStream & MemoryStream, BLAKE3 & SHA-256)
            Console.WriteLine($"\n=== Step 2: Single-File Scaling ({singleSizeMiB} MiB, FileStream & MemoryStream, K=1/2/4/8 + SCAN-006) ===");
            RunSingleFileMatrix(file64, data64, singleSizeMiB, kernelProfile, segmentBytes, rounds);

            // Step 3: Large File NVMe Scaling (256 MiB FileStream, K=1/2/4/8, BLAKE3 & SHA-256)
            Console.WriteLine($"\n=== Step 3: Large-File FileStream Scaling ({largeSizeMiB} MiB, bounded {segmentMiB} MiB segments, K=1/2/4/8) ===");
            RunLargeFileMatrix(fileLarge, largeSizeMiB, kernelProfile, segmentBytes, rounds);

            // Step 4: Adversarial Inputs (All-Zero & Periodic 16 MiB — MISALIGNED segment size so segments never align with forced-Max!)
            Console.WriteLine("\n=== Step 4: Adversarial Inputs (16 MiB Misaligned All-Zero & Periodic-17, K=1 vs K=4 naive vs K=4 adaptive) ===");
            RunAdversarialMatrix(fileZero16, filePeriodic16, 16, kernelProfile, segmentBytes, rounds);

            // Step 5: CRITICAL #152 Multi-File Concurrency Lane (4x64 MiB & 8x32 MiB)
            Console.WriteLine("\n=== Step 5: #152 Multi-File Concurrency Lane (4x64 MiB & 8x32 MiB concurrent scans) ===");
            RunMultiFileConcurrencyLane("4x64MiB", files4x64, 256, kernelProfile, segmentBytes, rounds);
            RunMultiFileConcurrencyLane("8x32MiB", files8x32, 256, kernelProfile, segmentBytes, rounds);

            return 0;
        }
        finally
        {
            try { Directory.Delete(workspace, recursive: true); } catch { }
        }
    }

    private static void WriteLargeDeterministicFile(string path, int sizeMiB, ulong seed)
    {
        byte[] buf = new byte[4 * 1024 * 1024];
        var rng = new DeterministicPrng(seed);
        using var fs = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.None, 256 * 1024);
        int written = 0;
        while (written < sizeMiB)
        {
            int chunkMiB = Math.Min(4, sizeMiB - written);
            int bytes = chunkMiB * 1024 * 1024;
            rng.Fill(buf.AsSpan(0, bytes));
            fs.Write(buf, 0, bytes);
            written += chunkMiB;
        }
    }

    private static void VerifyExactness(
        byte[] data16,
        byte[] allZero16,
        byte[] periodic16,
        string fileZero16,
        string filePeriodic16,
        string file64,
        ChunkingKernelProfile profile,
        int segmentBytes)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        int[] ks = [1, 2, 4, 8];

        foreach (HashSuiteId suite in suites)
        {
            ChunkKernelChunk[] expected16 = ChunkingReference.Chunk(data16, profile, suite);
            ChunkKernelChunk[] expectedZero = ChunkingReference.Chunk(allZero16, profile, suite);
            ChunkKernelChunk[] expectedPeriodic = ChunkingReference.Chunk(periodic16, profile, suite);

            foreach (int k in ks)
            {
                // MemoryStream
                using (var ms = new MemoryStream(data16, writable: false))
                {
                    VerifyStreamScan(ms, profile, suite, k, segmentBytes, expected16, $"Memory16-{suite.Value}-K{k}");
                }

                // Non-zero initial position (offset 77777)
                const int startOff = 77777;
                ChunkKernelChunk[] expectedSlice = ChunkingReference.Chunk(data16.AsSpan(startOff), profile, suite);
                using (var ms = new MemoryStream(data16, writable: false))
                {
                    ms.Position = startOff;
                    VerifyStreamScan(ms, profile, suite, k, segmentBytes, expectedSlice, $"MemorySlice-{suite.Value}-K{k}");
                }
            }

            // FileStream exactness on 64 MiB (check against sequential production ChunkingKernel!)
            var prodChunks64 = new List<ChunkKernelChunk>();
            using (var fs = new FileStream(file64, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan))
            {
                ChunkingKernel.ScanAsync(fs, profile, suite, (c, _, _) => { prodChunks64.Add(c); return ValueTask.CompletedTask; }).AsTask().GetAwaiter().GetResult();
            }
            ChunkKernelChunk[] expected64 = [.. prodChunks64];

            foreach (int k in ks)
            {
                using var fs = new FileStream(file64, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
                VerifyStreamScan(fs, profile, suite, k, segmentBytes, expected64, $"File64-{suite.Value}-K{k}");
            }

            // Adversarial zero & periodic on FileStream
            using (var fs = new FileStream(fileZero16, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous))
            {
                VerifyStreamScan(fs, profile, suite, 4, segmentBytes, expectedZero, $"FileZero16-{suite.Value}-K4");
            }
            using (var fs = new FileStream(filePeriodic16, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous))
            {
                VerifyStreamScan(fs, profile, suite, 4, segmentBytes, expectedPeriodic, $"FilePeriodic16-{suite.Value}-K4");
            }
        }

        Console.WriteLine("ALL exactness checks (MemoryStream, FileStream, non-zero offset, all-zero, periodic, BLAKE3 & SHA-256, K=1/2/4/8) PASSED 100%.");
    }

    private static void VerifyStreamScan(
        Stream source,
        ChunkingKernelProfile profile,
        HashSuiteId suite,
        int k,
        int segmentBytes,
        ChunkKernelChunk[] expected,
        string label)
    {
        long expectedFinalPos = source.Length;
        int idx = 0;
        long nextOff = 0;
        var telemetry = new SpeculativeTelemetry();

        ScanSpeculativeParallelAsync(
            source,
            profile,
            suite,
            (chunk, content, _) =>
            {
                if (idx >= expected.Length ||
                    chunk.Offset != nextOff ||
                    chunk.Length != content.Length ||
                    chunk.Offset != expected[idx].Offset ||
                    chunk.Length != expected[idx].Length ||
                    chunk.Id != expected[idx].Id)
                {
                    throw new InvalidOperationException($"EXACTNESS MISMATCH in {label} at chunk {idx}!");
                }
                // Verify borrowed memory hashes to chunk.Id
                Hash256 rehash = HashSuiteHasher.Hash(suite, content.Span);
                if (new ChunkId(rehash) != chunk.Id)
                {
                    throw new InvalidOperationException($"BORROWED MEMORY MISMATCH in {label} at chunk {idx}!");
                }
                nextOff += chunk.Length;
                idx++;
                return ValueTask.CompletedTask;
            },
            k,
            segmentBytes,
            adaptiveGuard: true,
            budget: null,
            telemetry).AsTask().GetAwaiter().GetResult();

        if (idx != expected.Length || source.Position != expectedFinalPos)
        {
            throw new InvalidOperationException($"INCOMPLETE/POSITION MISMATCH in {label}: chunks={idx}/{expected.Length}, pos={source.Position}/{expectedFinalPos}");
        }
    }

    private static void RunSingleFileMatrix(
        string filePath,
        byte[] data,
        int sizeMiB,
        ChunkingKernelProfile profile,
        int segmentBytes,
        int rounds)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        string[] modes = ["file", "memory"];
        var configs = new (string Label, int K, bool HashOnly)[]
        {
            ("Prod-Seq(K=1)", 1, false),
            ("SCAN006-Hash4", 4, true),
            ("SCAN007-K2", 2, false),
            ("SCAN007-K4", 4, false),
            ("SCAN007-K8", 8, false),
        };

        Console.WriteLine($"{"Mode",-7} {"Suite",-10} {"Config",-15} {"p50 ms",8} {"p95 ms",8} {"GiB/s",7} {"vs K1",7} {"CPU ms",8} {"Pool MiB",9} {"Waste%",7} {"Conv p50/p95 KiB",18} {"Copy KiB",9}");
        Console.WriteLine(new string('-', 122));

        foreach (string mode in modes)
        {
            foreach (HashSuiteId suite in suites)
            {
                string suiteShort = suite == HashSuiteIds.Blake3256V1 ? "BLAKE3" : "SHA256";
                // Warmup
                foreach (var cfg in configs)
                {
                    _ = MeasureSingle(mode, filePath, data, profile, suite, cfg.K, cfg.HashOnly, segmentBytes);
                }

                var wallMap = configs.ToDictionary(c => c.Label, _ => new List<double>(rounds));
                var cpuMap = configs.ToDictionary(c => c.Label, _ => new List<double>(rounds));
                var lastTel = new Dictionary<string, SpeculativeTelemetry>();

                for (int r = 0; r < rounds; r++)
                {
                    var order = (r & 1) == 0 ? configs : configs.Reverse();
                    foreach (var cfg in order)
                    {
                        var res = MeasureSingle(mode, filePath, data, profile, suite, cfg.K, cfg.HashOnly, segmentBytes);
                        wallMap[cfg.Label].Add(res.WallMs);
                        cpuMap[cfg.Label].Add(res.CpuMs);
                        lastTel[cfg.Label] = res.Telemetry;
                    }
                }

                double baseP50 = Percentile(wallMap["Prod-Seq(K=1)"], 0.50);
                foreach (var cfg in configs)
                {
                    double p50 = Percentile(wallMap[cfg.Label], 0.50);
                    double p95 = Percentile(wallMap[cfg.Label], 0.95);
                    double cpuP50 = Percentile(cpuMap[cfg.Label], 0.50);
                    double gibSec = (sizeMiB / 1024.0) / (p50 / 1000.0);
                    var tel = lastTel[cfg.Label];
                    double wastePct = 100.0 * tel.WastedSpeculativeBytes / (sizeMiB * 1024.0 * 1024.0);
                    string convStr = tel.ConvergenceDistances.Count > 0
                        ? FormattableString.Invariant($"{PercentileInt(tel.ConvergenceDistances, 0.50) / 1024.0:F0}/{PercentileInt(tel.ConvergenceDistances, 0.95) / 1024.0:F0}")
                        : "-";
                    Console.WriteLine(FormattableString.Invariant(
                        $"{mode,-7} {suiteShort,-10} {cfg.Label,-15} {p50,8:F2} {p95,8:F2} {gibSec,7:F2} {baseP50 / p50,6:F2}x {cpuP50,8:F1} {tel.PeakPooledBytes / (1024.0 * 1024.0),9:F2} {wastePct,6:F2}% {convStr,18} {tel.BytesCopied / 1024.0,9:F0}"));
                }
            }
        }
    }

    private static void RunLargeFileMatrix(
        string filePath,
        int sizeMiB,
        ChunkingKernelProfile profile,
        int segmentBytes,
        int rounds)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        int[] ks = [1, 2, 4, 8];
        int largeRounds = Math.Max(5, rounds - 2);

        Console.WriteLine($"{"Suite",-10} {"K",-4} {"p50 ms",8} {"p95 ms",8} {"GiB/s",7} {"vs K1",7} {"CPU ms",8} {"Pool MiB",9} {"Waste%",7} {"Conv p50/p95/max KiB",22} {"Copy KiB",9}");
        Console.WriteLine(new string('-', 108));

        foreach (HashSuiteId suite in suites)
        {
            string suiteShort = suite == HashSuiteIds.Blake3256V1 ? "BLAKE3" : "SHA256";
            foreach (int k in ks)
            {
                _ = MeasureSingle("file", filePath, null, profile, suite, k, hashOnly: false, segmentBytes);
            }

            var wallMap = ks.ToDictionary(k => k, _ => new List<double>(largeRounds));
            var cpuMap = ks.ToDictionary(k => k, _ => new List<double>(largeRounds));
            var lastTel = new Dictionary<int, SpeculativeTelemetry>();

            for (int r = 0; r < largeRounds; r++)
            {
                IEnumerable<int> order = (r & 1) == 0 ? ks : ks.Reverse();
                foreach (int k in order)
                {
                    var res = MeasureSingle("file", filePath, null, profile, suite, k, hashOnly: false, segmentBytes);
                    wallMap[k].Add(res.WallMs);
                    cpuMap[k].Add(res.CpuMs);
                    lastTel[k] = res.Telemetry;
                }
            }

            double baseP50 = Percentile(wallMap[1], 0.50);
            foreach (int k in ks)
            {
                double p50 = Percentile(wallMap[k], 0.50);
                double p95 = Percentile(wallMap[k], 0.95);
                double cpuP50 = Percentile(cpuMap[k], 0.50);
                double gibSec = (sizeMiB / 1024.0) / (p50 / 1000.0);
                var tel = lastTel[k];
                double wastePct = 100.0 * tel.WastedSpeculativeBytes / (sizeMiB * 1024.0 * 1024.0);
                string convStr = tel.ConvergenceDistances.Count > 0
                    ? FormattableString.Invariant($"{PercentileInt(tel.ConvergenceDistances, 0.50) / 1024.0:F0}/{PercentileInt(tel.ConvergenceDistances, 0.95) / 1024.0:F0}/{tel.ConvergenceDistances.Max() / 1024.0:F0}")
                    : "-";
                Console.WriteLine(FormattableString.Invariant(
                    $"{suiteShort,-10} K={k,-2} {p50,8:F2} {p95,8:F2} {gibSec,7:F2} {baseP50 / p50,6:F2}x {cpuP50,8:F1} {tel.PeakPooledBytes / (1024.0 * 1024.0),9:F2} {wastePct,6:F2}% {convStr,22} {tel.BytesCopied / 1024.0,9:F0}"));
            }
        }
    }

    private static void RunAdversarialMatrix(
        string fileZero,
        string filePeriodic,
        int sizeMiB,
        ChunkingKernelProfile profile,
        int segmentBytes,
        int rounds)
    {
        var cases = new (string Name, string Path)[] { ("AllZero-16M", fileZero), ("Periodic17-16M", filePeriodic) };
        var configs = new (string Label, int K, bool Guard)[]
        {
            ("Seq(K=1)", 1, false),
            ("K4-Naive", 4, false),
            ("K4-Adaptive", 4, true),
        };

        Console.WriteLine($"{"Input",-16} {"Config",-14} {"p50 ms",8} {"p95 ms",8} {"vs K1",7} {"CPU ms",8} {"Waste%",8} {"ConvSegs",10}");
        Console.WriteLine(new string('-', 86));

        // Misalign segment size by +12345 bytes so forced-Maximum (256 KiB) cuts NEVER coincide with segment starts!
        int misalignedSeg = segmentBytes + 12345;
        foreach (var c in cases)
        {
            foreach (var cfg in configs) _ = MeasureAdversarial(c.Path, profile, HashSuiteIds.Blake3256V1, cfg.K, cfg.Guard, misalignedSeg);

            var wallMap = configs.ToDictionary(x => x.Label, _ => new List<double>(rounds));
            var cpuMap = configs.ToDictionary(x => x.Label, _ => new List<double>(rounds));
            var telMap = new Dictionary<string, SpeculativeTelemetry>();

            for (int r = 0; r < rounds; r++)
            {
                foreach (var cfg in configs)
                {
                    var res = MeasureAdversarial(c.Path, profile, HashSuiteIds.Blake3256V1, cfg.K, cfg.Guard, misalignedSeg);
                    wallMap[cfg.Label].Add(res.WallMs);
                    cpuMap[cfg.Label].Add(res.CpuMs);
                    telMap[cfg.Label] = res.Telemetry;
                }
            }

            double baseP50 = Percentile(wallMap["Seq(K=1)"], 0.50);
            foreach (var cfg in configs)
            {
                double p50 = Percentile(wallMap[cfg.Label], 0.50);
                double p95 = Percentile(wallMap[cfg.Label], 0.95);
                double cpuP50 = Percentile(cpuMap[cfg.Label], 0.50);
                var tel = telMap[cfg.Label];
                double wastePct = 100.0 * tel.WastedSpeculativeBytes / (sizeMiB * 1024.0 * 1024.0);
                Console.WriteLine(FormattableString.Invariant(
                    $"{c.Name,-16} {cfg.Label,-14} {p50,8:F2} {p95,8:F2} {baseP50 / p50,6:F2}x {cpuP50,8:F1} {wastePct,7:F1}% {tel.SegmentsConverged}/{tel.SegmentsSpeculative}"));
            }
        }
    }

    private static void RunMultiFileConcurrencyLane(
        string laneName,
        string[] filePaths,
        int totalMiB,
        ChunkingKernelProfile profile,
        int segmentBytes,
        int rounds)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        var policies = new (string Label, int K, bool UseBudget, bool UseActiveGate)[]
        {
            ("SeqPerFile(K=1)", 1, false, false),
            ("Unthrottled(K=4)", 4, false, false),
            ("Budgeted(K<=4)", 4, true, false),
            ("ActiveGate(K=4|1)", 4, false, true),
        };

        Console.WriteLine($"--- Multi-file lane: {laneName} ({filePaths.Length} concurrent files, {totalMiB} MiB total/round) ---");
        Console.WriteLine($"{"Suite",-10} {"Policy",-18} {"p50 ms",8} {"p95 ms",8} {"Agg GiB/s",10} {"vs K1",7} {"CPU ms",8} {"PeakPool MiB",13} {"Waste%",8}");
        Console.WriteLine(new string('-', 98));

        int mfRounds = Math.Max(5, rounds - 2);
        foreach (HashSuiteId suite in suites)
        {
            string suiteShort = suite == HashSuiteIds.Blake3256V1 ? "BLAKE3" : "SHA256";
            foreach (var pol in policies) _ = MeasureMultiFile(filePaths, profile, suite, pol.K, pol.UseBudget, pol.UseActiveGate, segmentBytes);

            var wallMap = policies.ToDictionary(p => p.Label, _ => new List<double>(mfRounds));
            var cpuMap = policies.ToDictionary(p => p.Label, _ => new List<double>(mfRounds));
            var wasteMap = new Dictionary<string, long>();
            var poolMap = new Dictionary<string, long>();

            for (int r = 0; r < mfRounds; r++)
            {
                var order = (r & 1) == 0 ? policies : policies.Reverse();
                foreach (var pol in order)
                {
                    var res = MeasureMultiFile(filePaths, profile, suite, pol.K, pol.UseBudget, pol.UseActiveGate, segmentBytes);
                    wallMap[pol.Label].Add(res.WallMs);
                    cpuMap[pol.Label].Add(res.CpuMs);
                    wasteMap[pol.Label] = res.TotalWasteBytes;
                    poolMap[pol.Label] = res.TotalPeakPoolBytes;
                }
            }

            double baseP50 = Percentile(wallMap["SeqPerFile(K=1)"], 0.50);
            foreach (var pol in policies)
            {
                double p50 = Percentile(wallMap[pol.Label], 0.50);
                double p95 = Percentile(wallMap[pol.Label], 0.95);
                double cpuP50 = Percentile(cpuMap[pol.Label], 0.50);
                double aggGib = (totalMiB / 1024.0) / (p50 / 1000.0);
                double wastePct = 100.0 * wasteMap[pol.Label] / (totalMiB * 1024.0 * 1024.0);
                Console.WriteLine(FormattableString.Invariant(
                    $"{suiteShort,-10} {pol.Label,-18} {p50,8:F2} {p95,8:F2} {aggGib,10:F2} {baseP50 / p50,6:F2}x {cpuP50,8:F1} {poolMap[pol.Label] / (1024.0 * 1024.0),13:F2} {wastePct,7:F2}%"));
            }
        }
    }

    private static (double WallMs, double CpuMs, SpeculativeTelemetry Telemetry) MeasureSingle(
        string mode,
        string filePath,
        byte[]? data,
        ChunkingKernelProfile profile,
        HashSuiteId suite,
        int k,
        bool hashOnly,
        int segmentBytes)
    {
        using Stream source = mode == "memory"
            ? new MemoryStream(data!, writable: false)
            : new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);

        var tel = new SpeculativeTelemetry();
        using Process proc = Process.GetCurrentProcess();
        TimeSpan cpu0 = proc.TotalProcessorTime;
        long t0 = Stopwatch.GetTimestamp();

        if (hashOnly)
        {
            ScanHashParallelOnlyAsync(source, profile, suite, (_, _, _) => ValueTask.CompletedTask, k, segmentBytes, tel).AsTask().GetAwaiter().GetResult();
        }
        else if (k == 1)
        {
            tel.PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
            var counters = new ChunkingKernelCounters();
            ChunkingKernel.ScanAsync(source, profile, suite, (_, _, _) => ValueTask.CompletedTask, counters).AsTask().GetAwaiter().GetResult();
            tel.BytesCopied = counters.BytesCopied;
        }
        else
        {
            ScanSpeculativeParallelAsync(source, profile, suite, (_, _, _) => ValueTask.CompletedTask, k, segmentBytes, adaptiveGuard: true, budget: null, tel).AsTask().GetAwaiter().GetResult();
        }

        double wallMs = Stopwatch.GetElapsedTime(t0).TotalMilliseconds;
        double cpuMs = (proc.TotalProcessorTime - cpu0).TotalMilliseconds;
        return (wallMs, cpuMs, tel);
    }

    private static (double WallMs, double CpuMs, SpeculativeTelemetry Telemetry) MeasureAdversarial(
        string filePath,
        ChunkingKernelProfile profile,
        HashSuiteId suite,
        int k,
        bool adaptiveGuard,
        int segmentBytes)
    {
        using var fs = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
        var tel = new SpeculativeTelemetry();
        using Process proc = Process.GetCurrentProcess();
        TimeSpan cpu0 = proc.TotalProcessorTime;
        long t0 = Stopwatch.GetTimestamp();

        if (k == 1)
        {
            tel.PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
            ChunkingKernel.ScanAsync(fs, profile, suite, (_, _, _) => ValueTask.CompletedTask).AsTask().GetAwaiter().GetResult();
        }
        else
        {
            ScanSpeculativeParallelAsync(fs, profile, suite, (_, _, _) => ValueTask.CompletedTask, k, segmentBytes, adaptiveGuard, budget: null, tel).AsTask().GetAwaiter().GetResult();
        }

        return (Stopwatch.GetElapsedTime(t0).TotalMilliseconds, (proc.TotalProcessorTime - cpu0).TotalMilliseconds, tel);
    }

    private static (double WallMs, double CpuMs, long TotalWasteBytes, long TotalPeakPoolBytes) MeasureMultiFile(
        string[] filePaths,
        ChunkingKernelProfile profile,
        HashSuiteId suite,
        int k,
        bool useBudget,
        bool useActiveGate,
        int segmentBytes)
    {
        GlobalWorkerBudget? budget = useBudget ? new GlobalWorkerBudget(Environment.ProcessorCount) : null;
        int activeScans = 0;
        var tels = new SpeculativeTelemetry[filePaths.Length];
        for (int i = 0; i < tels.Length; i++) tels[i] = new SpeculativeTelemetry();

        using Process proc = Process.GetCurrentProcess();
        TimeSpan cpu0 = proc.TotalProcessorTime;
        long t0 = Stopwatch.GetTimestamp();

        var tasks = new Task[filePaths.Length];
        for (int i = 0; i < filePaths.Length; i++)
        {
            int idx = i;
            tasks[idx] = Task.Run(async () =>
            {
                int active = Interlocked.Increment(ref activeScans);
                try
                {
                    int effectiveK = useActiveGate && active > 1 ? 1 : k;
                    using var fs = new FileStream(filePaths[idx], FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
                    if (effectiveK == 1)
                    {
                        tels[idx].PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
                        await ChunkingKernel.ScanAsync(fs, profile, suite, (_, _, _) => ValueTask.CompletedTask).ConfigureAwait(false);
                    }
                    else
                    {
                        await ScanSpeculativeParallelAsync(fs, profile, suite, (_, _, _) => ValueTask.CompletedTask, effectiveK, segmentBytes, adaptiveGuard: true, budget, tels[idx]).ConfigureAwait(false);
                    }
                }
                finally
                {
                    Interlocked.Decrement(ref activeScans);
                }
            });
        }

        Task.WhenAll(tasks).GetAwaiter().GetResult();
        double wallMs = Stopwatch.GetElapsedTime(t0).TotalMilliseconds;
        double cpuMs = (proc.TotalProcessorTime - cpu0).TotalMilliseconds;
        return (wallMs, cpuMs, tels.Sum(t => t.WastedSpeculativeBytes), tels.Sum(t => t.PeakPooledBytes));
    }

    // =========================================================================
    // SCAN-006 Prototype: Sequential Cutting + Bounded Cross-Chunk Parallel Hashing
    // =========================================================================

    internal static async ValueTask ScanHashParallelOnlyAsync(
        Stream source,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        ChunkKernelSink sink,
        int workers,
        int batchBytes,
        SpeculativeTelemetry telemetry,
        CancellationToken cancellationToken = default)
    {
        // Reads a bounded batch (e.g. 2 MiB), cuts sequentially on 1 core, hashes all completed
        // chunks in the batch in parallel across `workers` tasks, then emits strictly in order.
        int bufferCap = batchBytes + profile.Maximum;
        byte[] buffer = ArrayPool<byte>.Shared.Rent(bufferCap);
        telemetry.PeakPooledBytes = bufferCap;

        try
        {
            var boundaryState = new ChunkBoundaryState(profile);
            int filled = 0;
            long chunkOffset = 0;
            var pendingChunks = new List<(int Start, int Length)>(64);

            while (true)
            {
                cancellationToken.ThrowIfCancellationRequested();
                int toRead = bufferCap - filled;
                int totalRead = 0;
                while (toRead > 0)
                {
                    int r = await source.ReadAsync(buffer.AsMemory(filled, Math.Min(ChunkingKernel.IoBufferSize, toRead)), cancellationToken).ConfigureAwait(false);
                    if (r == 0) break;
                    filled += r;
                    totalRead += r;
                    toRead -= r;
                }

                if (totalRead == 0 && filled == 0) break;

                pendingChunks.Clear();
                int chunkStart = 0;
                int scanned = 0;
                while (scanned < filled)
                {
                    ChunkBoundaryScanResult res = boundaryState.Scan(buffer.AsSpan(scanned, filled - scanned));
                    scanned += res.Consumed;
                    if (res.HasBoundary)
                    {
                        pendingChunks.Add((chunkStart, scanned - chunkStart));
                        chunkStart = scanned;
                    }
                }

                bool eof = totalRead == 0;
                if (eof)
                {
                    int finalLen = boundaryState.Finish();
                    if (finalLen > 0) pendingChunks.Add((chunkStart, finalLen));
                    chunkStart = filled;
                }

                if (pendingChunks.Count > 0)
                {
                    var ids = new ChunkId[pendingChunks.Count];
                    Parallel.For(0, pendingChunks.Count, new ParallelOptions { MaxDegreeOfParallelism = workers, CancellationToken = cancellationToken }, i =>
                    {
                        var (s, l) = pendingChunks[i];
                        ids[i] = new ChunkId(HashSuiteHasher.Hash(hashSuite, buffer.AsSpan(s, l)));
                    });

                    for (int i = 0; i < pendingChunks.Count; i++)
                    {
                        var (s, l) = pendingChunks[i];
                        await sink(new ChunkKernelChunk(chunkOffset, l, ids[i]), buffer.AsMemory(s, l), cancellationToken).ConfigureAwait(false);
                        chunkOffset = checked(chunkOffset + l);
                    }
                }

                if (eof) break;

                int tail = filled - chunkStart;
                if (tail > 0 && chunkStart > 0)
                {
                    buffer.AsSpan(chunkStart, tail).CopyTo(buffer);
                    telemetry.BytesCopied += tail;
                }
                filled = tail;
            }
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
    }

    // =========================================================================
    // SCAN-007 Prototype: Exact Speculative Parallel Cutting + Hashing (Bounded Waves)
    // =========================================================================

    internal static async ValueTask ScanSpeculativeParallelAsync(
        Stream source,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        ChunkKernelSink sink,
        int maxWorkers,
        int segmentBytes,
        bool adaptiveGuard,
        GlobalWorkerBudget? budget,
        SpeculativeTelemetry? telemetry,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(source);
        ArgumentNullException.ThrowIfNull(sink);

        if (!source.CanSeek || profile.Kind != ChunkingKernelKind.FastCdcGearV1 || maxWorkers <= 1)
        {
            if (telemetry is not null) telemetry.PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
            await ChunkingKernel.ScanAsync(source, profile, hashSuite, sink, cancellationToken).ConfigureAwait(false);
            return;
        }

        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(segmentBytes);
        cancellationToken.ThrowIfCancellationRequested();
        long startPos = source.Position;
        long endPos = source.Length;
        long totalRemaining = endPos - startPos;
        bool singleSegment = totalRemaining <= segmentBytes;
#if SCAN007_DIAGNOSTICS
        // Explicit plans are diagnostic only. The rolling queue, workers and
        // stitch/convergence code below are the same candidate in both builds.
        var probe = Scan007Probe.Current;
        if (probe?.HasPlan == true)
        {
            probe.ValidatePlan(totalRemaining, segmentBytes);
            singleSegment = false;
        }
#endif
        if (singleSegment)
        {
            if (telemetry is not null) telemetry.PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
            await ChunkingKernel.ScanAsync(source, profile, hashSuite, sink, cancellationToken).ConfigureAwait(false);
            return;
        }

        // Acquire worker slots if a global budget is active (1 slot is the caller itself)
        int extraGranted = maxWorkers - 1;
        if (budget is not null)
        {
            extraGranted = budget.TryAcquire(maxWorkers - 1);
            if (extraGranted <= 0)
            {
                if (telemetry is not null) telemetry.PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
                await ChunkingKernel.ScanAsync(source, profile, hashSuite, sink, cancellationToken).ConfigureAwait(false);
                return;
            }
        }

        int workers = 1 + extraGranted;
        ArrayPool<byte> pool = ArrayPool<byte>.Shared;
#if SCAN007_DIAGNOSTICS
        pool = probe?.Pool ?? pool;
#endif
        byte[][] segBuffers = [];
        byte[]? carryTail = null;
        byte[]? stitchBuf = null;
        int rented = 0;
        try
        {
            // The grant is already live. Handle access, allocation and every
            // successful Rent must be covered even if the next one fails.
            FileStream? exactFile = source.GetType() == typeof(FileStream) ? (FileStream)source : null;
            SafeFileHandle? fileHandle = exactFile is not null && !exactFile.SafeFileHandle.IsInvalid ? exactFile.SafeFileHandle : null;
            bool isAsyncFile = exactFile is not null && exactFile.IsAsync;
            segBuffers = new byte[workers][];
            carryTail = pool.Rent(profile.Maximum);
            stitchBuf = pool.Rent(profile.Maximum);
            for (; rented < workers; rented++)
            {
                segBuffers[rented] = pool.Rent(segmentBytes);
            }
            if (telemetry is not null)
            {
                long peakPooled = carryTail.LongLength + stitchBuf.LongLength;
                foreach (byte[] segment in segBuffers) peakPooled += segment.LongLength;
                telemetry.PeakPooledBytes = peakPooled;
            }

            long fileCursor = startPos;
            long nextChunkOffset = 0;
            int carryLen = 0;
            var specLists = new List<SpeculativeChunk>[workers];
            for (int j = 0; j < workers; j++) specLists[j] = new List<SpeculativeChunk>(segmentBytes / 32768 + 8);
            int[] segLengths = new int[workers];
            bool[] segIsEof = new bool[workers];
            Task[] slotTasks = new Task[workers];
            bool[] slotActive = new bool[workers];

            using var pipelineCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            CancellationToken pipeToken = pipelineCts.Token;

            int headSlot = 0;
            int tailSlot = 0;
            int inFlight = 0;
            int launchedCount = 0;
            int consecutiveNonConverged = 0;
            bool disableSpeculation = false;

            async Task LaunchNextSlotAsync()
            {
                int slot = tailSlot;
                int len = (int)Math.Min(segmentBytes, endPos - fileCursor);
#if SCAN007_DIAGNOSTICS
                if (probe?.HasPlan == true)
                {
                    len = probe.NextLength(launchedCount, fileCursor - startPos, totalRemaining);
                }
#endif
                long segOff = fileCursor;
                fileCursor += len;
                bool isEofSeg = fileCursor >= endPos;
                bool isFirstSeg = launchedCount == 0;
                launchedCount++;

                segIsEof[slot] = isEofSeg;
                segLengths[slot] = len;

                if (fileHandle is null)
                {
                    int actual = await ReadExactAsync(source, segBuffers[slot].AsMemory(0, len), cancellationToken).ConfigureAwait(false);
                    segLengths[slot] = actual;
                    slotTasks[slot] = Task.Run(() =>
                    {
#if SCAN007_DIAGNOSTICS
                        probe?.BeforeWorker?.Invoke(slot);
#endif
                        pipeToken.ThrowIfCancellationRequested();
                        var list = specLists[slot];
                        list.Clear();
                        SpeculativeCutAndHash(
                            segBuffers[slot].AsSpan(0, actual),
                            profile,
                            hashSuite,
                            isEofSeg,
                            isFirstSeg,
                            adaptiveGuard,
                            list,
                            pipeToken);
                    }, pipeToken);
                }
                else
                {
                    slotTasks[slot] = Task.Run(async () =>
                    {
#if SCAN007_DIAGNOSTICS
                        probe?.BeforeWorker?.Invoke(slot);
#endif
                        pipeToken.ThrowIfCancellationRequested();
                        int actual = isAsyncFile
                            ? await ReadFileExactAsync(fileHandle, segBuffers[slot].AsMemory(0, len), segOff, pipeToken).ConfigureAwait(false)
                            : ReadFileExact(fileHandle, segBuffers[slot].AsSpan(0, len), segOff, pipeToken);
                        segLengths[slot] = actual;
                        var list = specLists[slot];
                        list.Clear();
                        SpeculativeCutAndHash(
                            segBuffers[slot].AsSpan(0, actual),
                            profile,
                            hashSuite,
                            isEofSeg,
                            isFirstSeg,
                            adaptiveGuard,
                            list,
                            pipeToken);
                    }, pipeToken);
                }

                slotActive[slot] = true;
                tailSlot = (tailSlot + 1) % workers;
                inFlight++;
#if SCAN007_DIAGNOSTICS
                probe?.Scheduled(slotTasks[slot], segOff - startPos, len, inFlight);
#endif
            }

            try
            {
                while (inFlight < workers && fileCursor < endPos)
                {
                    await LaunchNextSlotAsync().ConfigureAwait(false);
                }

                while (inFlight > 0)
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    int slot = headSlot;
                    await slotTasks[slot].ConfigureAwait(false);
                    slotActive[slot] = false;
                    headSlot = (headSlot + 1) % workers;
                    inFlight--;
#if SCAN007_DIAGNOSTICS
                    probe?.Dequeued();
#endif

                    byte[] segBuf = segBuffers[slot];
                    int segLen = segLengths[slot];
                    bool isEofSeg = segIsEof[slot];
                    var spec = specLists[slot];
#if SCAN007_DIAGNOSTICS
                    probe?.Completed(spec);
#endif
                    if (telemetry is not null)
                    {
                        telemetry.SegmentsTotal++;
                        foreach (var chunk in spec)
                        {
                            if (!chunk.HasHash) telemetry.SpeculativeHashSkippedBytes += chunk.Length;
                        }
                    }

                    if (segLen > 0)
                    {
                        int localPos = 0;
                        bool wasSpeculative = carryLen > 0 || (launchedCount - inFlight) > 1;
                        if (wasSpeculative && telemetry is not null) telemetry.SegmentsSpeculative++;

                        if (carryLen > 0)
                        {
                            int headCopy = Math.Min(profile.Maximum - carryLen, segLen);
                            carryTail.AsSpan(0, carryLen).CopyTo(stitchBuf);
                            segBuf.AsSpan(0, headCopy).CopyTo(stitchBuf.AsSpan(carryLen));
                            if (telemetry is not null) telemetry.BytesCopied += carryLen + headCopy;

                            int stitchTotal = carryLen + headCopy;
                            var st = new ChunkBoundaryState(profile);
                            ChunkBoundaryScanResult res = st.Scan(stitchBuf.AsSpan(0, stitchTotal));

                            if (res.HasBoundary)
                            {
                                int chunkLen = res.CompletedChunkLength;
                                Hash256 h = HashSuiteHasher.Hash(hashSuite, stitchBuf.AsSpan(0, chunkLen));
                                cancellationToken.ThrowIfCancellationRequested();
                                await sink(new ChunkKernelChunk(nextChunkOffset, chunkLen, new ChunkId(h)), stitchBuf.AsMemory(0, chunkLen), cancellationToken).ConfigureAwait(false);
                                nextChunkOffset = checked(nextChunkOffset + chunkLen);
                                localPos = chunkLen - carryLen;
                                carryLen = 0;
                            }
                            else if (isEofSeg && headCopy == segLen)
                            {
                                int finalLen = st.Finish();
                                Hash256 h = HashSuiteHasher.Hash(hashSuite, stitchBuf.AsSpan(0, finalLen));
                                cancellationToken.ThrowIfCancellationRequested();
                                await sink(new ChunkKernelChunk(nextChunkOffset, finalLen, new ChunkId(h)), stitchBuf.AsMemory(0, finalLen), cancellationToken).ConfigureAwait(false);
                                nextChunkOffset = checked(nextChunkOffset + finalLen);
                                localPos = segLen;
                                carryLen = 0;
                                if (wasSpeculative && telemetry is not null) telemetry.WastedSpeculativeBytes += segLen;
                                continue;
                            }
                            else
                            {
                                segBuf.AsSpan(0, segLen).CopyTo(carryTail.AsSpan(carryLen));
                                carryLen += segLen;
                                if (telemetry is not null) telemetry.BytesCopied += segLen;
                                if (wasSpeculative && telemetry is not null) telemetry.WastedSpeculativeBytes += segLen;
                                if (!disableSpeculation && fileCursor < endPos)
                                {
                                    await LaunchNextSlotAsync().ConfigureAwait(false);
                                }
                                continue;
                            }
                        }

                        int specIdx = 0;
                        bool converged = false;

                        if (!wasSpeculative && localPos == 0)
                        {
                            converged = true;
                        }
                        else
                        {
                            while (localPos < segLen)
                            {
                                while (specIdx < spec.Count && spec[specIdx].Start < localPos) specIdx++;

                                if (specIdx < spec.Count && spec[specIdx].Start == localPos)
                                {
                                    converged = true;
                                    consecutiveNonConverged = 0;
                                    if (telemetry is not null)
                                    {
                                        telemetry.SegmentsConverged++;
                                        telemetry.WastedSpeculativeBytes += localPos;
                                        telemetry.ConvergenceDistances.Add(localPos);
#if SCAN007_DIAGNOSTICS
                                        probe?.Converged(nextChunkOffset, localPos);
#endif
                                    }
                                    break;
                                }

                                var st = new ChunkBoundaryState(profile);
                                ChunkBoundaryScanResult res = st.Scan(segBuf.AsSpan(localPos, segLen - localPos));
                                if (res.HasBoundary)
                                {
                                    int chunkLen = res.CompletedChunkLength;
                                    Hash256 h = HashSuiteHasher.Hash(hashSuite, segBuf.AsSpan(localPos, chunkLen));
                                    cancellationToken.ThrowIfCancellationRequested();
                                    await sink(new ChunkKernelChunk(nextChunkOffset, chunkLen, new ChunkId(h)), segBuf.AsMemory(localPos, chunkLen), cancellationToken).ConfigureAwait(false);
                                    nextChunkOffset = checked(nextChunkOffset + chunkLen);
                                    localPos += chunkLen;
                                }
                                else if (isEofSeg)
                                {
                                    int finalLen = st.Finish();
                                    if (finalLen > 0)
                                    {
                                        Hash256 h = HashSuiteHasher.Hash(hashSuite, segBuf.AsSpan(localPos, finalLen));
                                        cancellationToken.ThrowIfCancellationRequested();
                                        await sink(new ChunkKernelChunk(nextChunkOffset, finalLen, new ChunkId(h)), segBuf.AsMemory(localPos, finalLen), cancellationToken).ConfigureAwait(false);
                                        nextChunkOffset = checked(nextChunkOffset + finalLen);
                                    }
                                    localPos = segLen;
                                    break;
                                }
                                else
                                {
                                    carryLen = segLen - localPos;
                                    segBuf.AsSpan(localPos, carryLen).CopyTo(carryTail);
                                    if (telemetry is not null) telemetry.BytesCopied += carryLen;
                                    localPos = segLen;
                                    break;
                                }
                            }

                            if (!converged && wasSpeculative)
                            {
                                consecutiveNonConverged++;
                                if (telemetry is not null) telemetry.WastedSpeculativeBytes += segLen;
                                if (adaptiveGuard && consecutiveNonConverged >= 2)
                                {
                                    disableSpeculation = true;
                                }
                            }
                        }

                        if (converged)
                        {
                            for (int ci = specIdx; ci < spec.Count; ci++)
                            {
                                cancellationToken.ThrowIfCancellationRequested();
                                SpeculativeChunk sc = spec[ci];
                                ChunkId id = sc.HasHash
                                    ? sc.Id
                                    : new ChunkId(HashSuiteHasher.Hash(hashSuite, segBuf.AsSpan(sc.Start, sc.Length)));
                                cancellationToken.ThrowIfCancellationRequested();
                                await sink(new ChunkKernelChunk(nextChunkOffset, sc.Length, id), segBuf.AsMemory(sc.Start, sc.Length), cancellationToken).ConfigureAwait(false);
                                nextChunkOffset = checked(nextChunkOffset + sc.Length);
                                localPos = sc.Start + sc.Length;
                            }

                            if (localPos < segLen)
                            {
                                carryLen = segLen - localPos;
                                segBuf.AsSpan(localPos, carryLen).CopyTo(carryTail);
                                if (telemetry is not null) telemetry.BytesCopied += carryLen;
                            }
                        }
                    }

                    if (!disableSpeculation && fileCursor < endPos)
                    {
                        await LaunchNextSlotAsync().ConfigureAwait(false);
                    }
                }

                if (disableSpeculation && fileCursor < endPos)
                {
#if SCAN007_DIAGNOSTICS
                    probe?.Draining(fileCursor - startPos, carryLen);
#endif
                    if (fileHandle is null) source.Position = fileCursor;
                    // A tiny diagnostic segment can be smaller than a carry.
                    // Stitch storage is idle after all speculative slots drain.
                    await DrainSequentiallyAsync(
                        source, fileHandle, fileCursor, endPos,
                        carryTail, carryLen, segmentBytes < profile.Maximum ? stitchBuf : segBuffers[0],
                        Math.Max(segmentBytes, profile.Maximum),
                        profile, hashSuite, sink, nextChunkOffset, telemetry, cancellationToken).ConfigureAwait(false);
                    carryLen = 0;
                }

                if (carryLen > 0)
                {
                    Hash256 h = HashSuiteHasher.Hash(hashSuite, carryTail.AsSpan(0, carryLen));
                    cancellationToken.ThrowIfCancellationRequested();
                    await sink(new ChunkKernelChunk(nextChunkOffset, carryLen, new ChunkId(h)), carryTail.AsMemory(0, carryLen), cancellationToken).ConfigureAwait(false);
                }

                if (fileHandle is not null)
                {
                    source.Position = endPos;
                }
            }
            catch
            {
                try { pipelineCts.Cancel(); }
                catch (AggregateException) { /* Join all workers and preserve the original failure. */ }
                for (int s = 0; s < workers; s++)
                {
                    if (slotActive[s])
                    {
                        try { await slotTasks[s].ConfigureAwait(false); } catch { }
                    }
                }
                throw;
            }
        }
        finally
        {
            for (int j = 0; j < rented; j++)
            {
                pool.Return(segBuffers[j]);
            }
            if (carryTail is not null) pool.Return(carryTail);
            if (stitchBuf is not null) pool.Return(stitchBuf);
            budget?.Release(extraGranted);
        }
    }

    private static void SpeculativeCutAndHash(
        ReadOnlySpan<byte> seg,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        bool isEofSegment,
        bool isTrueStart,
        bool adaptiveGuard,
        List<SpeculativeChunk> output,
        CancellationToken cancellationToken)
    {
        int offset = 0;
        int len = seg.Length;
        int forcedMaxCount = 0;
        int totalCutCount = 0;
        bool skipHash = false;

        while (offset < len)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var st = new ChunkBoundaryState(profile);
            ChunkBoundaryScanResult res = st.Scan(seg[offset..]);

            if (res.HasBoundary)
            {
                int chunkLen = res.CompletedChunkLength;
                totalCutCount++;
                if (chunkLen == profile.Maximum) forcedMaxCount++;

                // Adaptive adversarial guard: if a speculative segment produces consecutive
                // forced-Maximum cuts (e.g. all-zero input), skip speculative hashing!
                if (adaptiveGuard && !isTrueStart && totalCutCount >= 2 && forcedMaxCount == totalCutCount)
                {
                    skipHash = true;
                }

                if (skipHash)
                {
                    output.Add(new SpeculativeChunk(offset, chunkLen, default, HasHash: false));
                }
                else
                {
                    Hash256 h = HashSuiteHasher.Hash(hashSuite, seg.Slice(offset, chunkLen));
                    output.Add(new SpeculativeChunk(offset, chunkLen, new ChunkId(h), HasHash: true));
                }

                offset += chunkLen;
            }
            else if (isEofSegment)
            {
                int finalLen = st.Finish();
                if (finalLen > 0)
                {
                    if (skipHash)
                    {
                        output.Add(new SpeculativeChunk(offset, finalLen, default, HasHash: false));
                    }
                    else
                    {
                        Hash256 h = HashSuiteHasher.Hash(hashSuite, seg.Slice(offset, finalLen));
                        output.Add(new SpeculativeChunk(offset, finalLen, new ChunkId(h), HasHash: true));
                    }
                }
                break;
            }
            else
            {
                // Trailing incomplete chunk belongs to carryTail -> stop here
                break;
            }
        }
    }

    private static async ValueTask DrainSequentiallyAsync(
        Stream source,
        SafeFileHandle? fileHandle,
        long fileCursor,
        long endPos,
        byte[] carryTail,
        int carryLen,
        byte[] buf,
        int bufCap,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        ChunkKernelSink sink,
        long chunkOffset,
        SpeculativeTelemetry? telemetry,
        CancellationToken cancellationToken)
    {
        var st = new ChunkBoundaryState(profile);
        int filled = 0;
        int scanned = 0;
        int chunkStart = 0;

        if (carryLen > 0)
        {
            carryTail.AsSpan(0, carryLen).CopyTo(buf);
            if (telemetry is not null) telemetry.BytesCopied += carryLen;
            filled = carryLen;
            // Re-scan carryTail to restore exact boundary state
            ChunkBoundaryScanResult r0 = st.Scan(buf.AsSpan(0, carryLen));
            scanned = r0.Consumed;
            if (r0.HasBoundary) throw new InvalidOperationException("Carry tail unexpectedly contained boundary.");
        }

        while (fileCursor < endPos)
        {
            cancellationToken.ThrowIfCancellationRequested();
            if (bufCap - filled < ChunkingKernel.IoBufferSize && chunkStart > 0)
            {
                int pending = filled - chunkStart;
                buf.AsSpan(chunkStart, pending).CopyTo(buf);
                if (telemetry is not null) telemetry.BytesCopied += pending;
                chunkStart = 0;
                scanned = pending;
                filled = pending;
            }

            int req = (int)Math.Min(Math.Min(ChunkingKernel.IoBufferSize, bufCap - filled), endPos - fileCursor);
            int read = fileHandle is not null
                ? RandomAccess.Read(fileHandle, buf.AsSpan(filled, req), fileCursor)
                : await source.ReadAsync(buf.AsMemory(filled, req), cancellationToken).ConfigureAwait(false);
#if SCAN007_DIAGNOSTICS
            Scan007Probe.Current?.Read(req, read, fileHandle is null ? null : fileCursor);
#endif
            cancellationToken.ThrowIfCancellationRequested();
            ValidateRead(read, req);
            fileCursor += read;
            filled += read;

            while (scanned < filled)
            {
                ChunkBoundaryScanResult res = st.Scan(buf.AsSpan(scanned, filled - scanned));
                scanned += res.Consumed;
                if (!res.HasBoundary) continue;

                int payloadLen = scanned - chunkStart;
                Hash256 h = HashSuiteHasher.Hash(hashSuite, buf.AsSpan(chunkStart, payloadLen));
                cancellationToken.ThrowIfCancellationRequested();
                await sink(new ChunkKernelChunk(chunkOffset, payloadLen, new ChunkId(h)), buf.AsMemory(chunkStart, payloadLen), cancellationToken).ConfigureAwait(false);
                chunkOffset = checked(chunkOffset + payloadLen);
                chunkStart = scanned;
            }
        }

        int finalLen = st.Finish();
        if (finalLen > 0)
        {
            Hash256 h = HashSuiteHasher.Hash(hashSuite, buf.AsSpan(chunkStart, finalLen));
            cancellationToken.ThrowIfCancellationRequested();
            await sink(new ChunkKernelChunk(chunkOffset, finalLen, new ChunkId(h)), buf.AsMemory(chunkStart, finalLen), cancellationToken).ConfigureAwait(false);
        }

        if (fileHandle is not null) source.Position = endPos;
    }

    private static int ReadFileExact(SafeFileHandle handle, Span<byte> dest, long offset, CancellationToken ct)
    {
        int total = 0;
        while (total < dest.Length)
        {
            ct.ThrowIfCancellationRequested();
            int read = RandomAccess.Read(handle, dest[total..], offset + total);
#if SCAN007_DIAGNOSTICS
            Scan007Probe.Current?.Read(dest.Length - total, read, offset + total);
#endif
            ct.ThrowIfCancellationRequested();
            ValidateRead(read, dest.Length - total);
            total += read;
        }
        return total;
    }

    private static async ValueTask<int> ReadFileExactAsync(SafeFileHandle handle, Memory<byte> dest, long offset, CancellationToken ct)
    {
        int total = 0;
        while (total < dest.Length)
        {
            ct.ThrowIfCancellationRequested();
            int read = await RandomAccess.ReadAsync(handle, dest[total..], offset + total, ct).ConfigureAwait(false);
#if SCAN007_DIAGNOSTICS
            Scan007Probe.Current?.Read(dest.Length - total, read, offset + total);
#endif
            ct.ThrowIfCancellationRequested();
            ValidateRead(read, dest.Length - total);
            total += read;
        }
        return total;
    }

    private static async ValueTask<int> ReadExactAsync(Stream source, Memory<byte> dest, CancellationToken ct)
    {
        int total = 0;
        while (total < dest.Length)
        {
            ct.ThrowIfCancellationRequested();
            int read = await source.ReadAsync(dest[total..], ct).ConfigureAwait(false);
#if SCAN007_DIAGNOSTICS
            Scan007Probe.Current?.Read(dest.Length - total, read);
#endif
            ct.ThrowIfCancellationRequested();
            ValidateRead(read, dest.Length - total);
            total += read;
        }
        return total;
    }

    private static void ValidateRead(int read, int requested)
    {
        if ((uint)read > (uint)requested)
            throw new IOException($"Invalid read count {read} for a {requested}-byte request.");
        if (read == 0)
            throw new EndOfStreamException("Source ended before the advertised length during a speculative scan.");
    }

    private static double Percentile(List<double> values, double p)
    {
        double[] sorted = [.. values];
        Array.Sort(sorted);
        if (sorted.Length == 1) return sorted[0];
        double rank = p * (sorted.Length - 1);
        int lo = (int)Math.Floor(rank);
        int hi = (int)Math.Ceiling(rank);
        return sorted[lo] + (sorted[hi] - sorted[lo]) * (rank - lo);
    }

    private static double PercentileInt(List<int> values, double p)
    {
        int[] sorted = [.. values];
        Array.Sort(sorted);
        if (sorted.Length == 1) return sorted[0];
        double rank = p * (sorted.Length - 1);
        int lo = (int)Math.Floor(rank);
        int hi = (int)Math.Ceiling(rank);
        return sorted[lo] + (sorted[hi] - sorted[lo]) * (rank - lo);
    }

    private static int GetIntArg(string[] args, string name, int fallback)
    {
        int idx = Array.IndexOf(args, name);
        return idx >= 0 && idx + 1 < args.Length
            ? int.Parse(args[idx + 1], CultureInfo.InvariantCulture)
            : fallback;
    }
}
