using System.Buffers;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.X86;
using System.Text.Json;
using System.Threading.Channels;
using ChunkShift.Benchmarks.Lab;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Manifest;
using ChunkShift.Patching.Application;
using ChunkShift.Primitives;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Benchmarks;

/// <summary>
/// Evaluates #186 remaining additive entry-point candidates on origin/main:
/// CORE-BOUNDARY-001 (hash-free boundary scanning),
/// CORE-SOURCE-001(a) (ReadOnlyMemory&lt;byte&gt; direct scan vs MemoryStream), and
/// CORE-SOURCE-001(b) (SafeFileHandle/RandomAccess sequential and opt-in parallel
/// vs FileStream for ChunkScanner.ScanAsync and ChunkManifest.VerifyContentIntegrityAsync).
/// </summary>
internal static class BoundarySourceBenchmarkHarness
{
    private const int Read256K = 256 * 1024;
    private const int Read1M = 1024 * 1024;
    private const int Segment4M = 4 * 1024 * 1024;
    private const int VerifyRangeBytes = 4 * 1024 * 1024;
    private const int VerifyRangeRecords = 4096;
    private const int VerifyBatchSize = 256;
    private const int CliFileStreamBufferBytes = 64 * 1024;
    private static readonly JsonSerializerOptions IndentedJson = new() { WriteIndented = true };

    private readonly record struct ChunkRecord(long Offset, int Length, ChunkId Id);
    private readonly record struct BoundaryRecord(long Offset, int Length);
    private readonly record struct SpecChunk(int Start, int Length, ChunkId Id);

    private sealed record LaneStats(
        string Group,
        string Lane,
        string Suite,
        long Bytes,
        int Rounds,
        double P50Ms,
        double P95Ms,
        double MinMs,
        double MaxMs,
        double IqrMs,
        double GiBPerSec,
        double CpuP50Ms,
        long AllocP50Bytes,
        long PoolBytes,
        double WastePercent,
        double RatioVsBaseline,
        double[] SamplesMs);

    public static int Run(string[] args)
    {
        int rounds = GetIntArg(args, "--rounds", 9);
        int largeRounds = GetIntArg(args, "--large-rounds", 7);
        int memRounds = GetIntArg(args, "--mem-rounds", 11);
        string? outputPath = GetStringArg(args, "--output");
        bool skipMultiFile = args.Contains("--skip-mf");

        Console.WriteLine("=== CORE-BOUNDARY-001 / CORE-SOURCE-001 Evaluation Environment ===");
        Console.WriteLine($"Runtime: {RuntimeInformation.FrameworkDescription}");
        Console.WriteLine($"OS: {RuntimeInformation.OSDescription}");
        Console.WriteLine($"Arch: {RuntimeInformation.ProcessArchitecture}, LogicalCores: {Environment.ProcessorCount}");
        Console.WriteLine($"AVX2={Avx2.IsSupported}, Rounds: expA={rounds}, expB={memRounds}, expC={largeRounds}");
        Console.WriteLine();

        FastCdcProfile fastCdc = FastCdcProfile.CreateStable64K();
        ChunkingKernelProfile profile = ChunkingKernelProfile.FastCdcGear(fastCdc);
        var blake3Opts = new ChunkScanOptions { HashSuite = HashSuiteIds.Blake3256V1 };
        var sha256Opts = new ChunkScanOptions { HashSuite = HashSuiteIds.Sha256V1 };

        string workspace = Path.Combine(
            Path.GetTempPath(),
            "chunkshift-boundary-source-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(workspace);

        var allStats = new List<LaneStats>();

        try
        {
            byte[] data16 = new byte[16 * 1024 * 1024];
            new DeterministicPrng(0xB001_50C1_2026UL).Fill(data16);
            byte[] data64 = new byte[64 * 1024 * 1024];
            new DeterministicPrng(0xB001_6400_2026UL).Fill(data64);
            byte[] data1 = data16[..(1024 * 1024)];

            byte[] zero16 = new byte[16 * 1024 * 1024];
            byte[] periodic16 = new byte[16 * 1024 * 1024];
            for (int i = 0; i < periodic16.Length; i++)
            {
                periodic16[i] = (byte)((i * 37 + 13) % 17);
            }

            string file64 = Path.Combine(workspace, "data-64m.bin");
            File.WriteAllBytes(file64, data64);

            string csm64Blake3 = Path.Combine(workspace, "data-64m.b3.csm");
            string csm64Sha256 = Path.Combine(workspace, "data-64m.s256.csm");
            WriteManifest(file64, csm64Blake3, HashSuiteIds.Blake3256V1);
            WriteManifest(file64, csm64Sha256, HashSuiteIds.Sha256V1);
            byte[] csm64Blake3Bytes = File.ReadAllBytes(csm64Blake3);
            byte[] csm64Sha256Bytes = File.ReadAllBytes(csm64Sha256);

            string file256 = Path.Combine(workspace, "data-256m.bin");
            WriteLargeDeterministicFile(file256, 256, 0xB001_2560_2026UL);
            string csm256Blake3 = Path.Combine(workspace, "data-256m.b3.csm");
            string csm256Sha256 = Path.Combine(workspace, "data-256m.s256.csm");
            WriteManifest(file256, csm256Blake3, HashSuiteIds.Blake3256V1);
            WriteManifest(file256, csm256Sha256, HashSuiteIds.Sha256V1);

            string[] files8x32 = new string[8];
            string[] csms8x32 = new string[8];
            for (int i = 0; i < 8; i++)
            {
                files8x32[i] = Path.Combine(workspace, $"mf-{i}.bin");
                csms8x32[i] = Path.Combine(workspace, $"mf-{i}.b3.csm");
                WriteLargeDeterministicFile(files8x32[i], 32, 0xB001_8000_0000UL + (ulong)i);
                WriteManifest(files8x32[i], csms8x32[i], HashSuiteIds.Blake3256V1);
            }

            // Step 1: Fail-closed exactness equivalence verification.
            Console.WriteLine("=== Step 1: Exactness & Boundary Equivalence Oracle ===");
            VerifyEquivalence(workspace, data16, zero16, periodic16, file64, csm64Blake3, csm64Sha256, profile, blake3Opts, sha256Opts);
            Console.WriteLine("PASS: all boundary, hash, manifest, and handle lanes match exactly.");
            Console.WriteLine();

            // Pre-compute 64 MiB chunk lengths for hash-only ceiling and Patching BoundaryChunkingCheck.
            BoundaryRecord[] boundaries64 = CollectBoundariesDirect(data64, profile);

            // Step 2: Experiment A — CORE-BOUNDARY-001 (64 MiB in-memory and FileStream).
            Console.WriteLine($"=== Step 2: Experiment A — CORE-BOUNDARY-001 (64 MiB, {rounds} alternating rounds) ===");
            allStats.AddRange(RunExperimentAMemory(data64, boundaries64, csm64Blake3Bytes, csm64Sha256Bytes, profile, blake3Opts, sha256Opts, rounds));
            allStats.AddRange(RunExperimentAFile(file64, csm64Blake3, csm64Sha256, profile, blake3Opts, sha256Opts, rounds));

            // Step 3: Experiment B — CORE-SOURCE-001(a) (ReadOnlyMemory<byte> vs MemoryStream).
            Console.WriteLine($"\n=== Step 3: Experiment B — CORE-SOURCE-001(a) ReadOnlyMemory<byte> vs MemoryStream ({memRounds} alternating rounds) ===");
            allStats.AddRange(RunExperimentB("1MiB", data1, profile, blake3Opts, sha256Opts, memRounds));
            allStats.AddRange(RunExperimentB("16MiB", data16, profile, blake3Opts, sha256Opts, memRounds));
            allStats.AddRange(RunExperimentB("64MiB", data64, profile, blake3Opts, sha256Opts, memRounds));

            // Step 4: Experiment C — CORE-SOURCE-001(b) (SafeFileHandle / RandomAccess vs FileStream).
            Console.WriteLine($"\n=== Step 4: Experiment C — CORE-SOURCE-001(b) Single Large File (256 MiB NVMe, {largeRounds} alternating rounds) ===");
            allStats.AddRange(RunExperimentCSingle(file256, csm256Blake3, csm256Sha256, profile, blake3Opts, sha256Opts, largeRounds));

            if (!skipMultiFile)
            {
                Console.WriteLine($"\n=== Step 5: Experiment C — CORE-SOURCE-001(b) Multi-File Concurrent (8x32 MiB = 256 MiB, {largeRounds} alternating rounds) ===");
                allStats.AddRange(RunExperimentCMultiFile(files8x32, csms8x32, profile, blake3Opts, largeRounds));
            }

            if (!string.IsNullOrWhiteSpace(outputPath))
            {
                string? dir = Path.GetDirectoryName(Path.GetFullPath(outputPath));
                if (!string.IsNullOrEmpty(dir))
                {
                    Directory.CreateDirectory(dir);
                }

                var payload = new
                {
                    schema = "chunkshift.boundary-source-eval.v1",
                    timestampUtc = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture),
                    runtime = RuntimeInformation.FrameworkDescription,
                    os = RuntimeInformation.OSDescription,
                    arch = RuntimeInformation.ProcessArchitecture.ToString(),
                    logicalCores = Environment.ProcessorCount,
                    avx2 = Avx2.IsSupported,
                    rounds = new { expA = rounds, expB = memRounds, expC = largeRounds },
                    results = allStats,
                };
                File.WriteAllText(
                    outputPath,
                    JsonSerializer.Serialize(payload, IndentedJson));
                Console.WriteLine($"\nWrote JSON results to {outputPath}");
            }

            return 0;
        }
        finally
        {
            try { Directory.Delete(workspace, recursive: true); } catch { }
        }
    }

    private static void VerifyEquivalence(
        string workspace,
        byte[] data16,
        byte[] zero16,
        byte[] periodic16,
        string file64,
        string csm64Blake3,
        string csm64Sha256,
        ChunkingKernelProfile profile,
        ChunkScanOptions blake3Opts,
        ChunkScanOptions sha256Opts)
    {
        var cases = new (string Name, byte[] Bytes)[]
        {
            ("empty", []),
            ("1B", [0x42]),
            ("min-1", data16[..16383]),
            ("min", data16[..16384]),
            ("min+1", data16[..16385]),
            ("max", data16[..262144]),
            ("max+1", data16[..262145]),
            ("random-16M", data16),
            ("zero-16M", zero16),
            ("periodic-16M", periodic16),
        };

        foreach ((string name, byte[] bytes) in cases)
        {
            ChunkRecord[] refB3 = CollectChunksMemoryStream(bytes, blake3Opts);
            ChunkRecord[] refS256 = CollectChunksMemoryStream(bytes, sha256Opts);

            BoundaryRecord[] directBounds = CollectBoundariesDirect(bytes, profile);
            AssertBoundariesEqual($"{name}/BoundaryDirect", refB3, directBounds);

            var patchCheck = new BoundaryChunkingCheck();
            foreach (BoundaryRecord rec in directBounds)
            {
                patchCheck.Append(bytes.AsSpan((int)rec.Offset, rec.Length));
            }
            if (!patchCheck.Complete())
            {
                throw new InvalidOperationException($"BoundaryChunkingCheck rejected valid cuts for {name}.");
            }

            ChunkRecord[] memB3 = CollectChunksReadOnlyMemory(bytes, profile, HashSuiteIds.Blake3256V1);
            ChunkRecord[] memS256 = CollectChunksReadOnlyMemory(bytes, profile, HashSuiteIds.Sha256V1);
            AssertChunksEqual($"{name}/ReadOnlyMemory-B3", refB3, memB3);
            AssertChunksEqual($"{name}/ReadOnlyMemory-S256", refS256, memS256);

            string tempFile = Path.Combine(workspace, $"eq-{name}.bin");
            File.WriteAllBytes(tempFile, bytes);

            ChunkRecord[] seq256B3 = CollectChunksHandleSeq(tempFile, profile, HashSuiteIds.Blake3256V1, Read256K, Read1M);
            ChunkRecord[] seq1MB3 = CollectChunksHandleSeq(tempFile, profile, HashSuiteIds.Blake3256V1, Read1M, Read1M);
            AssertChunksEqual($"{name}/HandleSeq256K-B3", refB3, seq256B3);
            AssertChunksEqual($"{name}/HandleSeq1M-B3", refB3, seq1MB3);

            foreach (int workers in new[] { 2, 4, 8 })
            {
                ChunkRecord[] parB3 = CollectChunksHandleParallel(
                    tempFile, profile, HashSuiteIds.Blake3256V1, Segment4M, workers, out _);
                ChunkRecord[] parS256 = CollectChunksHandleParallel(
                    tempFile, profile, HashSuiteIds.Sha256V1, Segment4M, workers, out _);
                AssertChunksEqual($"{name}/HandleParK{workers}-B3", refB3, parB3);
                AssertChunksEqual($"{name}/HandleParK{workers}-S256", refS256, parS256);
            }
        }

        // Verify exact match for VerifyAsync / VerifyContentIntegrityAsync (RO & RW) / direct SafeFileHandle W=4.
        foreach ((string label, string csmPath) in new[] { ("B3", csm64Blake3), ("S256", csm64Sha256) })
        {
            ManifestVerificationResult v0;
            ManifestVerificationResult vRo;
            ManifestVerificationResult vRw;
            ManifestVerificationResult vHandle;

            using (FileStream c = OpenReadCli(file64))
            using (FileStream m = OpenReadCli(csmPath))
            {
                v0 = ChunkManifest.VerifyAsync(c, m).GetAwaiter().GetResult();
            }

            using (FileStream c = OpenReadCli(file64))
            using (FileStream m = OpenReadCli(csmPath))
            {
                vRo = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
            }

            using (FileStream c = new(file64, FileMode.Open, FileAccess.ReadWrite, FileShare.Read, CliFileStreamBufferBytes, FileOptions.Asynchronous | FileOptions.SequentialScan))
            using (FileStream m = OpenReadCli(csmPath))
            {
                vRw = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
            }

            using (SafeFileHandle h = File.OpenHandle(file64, FileMode.Open, FileAccess.ReadWrite, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess))
            using (FileStream m = OpenReadCli(csmPath))
            {
                vHandle = VerifyHandleParallelAsync(h, m, 4).GetAwaiter().GetResult();
            }

            if (!v0.IsValid || !vRo.IsValid || !vRw.IsValid || !vHandle.IsValid
                || !v0.ContentBoundariesVerified || vRo.ContentBoundariesVerified || vRw.ContentBoundariesVerified || vHandle.ContentBoundariesVerified
                || v0.Manifest.ManifestId != vRo.Manifest.ManifestId
                || v0.Manifest.ManifestId != vRw.Manifest.ManifestId
                || v0.Manifest.ManifestId != vHandle.Manifest.ManifestId)
            {
                throw new InvalidOperationException($"Verify equivalence mismatch on 64 MiB {label}.");
            }
        }
    }

    private static List<LaneStats> RunExperimentAMemory(
        byte[] data64,
        BoundaryRecord[] boundaries64,
        byte[] csmB3,
        byte[] csmS256,
        ChunkingKernelProfile profile,
        ChunkScanOptions b3Opts,
        ChunkScanOptions s256Opts,
        int rounds)
    {
        var lanes = new (string Name, string Suite, long Pool, Func<(long Check, double Waste)> Run)[]
        {
            ("Mem-FullScan-B3", "BLAKE3", Read1M, () =>
            {
                long count = 0;
                using var ms = new MemoryStream(data64, writable: false);
                ChunkScanner.ScanAsync(ms, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, b3Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("Mem-Boundary-CoreAvx2", "none", 0, () =>
            {
                long count = ScanBoundariesDirect(data64, profile);
                return (count, 0.0);
            }),
            ("Mem-Boundary-PatchScalar", "none", 0, () =>
            {
                var check = new BoundaryChunkingCheck();
                long count = 0;
                foreach (BoundaryRecord r in boundaries64)
                {
                    check.Append(data64.AsSpan((int)r.Offset, r.Length));
                    count += r.Length;
                }
                if (!check.Complete()) throw new InvalidOperationException("BoundaryChunkingCheck failed.");
                return (count, 0.0);
            }),
            ("Mem-HashOnly-B3", "BLAKE3", 0, () =>
            {
                long acc = 0;
                foreach (BoundaryRecord r in boundaries64)
                {
                    Hash256 h = HashSuiteHasher.Hash(HashSuiteIds.Blake3256V1, data64.AsSpan((int)r.Offset, r.Length));
                    acc += h.GetHashCode() & 1;
                }
                return (data64.Length + (acc & 0), 0.0);
            }),
            ("Mem-VerifyAsync-B3", "BLAKE3", Read1M, () =>
            {
                using var c = new MemoryStream(data64, writable: false);
                using var m = new MemoryStream(csmB3, writable: false);
                ManifestVerificationResult res = ChunkManifest.VerifyAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("Mem-VerifyAsync-B3 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("Mem-VerifyIntegrity-B3", "BLAKE3", VerifyRangeBytes, () =>
            {
                using var c = new MemoryStream(data64, writable: false);
                using var m = new MemoryStream(csmB3, writable: false);
                ManifestVerificationResult res = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("Mem-VerifyIntegrity-B3 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("Mem-FullScan-S256", "SHA256", Read1M, () =>
            {
                long count = 0;
                using var ms = new MemoryStream(data64, writable: false);
                ChunkScanner.ScanAsync(ms, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, s256Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("Mem-HashOnly-S256", "SHA256", 0, () =>
            {
                long acc = 0;
                foreach (BoundaryRecord r in boundaries64)
                {
                    Hash256 h = HashSuiteHasher.Hash(HashSuiteIds.Sha256V1, data64.AsSpan((int)r.Offset, r.Length));
                    acc += h.GetHashCode() & 1;
                }
                return (data64.Length + (acc & 0), 0.0);
            }),
            ("Mem-VerifyAsync-S256", "SHA256", Read1M, () =>
            {
                using var c = new MemoryStream(data64, writable: false);
                using var m = new MemoryStream(csmS256, writable: false);
                ManifestVerificationResult res = ChunkManifest.VerifyAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("Mem-VerifyAsync-S256 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("Mem-VerifyIntegrity-S256", "SHA256", VerifyRangeBytes, () =>
            {
                using var c = new MemoryStream(data64, writable: false);
                using var m = new MemoryStream(csmS256, writable: false);
                ManifestVerificationResult res = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("Mem-VerifyIntegrity-S256 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
        };

        return MeasureGroup("ExpA-Memory-64M", data64.Length, rounds, "Mem-FullScan-B3", lanes);
    }

    private static List<LaneStats> RunExperimentAFile(
        string file64,
        string csmB3,
        string csmS256,
        ChunkingKernelProfile profile,
        ChunkScanOptions b3Opts,
        ChunkScanOptions s256Opts,
        int rounds)
    {
        long length = new FileInfo(file64).Length;
        WarmFile(file64);
        WarmFile(csmB3);
        WarmFile(csmS256);

        var lanes = new (string Name, string Suite, long Pool, Func<(long Check, double Waste)> Run)[]
        {
            ("File-ScanAsync-B3", "BLAKE3", Read1M + CliFileStreamBufferBytes, () =>
            {
                long count = 0;
                using FileStream fs = OpenReadCli(file64);
                ChunkScanner.ScanAsync(fs, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, b3Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("File-BoundaryOnly-CoreAvx2", "none", Read1M + CliFileStreamBufferBytes, () =>
            {
                using FileStream fs = OpenReadCli(file64);
                long count = ScanBoundariesStreamAsync(fs, profile).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("File-VerifyAsync-B3", "BLAKE3", Read1M + CliFileStreamBufferBytes, () =>
            {
                using FileStream c = OpenReadCli(file64);
                using FileStream m = OpenReadCli(csmB3);
                ManifestVerificationResult res = ChunkManifest.VerifyAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("File-VerifyAsync-B3 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("File-VerifyIntegrity-RO-B3", "BLAKE3", 4L * VerifyRangeBytes, () =>
            {
                using FileStream c = OpenReadCli(file64);
                using FileStream m = OpenReadCli(csmB3);
                ManifestVerificationResult res = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("File-VerifyIntegrity-RO-B3 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("File-VerifyIntegrity-RW-B3", "BLAKE3", VerifyRangeBytes + CliFileStreamBufferBytes, () =>
            {
                using FileStream c = new(file64, FileMode.Open, FileAccess.ReadWrite, FileShare.Read, CliFileStreamBufferBytes, FileOptions.Asynchronous | FileOptions.SequentialScan);
                using FileStream m = OpenReadCli(csmB3);
                ManifestVerificationResult res = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("File-VerifyIntegrity-RW-B3 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("File-ScanAsync-S256", "SHA256", Read1M + CliFileStreamBufferBytes, () =>
            {
                long count = 0;
                using FileStream fs = OpenReadCli(file64);
                ChunkScanner.ScanAsync(fs, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, s256Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("File-VerifyAsync-S256", "SHA256", Read1M + CliFileStreamBufferBytes, () =>
            {
                using FileStream c = OpenReadCli(file64);
                using FileStream m = OpenReadCli(csmS256);
                ManifestVerificationResult res = ChunkManifest.VerifyAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("File-VerifyAsync-S256 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("File-VerifyIntegrity-RO-S256", "SHA256", 4L * VerifyRangeBytes, () =>
            {
                using FileStream c = OpenReadCli(file64);
                using FileStream m = OpenReadCli(csmS256);
                ManifestVerificationResult res = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("File-VerifyIntegrity-RO-S256 invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
        };

        return MeasureGroup("ExpA-File-64M", length, rounds, "File-ScanAsync-B3", lanes);
    }

    private static List<LaneStats> RunExperimentB(
        string sizeLabel,
        byte[] data,
        ChunkingKernelProfile profile,
        ChunkScanOptions b3Opts,
        ChunkScanOptions s256Opts,
        int rounds)
    {
        var lanes = new (string Name, string Suite, long Pool, Func<(long Check, double Waste)> Run)[]
        {
            ("MemoryStream-ScanAsync-B3", "BLAKE3", Read1M, () =>
            {
                long count = 0;
                using var ms = new MemoryStream(data, writable: false);
                ChunkScanner.ScanAsync(ms, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, b3Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("ReadOnlyMemory-Direct-B3", "BLAKE3", 0, () =>
            {
                long count = 0;
                ScanReadOnlyMemoryAsync(data.AsMemory(), profile, HashSuiteIds.Blake3256V1, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, CancellationToken.None).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("MemoryStream-ScanAsync-S256", "SHA256", Read1M, () =>
            {
                long count = 0;
                using var ms = new MemoryStream(data, writable: false);
                ChunkScanner.ScanAsync(ms, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, s256Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("ReadOnlyMemory-Direct-S256", "SHA256", 0, () =>
            {
                long count = 0;
                ScanReadOnlyMemoryAsync(data.AsMemory(), profile, HashSuiteIds.Sha256V1, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, CancellationToken.None).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
        };

        return MeasureGroup($"ExpB-MemVsStream-{sizeLabel}", data.Length, rounds, "MemoryStream-ScanAsync-B3", lanes);
    }

    private static List<LaneStats> RunExperimentCSingle(
        string file256,
        string csmB3,
        string csmS256,
        ChunkingKernelProfile profile,
        ChunkScanOptions b3Opts,
        ChunkScanOptions s256Opts,
        int rounds)
    {
        long length = new FileInfo(file256).Length;
        WarmFile(file256);
        WarmFile(csmB3);
        WarmFile(csmS256);

        var lanes = new (string Name, string Suite, long Pool, Func<(long Check, double Waste)> Run)[]
        {
            ("FileStream-ScanAsync-B3", "BLAKE3", Read1M + CliFileStreamBufferBytes, () =>
            {
                long count = 0;
                using FileStream fs = OpenReadCli(file256);
                ChunkScanner.ScanAsync(fs, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, b3Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("FileStream-Buf256K-B3", "BLAKE3", Read1M + Read256K, () =>
            {
                long count = 0;
                using FileStream fs = new(file256, FileMode.Open, FileAccess.Read, FileShare.Read, Read256K, FileOptions.Asynchronous | FileOptions.SequentialScan);
                ChunkScanner.ScanAsync(fs, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, b3Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("Handle-Seq-256K-B3", "BLAKE3", Read1M, () =>
            {
                using SafeFileHandle h = File.OpenHandle(file256, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.SequentialScan);
                long count = ScanHandleSequentialAsync(h, profile, HashSuiteIds.Blake3256V1, Read256K, Read1M, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("Handle-Seq-1M-B3", "BLAKE3", Read1M, () =>
            {
                using SafeFileHandle h = File.OpenHandle(file256, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.SequentialScan);
                long count = ScanHandleSequentialAsync(h, profile, HashSuiteIds.Blake3256V1, Read1M, Read1M, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("Handle-Par-K2-B3", "BLAKE3", 2L * Segment4M + 512 * 1024, () =>
            {
                using SafeFileHandle h = File.OpenHandle(file256, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
                (long count, double waste) = ScanHandleParallelAsync(h, profile, HashSuiteIds.Blake3256V1, Segment4M, 2, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).GetAwaiter().GetResult();
                return (count, waste);
            }),
            ("Handle-Par-K4-B3", "BLAKE3", 4L * Segment4M + 512 * 1024, () =>
            {
                using SafeFileHandle h = File.OpenHandle(file256, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
                (long count, double waste) = ScanHandleParallelAsync(h, profile, HashSuiteIds.Blake3256V1, Segment4M, 4, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).GetAwaiter().GetResult();
                return (count, waste);
            }),
            ("Handle-Par-K8-B3", "BLAKE3", 8L * Segment4M + 512 * 1024, () =>
            {
                using SafeFileHandle h = File.OpenHandle(file256, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
                (long count, double waste) = ScanHandleParallelAsync(h, profile, HashSuiteIds.Blake3256V1, Segment4M, 8, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).GetAwaiter().GetResult();
                return (count, waste);
            }),
            ("FileStream-VerifyInt-RO-B3", "BLAKE3", 4L * VerifyRangeBytes, () =>
            {
                using FileStream c = OpenReadCli(file256);
                using FileStream m = OpenReadCli(csmB3);
                ManifestVerificationResult res = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("Invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("FileStream-VerifyInt-RW-B3", "BLAKE3", VerifyRangeBytes + CliFileStreamBufferBytes, () =>
            {
                using FileStream c = new(file256, FileMode.Open, FileAccess.ReadWrite, FileShare.Read, CliFileStreamBufferBytes, FileOptions.Asynchronous | FileOptions.SequentialScan);
                using FileStream m = OpenReadCli(csmB3);
                ManifestVerificationResult res = ChunkManifest.VerifyContentIntegrityAsync(c, m).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("Invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("Handle-VerifyInt-RW-W4-B3", "BLAKE3", 4L * VerifyRangeBytes, () =>
            {
                using SafeFileHandle h = File.OpenHandle(file256, FileMode.Open, FileAccess.ReadWrite, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
                using FileStream m = OpenReadCli(csmB3);
                ManifestVerificationResult res = VerifyHandleParallelAsync(h, m, 4).GetAwaiter().GetResult();
                if (!res.IsValid) throw new InvalidOperationException("Invalid.");
                return (res.Manifest.ContentLength, 0.0);
            }),
            ("FileStream-ScanAsync-S256", "SHA256", Read1M + CliFileStreamBufferBytes, () =>
            {
                long count = 0;
                using FileStream fs = OpenReadCli(file256);
                ChunkScanner.ScanAsync(fs, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, s256Opts).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("Handle-Seq-256K-S256", "SHA256", Read1M, () =>
            {
                using SafeFileHandle h = File.OpenHandle(file256, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.SequentialScan);
                long count = ScanHandleSequentialAsync(h, profile, HashSuiteIds.Sha256V1, Read256K, Read1M, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).GetAwaiter().GetResult();
                return (count, 0.0);
            }),
            ("Handle-Par-K4-S256", "SHA256", 4L * Segment4M + 512 * 1024, () =>
            {
                using SafeFileHandle h = File.OpenHandle(file256, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
                (long count, double waste) = ScanHandleParallelAsync(h, profile, HashSuiteIds.Sha256V1, Segment4M, 4, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).GetAwaiter().GetResult();
                return (count, waste);
            }),
        };

        return MeasureGroup("ExpC-Single-256M", length, rounds, "FileStream-ScanAsync-B3", lanes);
    }

    private static List<LaneStats> RunExperimentCMultiFile(
        string[] files,
        string[] csms,
        ChunkingKernelProfile profile,
        ChunkScanOptions b3Opts,
        int rounds)
    {
        long totalBytes = files.Sum(static f => new FileInfo(f).Length);
        foreach (string f in files) WarmFile(f);
        foreach (string c in csms) WarmFile(c);

        var lanes = new (string Name, string Suite, long Pool, Func<(long Check, double Waste)> Run)[]
        {
            ("MF-FileStream-ScanAsync-B3", "BLAKE3", files.Length * (Read1M + CliFileStreamBufferBytes), () =>
            {
                long total = 0;
                Task.WhenAll(files.Select(path => Task.Run(async () =>
                {
                    long count = 0;
                    await using FileStream fs = OpenReadCli(path);
                    await ChunkScanner.ScanAsync(fs, (info, _, _) => { count += info.Length; return ValueTask.CompletedTask; }, b3Opts).ConfigureAwait(false);
                    Interlocked.Add(ref total, count);
                }))).GetAwaiter().GetResult();
                return (total, 0.0);
            }),
            ("MF-Handle-Seq-256K-B3", "BLAKE3", files.Length * (long)Read1M, () =>
            {
                long total = 0;
                Task.WhenAll(files.Select(path => Task.Run(async () =>
                {
                    using SafeFileHandle h = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.SequentialScan);
                    long count = await ScanHandleSequentialAsync(h, profile, HashSuiteIds.Blake3256V1, Read256K, Read1M, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).ConfigureAwait(false);
                    Interlocked.Add(ref total, count);
                }))).GetAwaiter().GetResult();
                return (total, 0.0);
            }),
            ("MF-Handle-Par-K4-B3", "BLAKE3", files.Length * (4L * Segment4M + 512 * 1024), () =>
            {
                long total = 0;
                double wasteSum = 0;
                object gate = new();
                Task.WhenAll(files.Select(path => Task.Run(async () =>
                {
                    using SafeFileHandle h = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
                    (long count, double waste) = await ScanHandleParallelAsync(h, profile, HashSuiteIds.Blake3256V1, Segment4M, 4, (info, _, _) => ValueTask.CompletedTask, CancellationToken.None).ConfigureAwait(false);
                    Interlocked.Add(ref total, count);
                    lock (gate) wasteSum += waste;
                }))).GetAwaiter().GetResult();
                return (total, wasteSum / files.Length);
            }),
            ("MF-FileStream-VerifyInt-RO", "BLAKE3", files.Length * (4L * VerifyRangeBytes), () =>
            {
                long total = 0;
                Task.WhenAll(files.Zip(csms, (f, csm) => Task.Run(async () =>
                {
                    await using FileStream c = OpenReadCli(f);
                    await using FileStream m = OpenReadCli(csm);
                    ManifestVerificationResult res = await ChunkManifest.VerifyContentIntegrityAsync(c, m).ConfigureAwait(false);
                    if (!res.IsValid) throw new InvalidOperationException("Invalid.");
                    Interlocked.Add(ref total, res.Manifest.ContentLength);
                }))).GetAwaiter().GetResult();
                return (total, 0.0);
            }),
            ("MF-FileStream-VerifyInt-RW", "BLAKE3", files.Length * (VerifyRangeBytes + CliFileStreamBufferBytes), () =>
            {
                long total = 0;
                Task.WhenAll(files.Zip(csms, (f, csm) => Task.Run(async () =>
                {
                    await using FileStream c = new(f, FileMode.Open, FileAccess.ReadWrite, FileShare.Read, CliFileStreamBufferBytes, FileOptions.Asynchronous | FileOptions.SequentialScan);
                    await using FileStream m = OpenReadCli(csm);
                    ManifestVerificationResult res = await ChunkManifest.VerifyContentIntegrityAsync(c, m).ConfigureAwait(false);
                    if (!res.IsValid) throw new InvalidOperationException("Invalid.");
                    Interlocked.Add(ref total, res.Manifest.ContentLength);
                }))).GetAwaiter().GetResult();
                return (total, 0.0);
            }),
            ("MF-Handle-VerifyInt-RW-W4", "BLAKE3", files.Length * (4L * VerifyRangeBytes), () =>
            {
                long total = 0;
                Task.WhenAll(files.Zip(csms, (f, csm) => Task.Run(async () =>
                {
                    using SafeFileHandle h = File.OpenHandle(f, FileMode.Open, FileAccess.ReadWrite, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
                    await using FileStream m = OpenReadCli(csm);
                    ManifestVerificationResult res = await VerifyHandleParallelAsync(h, m, 4).ConfigureAwait(false);
                    if (!res.IsValid) throw new InvalidOperationException("Invalid.");
                    Interlocked.Add(ref total, res.Manifest.ContentLength);
                }))).GetAwaiter().GetResult();
                return (total, 0.0);
            }),
        };

        return MeasureGroup("ExpC-MultiFile-8x32M", totalBytes, rounds, "MF-FileStream-ScanAsync-B3", lanes);
    }

    private static List<LaneStats> MeasureGroup(
        string group,
        long bytes,
        int rounds,
        string baselineName,
        (string Name, string Suite, long Pool, Func<(long Check, double Waste)> Run)[] lanes)
    {
        // Warmup for tiered JIT promotion.
        foreach (var lane in lanes)
        {
            for (int w = 0; w < 3; w++)
            {
                (long check, _) = lane.Run();
                if (check != bytes)
                {
                    throw new InvalidOperationException($"{group}/{lane.Name} warmup returned {check} != {bytes}.");
                }
            }
        }
        Thread.Sleep(200);

        var allocSamples = new Dictionary<string, long>(lanes.Length);
        foreach (var lane in lanes)
        {
            long a0 = GC.GetTotalAllocatedBytes(precise: true);
            (long check, _) = lane.Run();
            long a1 = GC.GetTotalAllocatedBytes(precise: true);
            if (check != bytes)
            {
                throw new InvalidOperationException($"{group}/{lane.Name} alloc probe returned {check} != {bytes}.");
            }
            allocSamples[lane.Name] = a1 - a0;
        }
        Thread.Sleep(200);

        var wallSamples = lanes.ToDictionary(static l => l.Name, _ => new List<double>(rounds));
        var cpuSamples = lanes.ToDictionary(static l => l.Name, _ => new List<double>(rounds));
        var wasteSamples = lanes.ToDictionary(static l => l.Name, _ => new List<double>(rounds));

        Process proc = Process.GetCurrentProcess();

        for (int r = 0; r < rounds; r++)
        {
            int shift = r % lanes.Length;
            for (int i = 0; i < lanes.Length; i++)
            {
                var lane = lanes[(i + shift) % lanes.Length];
                TimeSpan cpu0 = proc.TotalProcessorTime;
                long t0 = Stopwatch.GetTimestamp();
                (long check, double waste) = lane.Run();
                double elapsedMs = Stopwatch.GetElapsedTime(t0).TotalMilliseconds;
                double cpuMs = (proc.TotalProcessorTime - cpu0).TotalMilliseconds;

                if (check != bytes)
                {
                    throw new InvalidOperationException($"{group}/{lane.Name} returned {check} != {bytes}.");
                }

                wallSamples[lane.Name].Add(elapsedMs);
                cpuSamples[lane.Name].Add(cpuMs);
                wasteSamples[lane.Name].Add(waste);
            }
        }

        double baselineP50 = Percentile(wallSamples[baselineName], 0.50);

        Console.WriteLine($"\n[{group}] bytes={bytes:N0} ({bytes / (1024.0 * 1024.0):F0} MiB), rounds={rounds}, baseline={baselineName}");
        Console.WriteLine($"{"Lane",-28} {"Suite",-7} {"p50 ms",8} {"p95 ms",8} {"min",7} {"max",7} {"IQR",7} {"GiB/s",7} {"vsBase",8} {"CPU ms",8} {"Alloc KiB",10} {"Pool MiB",9} {"Waste%",7}");
        Console.WriteLine(new string('-', 132));

        var results = new List<LaneStats>(lanes.Length);
        foreach (var lane in lanes)
        {
            List<double> ws = wallSamples[lane.Name];
            double p50 = Percentile(ws, 0.50);
            double p95 = Percentile(ws, 0.95);
            double min = ws.Min();
            double max = ws.Max();
            double iqr = Percentile(ws, 0.75) - Percentile(ws, 0.25);
            double gibPerSec = (bytes / (1024.0 * 1024.0 * 1024.0)) / (p50 / 1000.0);
            double ratio = baselineP50 / p50;
            double cpuP50 = Percentile(cpuSamples[lane.Name], 0.50);
            long allocP50 = allocSamples[lane.Name];
            double waste = wasteSamples[lane.Name].Average();

            Console.WriteLine(FormattableString.Invariant(
                $"{lane.Name,-28} {lane.Suite,-7} {p50,8:F2} {p95,8:F2} {min,7:F2} {max,7:F2} {iqr,7:F2} {gibPerSec,7:F2} {ratio,7:F2}x {cpuP50,8:F1} {allocP50 / 1024.0,10:F1} {lane.Pool / (1024.0 * 1024.0),9:F2} {waste,6:F2}%"));

            results.Add(new LaneStats(
                group,
                lane.Name,
                lane.Suite,
                bytes,
                rounds,
                p50,
                p95,
                min,
                max,
                iqr,
                gibPerSec,
                cpuP50,
                allocP50,
                lane.Pool,
                waste,
                ratio,
                ws.ToArray()));
        }

        return results;
    }

    // --- Direct candidate prototypes ---

    private static long ScanBoundariesDirect(ReadOnlySpan<byte> source, ChunkingKernelProfile profile)
    {
        var state = new ChunkBoundaryState(profile);
        int offset = 0;
        long total = 0;

        while (offset < source.Length)
        {
            ChunkBoundaryScanResult res = state.Scan(source[offset..]);
            offset += res.Consumed;
            if (res.HasBoundary)
            {
                total += res.CompletedChunkLength;
            }
        }

        total += state.Finish();
        return total;
    }

    private static BoundaryRecord[] CollectBoundariesDirect(ReadOnlySpan<byte> source, ChunkingKernelProfile profile)
    {
        var list = new List<BoundaryRecord>(Math.Max(1, source.Length / 65536 + 1));
        var state = new ChunkBoundaryState(profile);
        int offset = 0;
        long chunkStart = 0;

        while (offset < source.Length)
        {
            ChunkBoundaryScanResult res = state.Scan(source[offset..]);
            offset += res.Consumed;
            if (res.HasBoundary)
            {
                list.Add(new BoundaryRecord(chunkStart, res.CompletedChunkLength));
                chunkStart += res.CompletedChunkLength;
            }
        }

        int tail = state.Finish();
        if (tail > 0)
        {
            list.Add(new BoundaryRecord(chunkStart, tail));
        }

        return list.ToArray();
    }

    private static async Task<long> ScanBoundariesStreamAsync(Stream source, ChunkingKernelProfile profile)
    {
        byte[] buffer = ArrayPool<byte>.Shared.Rent(Read1M);
        try
        {
            var state = new ChunkBoundaryState(profile);
            int chunkStart = 0;
            int scanned = 0;
            int filled = 0;
            long total = 0;

            while (true)
            {
                if (buffer.Length - filled < Read256K && chunkStart > 0)
                {
                    int pending = filled - chunkStart;
                    buffer.AsSpan(chunkStart, pending).CopyTo(buffer);
                    chunkStart = 0;
                    scanned = pending;
                    filled = pending;
                }

                int requested = Math.Min(Read256K, buffer.Length - filled);
                int read = await source.ReadAsync(buffer.AsMemory(filled, requested)).ConfigureAwait(false);
                if (read == 0)
                {
                    break;
                }

                filled += read;
                while (scanned < filled)
                {
                    ChunkBoundaryScanResult res = state.Scan(buffer.AsSpan(scanned, filled - scanned));
                    scanned += res.Consumed;
                    if (res.HasBoundary)
                    {
                        total += res.CompletedChunkLength;
                        chunkStart = scanned;
                    }
                }
            }

            total += state.Finish();
            return total;
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
    }

    private static async Task<long> ScanReadOnlyMemoryAsync(
        ReadOnlyMemory<byte> source,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        ChunkScanHandler handler,
        CancellationToken cancellationToken)
    {
        var state = new ChunkBoundaryState(profile);
        int scanned = 0;
        int chunkStart = 0;
        long index = 0;
        long total = 0;

        while (scanned < source.Length)
        {
            cancellationToken.ThrowIfCancellationRequested();
            ChunkBoundaryScanResult res = state.Scan(source.Span[scanned..]);
            scanned += res.Consumed;

            if (!res.HasBoundary)
            {
                continue;
            }

            int len = res.CompletedChunkLength;
            ReadOnlyMemory<byte> slice = source.Slice(chunkStart, len);
            var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, slice.Span));
            await handler(new ChunkInfo(index++, chunkStart, len, id), slice, cancellationToken).ConfigureAwait(false);
            chunkStart = scanned;
            total += len;
        }

        int finalLen = state.Finish();
        if (finalLen > 0)
        {
            cancellationToken.ThrowIfCancellationRequested();
            ReadOnlyMemory<byte> slice = source.Slice(chunkStart, finalLen);
            var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, slice.Span));
            await handler(new ChunkInfo(index, chunkStart, finalLen, id), slice, cancellationToken).ConfigureAwait(false);
            total += finalLen;
        }

        return total;
    }

    private static async Task<long> ScanHandleSequentialAsync(
        SafeFileHandle handle,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        int readSize,
        int bufferSize,
        ChunkScanHandler handler,
        CancellationToken cancellationToken)
    {
        byte[] buffer = ArrayPool<byte>.Shared.Rent(bufferSize);
        try
        {
            var state = new ChunkBoundaryState(profile);
            long fileOffset = 0;
            int chunkStart = 0;
            int scanned = 0;
            int filled = 0;
            long chunkOffset = 0;
            long index = 0;

            while (true)
            {
                cancellationToken.ThrowIfCancellationRequested();
                if (bufferSize - filled < readSize && chunkStart > 0)
                {
                    int pending = filled - chunkStart;
                    buffer.AsSpan(chunkStart, pending).CopyTo(buffer);
                    chunkStart = 0;
                    scanned = pending;
                    filled = pending;
                }

                int requested = Math.Min(readSize, bufferSize - filled);
                int read = await RandomAccess
                    .ReadAsync(handle, buffer.AsMemory(filled, requested), fileOffset, cancellationToken)
                    .ConfigureAwait(false);
                if (read == 0)
                {
                    break;
                }

                fileOffset += read;
                filled += read;

                while (scanned < filled)
                {
                    ChunkBoundaryScanResult res = state.Scan(buffer.AsSpan(scanned, filled - scanned));
                    scanned += res.Consumed;
                    if (!res.HasBoundary)
                    {
                        continue;
                    }

                    int len = res.CompletedChunkLength;
                    var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, buffer.AsSpan(chunkStart, len)));
                    await handler(new ChunkInfo(index++, chunkOffset, len, id), buffer.AsMemory(chunkStart, len), cancellationToken)
                        .ConfigureAwait(false);
                    chunkOffset += len;
                    chunkStart = scanned;
                }
            }

            int finalLen = state.Finish();
            if (finalLen > 0)
            {
                cancellationToken.ThrowIfCancellationRequested();
                var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, buffer.AsSpan(chunkStart, finalLen)));
                await handler(new ChunkInfo(index, chunkOffset, finalLen, id), buffer.AsMemory(chunkStart, finalLen), cancellationToken)
                    .ConfigureAwait(false);
                chunkOffset += finalLen;
            }

            return chunkOffset;
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
    }

    private sealed class SegmentWork
    {
        public byte[] Buffer = null!;
        public int Length;
        public long FileOffset;
        public bool IsEof;
        public List<SpecChunk> SpecChunks = [];
        public Task WorkerTask = Task.CompletedTask;
    }

    private static async Task<(long TotalBytes, double WastePercent)> ScanHandleParallelAsync(
        SafeFileHandle handle,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        int segmentBytes,
        int maxWorkers,
        ChunkScanHandler handler,
        CancellationToken cancellationToken)
    {
        long totalLength = RandomAccess.GetLength(handle);
        if (totalLength == 0)
        {
            return (0, 0.0);
        }

        int maxChunk = profile.Maximum;
        byte[] carryTail = ArrayPool<byte>.Shared.Rent(maxChunk);
        byte[] stitchBuf = ArrayPool<byte>.Shared.Rent(maxChunk);
        var queue = new Queue<SegmentWork>(maxWorkers);
        using var cts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);

        long nextOffset = 0;
        long totalEmitted = 0;
        long wastedBytes = 0;
        long chunkIndex = 0;
        int carryLen = 0;

        try
        {
            // Prime sliding window.
            while (queue.Count < maxWorkers && nextOffset < totalLength)
            {
                queue.Enqueue(LaunchSegment(handle, nextOffset, totalLength, segmentBytes, profile, hashSuite, cts.Token));
                nextOffset = Math.Min(totalLength, nextOffset + segmentBytes);
            }

            while (queue.Count > 0)
            {
                SegmentWork work = queue.Dequeue();
                try
                {
                    await work.WorkerTask.ConfigureAwait(false);
                    byte[] segBuf = work.Buffer;
                    int segLen = work.Length;

                    int localPos = 0;
                    if (carryLen > 0)
                    {
                        int appendLen = Math.Min(maxChunk - carryLen, segLen);
                        carryTail.AsSpan(0, carryLen).CopyTo(stitchBuf);
                        segBuf.AsSpan(0, appendLen).CopyTo(stitchBuf.AsSpan(carryLen));
                        int stitchLen = carryLen + appendLen;

                        var stitchState = new ChunkBoundaryState(profile);
                        ChunkBoundaryScanResult sr = stitchState.Scan(stitchBuf.AsSpan(0, stitchLen));
                        int straddleLen;
                        if (sr.HasBoundary)
                        {
                            straddleLen = sr.CompletedChunkLength;
                        }
                        else if (work.IsEof && stitchLen == carryLen + segLen)
                        {
                            straddleLen = stitchState.Finish();
                        }
                        else
                        {
                            // Should not happen since carryLen + appendLen covers maxChunk or EOF.
                            throw new InvalidOperationException("Straddle failed to reach boundary or EOF.");
                        }

                        var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, stitchBuf.AsSpan(0, straddleLen)));
                        await handler(new ChunkInfo(chunkIndex++, totalEmitted, straddleLen, id), stitchBuf.AsMemory(0, straddleLen), cancellationToken)
                            .ConfigureAwait(false);
                        totalEmitted += straddleLen;
                        localPos = straddleLen - carryLen;
                        carryLen = 0;
                    }

                    // Advance sequentially inside segBuf until converging with any speculative cut start.
                    var state = new ChunkBoundaryState(profile);
                    int specIdx = 0;
                    while (specIdx < work.SpecChunks.Count && work.SpecChunks[specIdx].Start < localPos)
                    {
                        wastedBytes += work.SpecChunks[specIdx].Length;
                        specIdx++;
                    }

                    int scanned = localPos;
                    int chunkStart = localPos;
                    bool converged = false;

                    while (specIdx < work.SpecChunks.Count && work.SpecChunks[specIdx].Start == chunkStart)
                    {
                        converged = true;
                        break;
                    }

                    while (!converged && scanned < segLen)
                    {
                        ChunkBoundaryScanResult res = state.Scan(segBuf.AsSpan(scanned, segLen - scanned));
                        scanned += res.Consumed;
                        if (!res.HasBoundary)
                        {
                            continue;
                        }

                        int len = res.CompletedChunkLength;
                        var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, segBuf.AsSpan(chunkStart, len)));
                        await handler(new ChunkInfo(chunkIndex++, totalEmitted, len, id), segBuf.AsMemory(chunkStart, len), cancellationToken)
                            .ConfigureAwait(false);
                        totalEmitted += len;
                        chunkStart = scanned;

                        while (specIdx < work.SpecChunks.Count && work.SpecChunks[specIdx].Start < chunkStart)
                        {
                            wastedBytes += work.SpecChunks[specIdx].Length;
                            specIdx++;
                        }

                        if (specIdx < work.SpecChunks.Count && work.SpecChunks[specIdx].Start == chunkStart)
                        {
                            converged = true;
                            break;
                        }
                    }

                    if (converged)
                    {
                        for (int i = specIdx; i < work.SpecChunks.Count; i++)
                        {
                            SpecChunk sc = work.SpecChunks[i];
                            await handler(new ChunkInfo(chunkIndex++, totalEmitted, sc.Length, sc.Id), segBuf.AsMemory(sc.Start, sc.Length), cancellationToken)
                                .ConfigureAwait(false);
                            totalEmitted += sc.Length;
                            chunkStart = sc.Start + sc.Length;
                        }
                    }

                    int remaining = segLen - chunkStart;
                    if (work.IsEof)
                    {
                        // Flush any remaining tail in strict order (guaranteed <= maxChunk or single remaining range).
                        var tailState = new ChunkBoundaryState(profile);
                        int ts = chunkStart;
                        int tStart = chunkStart;
                        while (ts < segLen)
                        {
                            ChunkBoundaryScanResult tr = tailState.Scan(segBuf.AsSpan(ts, segLen - ts));
                            ts += tr.Consumed;
                            if (tr.HasBoundary)
                            {
                                int len = tr.CompletedChunkLength;
                                var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, segBuf.AsSpan(tStart, len)));
                                await handler(new ChunkInfo(chunkIndex++, totalEmitted, len, id), segBuf.AsMemory(tStart, len), cancellationToken)
                                    .ConfigureAwait(false);
                                totalEmitted += len;
                                tStart = ts;
                            }
                        }
                        int lastLen = tailState.Finish();
                        if (lastLen > 0)
                        {
                            var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, segBuf.AsSpan(tStart, lastLen)));
                            await handler(new ChunkInfo(chunkIndex++, totalEmitted, lastLen, id), segBuf.AsMemory(tStart, lastLen), cancellationToken)
                                .ConfigureAwait(false);
                            totalEmitted += lastLen;
                        }
                    }
                    else
                    {
                        // Wait — if remaining > maxChunk (shouldn't happen when converged unless spec stopped early), drain up to <= maxChunk.
                        while (remaining > maxChunk)
                        {
                            var extraState = new ChunkBoundaryState(profile);
                            int es = chunkStart;
                            ChunkBoundaryScanResult er = extraState.Scan(segBuf.AsSpan(es, segLen - es));
                            es += er.Consumed;
                            if (!er.HasBoundary)
                            {
                                throw new InvalidOperationException("Unexpected non-boundary with remaining > maxChunk.");
                            }
                            int len = er.CompletedChunkLength;
                            var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, segBuf.AsSpan(chunkStart, len)));
                            await handler(new ChunkInfo(chunkIndex++, totalEmitted, len, id), segBuf.AsMemory(chunkStart, len), cancellationToken)
                                .ConfigureAwait(false);
                            totalEmitted += len;
                            chunkStart = es;
                            remaining = segLen - chunkStart;
                        }

                        if (remaining > 0)
                        {
                            segBuf.AsSpan(chunkStart, remaining).CopyTo(carryTail);
                            carryLen = remaining;
                        }
                    }
                }
                finally
                {
                    ArrayPool<byte>.Shared.Return(work.Buffer);
                }

                if (nextOffset < totalLength)
                {
                    queue.Enqueue(LaunchSegment(handle, nextOffset, totalLength, segmentBytes, profile, hashSuite, cts.Token));
                    nextOffset = Math.Min(totalLength, nextOffset + segmentBytes);
                }
            }

            double wastePct = totalLength > 0 ? (100.0 * wastedBytes / totalLength) : 0.0;
            return (totalEmitted, wastePct);
        }
        catch
        {
            await cts.CancelAsync().ConfigureAwait(false);
            while (queue.Count > 0)
            {
                SegmentWork w = queue.Dequeue();
                try { await w.WorkerTask.ConfigureAwait(false); } catch { }
                ArrayPool<byte>.Shared.Return(w.Buffer);
            }
            throw;
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(carryTail);
            ArrayPool<byte>.Shared.Return(stitchBuf);
        }
    }

    private static SegmentWork LaunchSegment(
        SafeFileHandle handle,
        long fileOffset,
        long totalLength,
        int segmentBytes,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        CancellationToken token)
    {
        int len = (int)Math.Min(segmentBytes, totalLength - fileOffset);
        var work = new SegmentWork
        {
            Buffer = ArrayPool<byte>.Shared.Rent(len),
            Length = len,
            FileOffset = fileOffset,
            IsEof = fileOffset + len >= totalLength,
        };

        work.WorkerTask = Task.Run(async () =>
        {
            int filled = 0;
            while (filled < len)
            {
                int want = Math.Min(Read1M, len - filled);
                int read = await RandomAccess
                    .ReadAsync(handle, work.Buffer.AsMemory(filled, want), fileOffset + filled, token)
                    .ConfigureAwait(false);
                if (read == 0)
                {
                    work.Length = filled;
                    work.IsEof = true;
                    break;
                }
                filled += read;
            }

            // Speculative cut + hash from local offset 0 (skip if this is the first segment? Wait: offset 0 is ALWAYS exact!).
            var state = new ChunkBoundaryState(profile);
            int scanned = 0;
            int chunkStart = 0;
            int segLen = work.Length;

            while (scanned < segLen)
            {
                ChunkBoundaryScanResult res = state.Scan(work.Buffer.AsSpan(scanned, segLen - scanned));
                scanned += res.Consumed;
                if (!res.HasBoundary)
                {
                    continue;
                }

                int chunkLen = res.CompletedChunkLength;
                var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, work.Buffer.AsSpan(chunkStart, chunkLen)));
                work.SpecChunks.Add(new SpecChunk(chunkStart, chunkLen, id));
                chunkStart = scanned;
            }

            if (work.IsEof)
            {
                int tailLen = state.Finish();
                if (tailLen > 0)
                {
                    var id = new ChunkId(HashSuiteHasher.Hash(hashSuite, work.Buffer.AsSpan(chunkStart, tailLen)));
                    work.SpecChunks.Add(new SpecChunk(chunkStart, tailLen, id));
                }
            }
        }, CancellationToken.None);

        return work;
    }

    // Direct SafeFileHandle parallel verifier mirroring CsmIntegrityVerifier.ParallelSlices
    // (works even on FileAccess.ReadWrite handles where CsmIntegrityVerifier falls back to sequential V1).
    private sealed class VerifySliceRange(ulong offset)
    {
        public ulong Offset { get; } = offset;
        public List<CsmChunkEntry> Records { get; } = [];
        public long Bytes { get; private set; }

        public bool CanTake(uint length) =>
            Records.Count < VerifyRangeRecords && Bytes + length <= VerifyRangeBytes;

        public void Add(CsmChunkEntry entry)
        {
            Records.Add(entry);
            Bytes += entry.Length;
        }
    }

    private static async Task<ManifestVerificationResult> VerifyHandleParallelAsync(
        SafeFileHandle handle,
        Stream manifest,
        int workers)
    {
        using CsmStreamReaderCore reader = await CsmStreamReaderCore
            .OpenAsync(manifest, CancellationToken.None)
            .ConfigureAwait(false);

        long fileLength = RandomAccess.GetLength(handle);
        int actualWorkers = (int)Math.Min(workers, Math.Max(1, (fileLength + VerifyRangeBytes - 1) / VerifyRangeBytes));
        HashSuiteId hashSuite = reader.HashSuite;
        var channel = Channel.CreateBounded<VerifySliceRange>(new BoundedChannelOptions(2 * actualWorkers)
        {
            SingleWriter = true,
            FullMode = BoundedChannelFullMode.Wait,
        });
        int hasMismatch = 0;

        Task[] tasks = Enumerable.Range(0, actualWorkers).Select(_ => Task.Run(async () =>
        {
            byte[] buf = ArrayPool<byte>.Shared.Rent(VerifyRangeBytes);
            try
            {
                await foreach (VerifySliceRange range in channel.Reader.ReadAllAsync().ConfigureAwait(false))
                {
                    if (Volatile.Read(ref hasMismatch) != 0)
                    {
                        continue;
                    }

                    int filled = 0;
                    int wantTotal = checked((int)range.Bytes);
                    while (filled < wantTotal)
                    {
                        int want = Math.Min(Read1M, wantTotal - filled);
                        int read = await RandomAccess
                            .ReadAsync(handle, buf.AsMemory(filled, want), checked((long)range.Offset + filled))
                            .ConfigureAwait(false);
                        if (read == 0)
                        {
                            break;
                        }
                        filled += read;
                    }

                    foreach (CsmChunkEntry rec in range.Records)
                    {
                        int start = checked((int)(rec.Offset - range.Offset));
                        if (start + rec.Length > filled
                            || HashSuiteHasher.Hash(hashSuite, buf.AsSpan(start, (int)rec.Length)) != rec.Id.Value)
                        {
                            Interlocked.Exchange(ref hasMismatch, 1);
                            break;
                        }
                    }
                }
            }
            finally
            {
                ArrayPool<byte>.Shared.Return(buf);
            }
        })).ToArray();

        var batch = new CsmChunkEntry[VerifyBatchSize];
        VerifySliceRange? current = null;

        while (true)
        {
            int count = await reader.ReadAsync(batch, CancellationToken.None).ConfigureAwait(false);
            if (count == 0)
            {
                break;
            }

            for (int i = 0; i < count; i++)
            {
                if (current is not null && !current.CanTake(batch[i].Length))
                {
                    await channel.Writer.WriteAsync(current).ConfigureAwait(false);
                    current = null;
                }

                current ??= new VerifySliceRange(batch[i].Offset);
                current.Add(batch[i]);
            }
        }

        if (current is not null)
        {
            await channel.Writer.WriteAsync(current).ConfigureAwait(false);
        }

        channel.Writer.TryComplete();
        await Task.WhenAll(tasks).ConfigureAwait(false);

        CsmReadResult manifestResult = reader.Result;
        bool mismatch = Volatile.Read(ref hasMismatch) != 0 || (ulong)fileLength != manifestResult.ContentLength;
        return new ManifestVerificationResult(
            ManifestResultMapper.FromReadResult(manifestResult),
            ManifestResultMapper.MapFailures(manifestResult.Failures)
                | (mismatch ? ManifestVerificationFailure.Content : ManifestVerificationFailure.None),
            contentBoundariesVerified: false);
    }

    // --- Helpers ---

    private static ChunkRecord[] CollectChunksMemoryStream(byte[] bytes, ChunkScanOptions opts)
    {
        var list = new List<ChunkRecord>();
        using var ms = new MemoryStream(bytes, writable: false);
        ChunkScanner.ScanAsync(ms, (info, _, _) =>
        {
            list.Add(new ChunkRecord(info.Offset, info.Length, info.Id));
            return ValueTask.CompletedTask;
        }, opts).GetAwaiter().GetResult();
        return list.ToArray();
    }

    private static ChunkRecord[] CollectChunksReadOnlyMemory(byte[] bytes, ChunkingKernelProfile profile, HashSuiteId suite)
    {
        var list = new List<ChunkRecord>();
        ScanReadOnlyMemoryAsync(bytes.AsMemory(), profile, suite, (info, slice, _) =>
        {
            if (!bytes.AsSpan((int)info.Offset, info.Length).SequenceEqual(slice.Span))
            {
                throw new InvalidOperationException("ReadOnlyMemory slice content mismatch.");
            }
            list.Add(new ChunkRecord(info.Offset, info.Length, info.Id));
            return ValueTask.CompletedTask;
        }, CancellationToken.None).GetAwaiter().GetResult();
        return list.ToArray();
    }

    private static ChunkRecord[] CollectChunksHandleSeq(string path, ChunkingKernelProfile profile, HashSuiteId suite, int readSize, int bufSize)
    {
        var list = new List<ChunkRecord>();
        using SafeFileHandle h = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.SequentialScan);
        ScanHandleSequentialAsync(h, profile, suite, readSize, bufSize, (info, _, _) =>
        {
            list.Add(new ChunkRecord(info.Offset, info.Length, info.Id));
            return ValueTask.CompletedTask;
        }, CancellationToken.None).GetAwaiter().GetResult();
        return list.ToArray();
    }

    private static ChunkRecord[] CollectChunksHandleParallel(string path, ChunkingKernelProfile profile, HashSuiteId suite, int segBytes, int workers, out double waste)
    {
        var list = new List<ChunkRecord>();
        using SafeFileHandle h = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
        (_, waste) = ScanHandleParallelAsync(h, profile, suite, segBytes, workers, (info, _, _) =>
        {
            list.Add(new ChunkRecord(info.Offset, info.Length, info.Id));
            return ValueTask.CompletedTask;
        }, CancellationToken.None).GetAwaiter().GetResult();
        return list.ToArray();
    }

    private static void AssertBoundariesEqual(string label, ChunkRecord[] expected, BoundaryRecord[] actual)
    {
        if (expected.Length != actual.Length)
        {
            throw new InvalidOperationException($"{label}: count {actual.Length} != {expected.Length}");
        }
        for (int i = 0; i < expected.Length; i++)
        {
            if (expected[i].Offset != actual[i].Offset || expected[i].Length != actual[i].Length)
            {
                throw new InvalidOperationException($"{label}[{i}]: ({actual[i].Offset},{actual[i].Length}) != ({expected[i].Offset},{expected[i].Length})");
            }
        }
    }

    private static void AssertChunksEqual(string label, ChunkRecord[] expected, ChunkRecord[] actual)
    {
        if (expected.Length != actual.Length)
        {
            throw new InvalidOperationException($"{label}: count {actual.Length} != {expected.Length}");
        }
        for (int i = 0; i < expected.Length; i++)
        {
            if (expected[i] != actual[i])
            {
                throw new InvalidOperationException($"{label}[{i}]: {actual[i]} != {expected[i]}");
            }
        }
    }

    private static FileStream OpenReadCli(string path) =>
        new(path, new FileStreamOptions
        {
            Access = FileAccess.Read,
            Mode = FileMode.Open,
            Share = FileShare.Read,
            Options = FileOptions.Asynchronous | FileOptions.SequentialScan,
            BufferSize = CliFileStreamBufferBytes,
        });

    private static void WriteManifest(string contentPath, string csmPath, HashSuiteId suite)
    {
        using FileStream content = OpenReadCli(contentPath);
        using FileStream dest = new(csmPath, FileMode.Create, FileAccess.Write, FileShare.None, 64 * 1024);
        ChunkManifest.CreateAsync(content, dest, new ManifestCreationOptions { HashSuite = suite })
            .GetAwaiter().GetResult();
    }

    private static void WriteLargeDeterministicFile(string path, int sizeMiB, ulong seed)
    {
        byte[] buf = new byte[4 * 1024 * 1024];
        var rng = new DeterministicPrng(seed);
        using var fs = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.None, 256 * 1024);
        int written = 0;
        while (written < sizeMiB)
        {
            rng.Fill(buf);
            fs.Write(buf, 0, buf.Length);
            written += 4;
        }
    }

    private static void WarmFile(string path)
    {
        byte[] buf = ArrayPool<byte>.Shared.Rent(Read1M);
        try
        {
            using FileStream fs = OpenReadCli(path);
            while (fs.Read(buf, 0, buf.Length) > 0)
            {
            }
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buf);
        }
    }

    private static double Percentile(List<double> values, double p)
    {
        if (values.Count == 0) return double.NaN;
        double[] sorted = [.. values];
        Array.Sort(sorted);
        double pos = p * (sorted.Length - 1);
        int lo = (int)Math.Floor(pos);
        int hi = (int)Math.Ceiling(pos);
        return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
    }

    private static int GetIntArg(string[] args, string flag, int fallback)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (string.Equals(args[i], flag, StringComparison.OrdinalIgnoreCase)
                && int.TryParse(args[i + 1], NumberStyles.Integer, CultureInfo.InvariantCulture, out int v))
            {
                return v;
            }
        }
        return fallback;
    }

    private static string? GetStringArg(string[] args, string flag)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (string.Equals(args[i], flag, StringComparison.OrdinalIgnoreCase))
            {
                return args[i + 1];
            }
        }
        return null;
    }
}
