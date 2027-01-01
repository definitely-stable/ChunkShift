using System.Buffers;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using ChunkShift.Benchmarks.Lab;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

namespace ChunkShift.Benchmarks;

/// <summary>
/// CORE011-SCAN-006 (#153, #127) research, exactness, and benchmark harness:
/// bounded cross-chunk hash-only parallelism (no speculative cutting) with explicit
/// byte and chunk caps, ordered non-concurrent callback delivery, cooperative cancellation
/// with worker drain, borrowed-memory lease safety, Amdahl stage attribution, non-seekable
/// stream lanes, and honest multi-file concurrency policies on top of AVX2 + widened I/O.
/// </summary>
internal static class Scan006BenchmarkHarness
{
    private const int DefaultRounds = 9;
    private const int DefaultSizeMiB = 64;
    private static readonly int[] AmdahlWorkers = [1, 2, 4, 8];
    private static readonly int[] AmdahlParallelWorkers = [2, 4, 8];

    internal sealed class ScanTelemetry
    {
        public long PeakPooledBytes;
        public long BytesCopied;
        public long BatchesDispatched;
        public long ChunksHashed;
        public long AllocatedBytes;
        public int Gen0;
        public int Gen1;
        public int Gen2;
    }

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
                if (grant <= 0)
                {
                    return 0;
                }

                if (Interlocked.CompareExchange(ref _available, current - grant, current) == current)
                {
                    return grant;
                }
            }
        }

        public void Release(int count)
        {
            if (count > 0)
            {
                Interlocked.Add(ref _available, count);
            }
        }
    }

    private sealed class NonSeekableStream : Stream
    {
        private readonly Stream _inner;
        private readonly int _maxReadBytes;

        public NonSeekableStream(Stream inner, int maxReadBytes = int.MaxValue)
        {
            _inner = inner;
            _maxReadBytes = maxReadBytes;
        }

        public override bool CanRead => _inner.CanRead;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException("Stream is non-seekable.");

        public override long Position
        {
            get => throw new NotSupportedException("Stream is non-seekable.");
            set => throw new NotSupportedException("Stream is non-seekable.");
        }

        public override void Flush() => _inner.Flush();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException("Stream is non-seekable.");
        public override void SetLength(long value) => throw new NotSupportedException("Stream is non-seekable.");
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException("Stream is non-seekable.");

        public override int Read(byte[] buffer, int offset, int count) =>
            _inner.Read(buffer, offset, Math.Min(count, _maxReadBytes));

        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default) =>
            _inner.ReadAsync(buffer.Length > _maxReadBytes ? buffer[.._maxReadBytes] : buffer, cancellationToken);

        public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
            _inner.ReadAsync(buffer, offset, Math.Min(count, _maxReadBytes), cancellationToken);
    }

    private sealed class ChunkEntryList
    {
        public (int Start, int Length)[] Ranges;
        public ChunkId[] Ids;
        public int Count;

        public ChunkEntryList(int maxChunks)
        {
            Ranges = new (int, int)[maxChunks];
            Ids = new ChunkId[maxChunks];
        }

        public void Clear() => Count = 0;

        public void Add(int start, int length)
        {
            Ranges[Count++] = (start, length);
        }
    }

    private sealed record ScanConfig(
        string Label,
        bool Pipelined,
        int Workers,
        int BatchBytes,
        int MaxChunks);

    private sealed record MultiFilePolicy(
        string Label,
        bool Pipelined,
        int Workers,
        int BatchBytes,
        int MaxChunks,
        BudgetMode Mode);

    private enum BudgetMode
    {
        None,
        PerScan,
        PerBatch,
        ActiveGate,
    }

    public static int Run(string[] args)
    {
        int rounds = GetIntArg(args, "--rounds", DefaultRounds);
        int sizeMiB = GetIntArg(args, "--size-mib", DefaultSizeMiB);
        bool verifyOnly = args.Contains("--verify-only");

        Console.WriteLine("=== CORE011-SCAN-006 Environment ===");
        Console.WriteLine($"Runtime: {RuntimeInformation.FrameworkDescription}");
        Console.WriteLine($"OS: {RuntimeInformation.OSDescription}");
        Console.WriteLine($"Arch: {RuntimeInformation.ProcessArchitecture}, LogicalCores: {Environment.ProcessorCount}");
        Console.WriteLine($"Rounds: {rounds}, SingleSize: {sizeMiB} MiB, VerifyOnly: {verifyOnly}");
        Console.WriteLine($"ProdIoBuffer: {ChunkingKernel.IoBufferSize / 1024} KiB, ProdBufferCap: {4 * ChunkingKernel.IoBufferSize / 1024} KiB");
        Console.WriteLine();

        FastCdcProfile profile = FastCdcProfile.CreateStable64K();
        var kernelProfile = ChunkingKernelProfile.FastCdcGear(profile);

        string workspace = Path.Combine(Path.GetTempPath(), "chunkshift-scan006-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(workspace);

        try
        {
            byte[] dataSingle = new byte[sizeMiB * 1024 * 1024];
            new DeterministicPrng(0x5CA6_0006_2026UL).Fill(dataSingle);
            string fileSingle = Path.Combine(workspace, $"random-{sizeMiB}m.bin");
            File.WriteAllBytes(fileSingle, dataSingle);
            WarmupFile(fileSingle);

            byte[] data16 = dataSingle.Length >= 16 * 1024 * 1024
                ? dataSingle[..(16 * 1024 * 1024)]
                : dataSingle;
            byte[] allZero4 = new byte[4 * 1024 * 1024];
            byte[] periodic4 = new byte[4 * 1024 * 1024];
            for (int i = 0; i < periodic4.Length; i++)
            {
                periodic4[i] = (byte)((i * 37 + 13) % 17);
            }

            Console.WriteLine("=== Step 1: Exactness, ManifestId/FileDigest, Ordering, Lease Safety & Cancellation Verification ===");
            VerifyAll(data16, dataSingle, fileSingle, allZero4, periodic4, profile, kernelProfile);

            if (verifyOnly)
            {
                Console.WriteLine("\n--verify-only complete.");
                return 0;
            }

            // Prepare multi-file corpus (4x64 MiB and 8x32 MiB = 256 MiB aggregate each).
            string[] files4x64 = new string[4];
            for (int i = 0; i < 4; i++)
            {
                files4x64[i] = Path.Combine(workspace, $"mf4-{i}.bin");
                WriteLargeDeterministicFile(files4x64[i], 64, 0x5CA6_4000_0000UL + (ulong)i);
                WarmupFile(files4x64[i]);
            }

            string[] files8x32 = new string[8];
            byte[][] mem8x32 = new byte[8][];
            for (int i = 0; i < 8; i++)
            {
                files8x32[i] = Path.Combine(workspace, $"mf8-{i}.bin");
                mem8x32[i] = new byte[32 * 1024 * 1024];
                new DeterministicPrng(0x5CA6_8000_0000UL + (ulong)i).Fill(mem8x32[i]);
                File.WriteAllBytes(files8x32[i], mem8x32[i]);
                WarmupFile(files8x32[i]);
            }

            Console.WriteLine($"\n=== Step 2: Amdahl Stage Attribution ({sizeMiB} MiB in-memory, origin/main AVX2 + Blake3 3.1.0) ===");
            RunAmdahlAttribution(dataSingle, sizeMiB, kernelProfile, rounds);

            // Exact power-of-2 ArrayPool<byte>.Shared slab capacities (batch + 256 KiB max chunk):
            // 768K + 256K = 1 MiB, 1792K + 256K = 2 MiB, 3840K + 256K = 4 MiB.
            var singleConfigs = new ScanConfig[]
            {
                new("Prod-Seq(K=1)", Pipelined: false, Workers: 1, BatchBytes: 768 * 1024, MaxChunks: 64),
                new("Batch-768K-W4", Pipelined: false, Workers: 4, BatchBytes: 768 * 1024, MaxChunks: 64),
                new("Batch-3840K-W4", Pipelined: false, Workers: 4, BatchBytes: 3840 * 1024, MaxChunks: 128),
                new("Pipe-768K-W1", Pipelined: true, Workers: 1, BatchBytes: 768 * 1024, MaxChunks: 64),
                new("Pipe-768K-W2", Pipelined: true, Workers: 2, BatchBytes: 768 * 1024, MaxChunks: 64),
                new("Pipe-768K-W4", Pipelined: true, Workers: 4, BatchBytes: 768 * 1024, MaxChunks: 64),
                new("Pipe-1792K-W1", Pipelined: true, Workers: 1, BatchBytes: 1792 * 1024, MaxChunks: 128),
                new("Pipe-1792K-W4", Pipelined: true, Workers: 4, BatchBytes: 1792 * 1024, MaxChunks: 128),
            };

            Console.WriteLine($"\n=== Step 3: Single-File & Non-Seekable Matrix ({sizeMiB} MiB, {rounds} alternating paired rounds) ===");
            RunSingleFileMatrix(fileSingle, dataSingle, sizeMiB, kernelProfile, singleConfigs, rounds);

            Console.WriteLine($"\n=== Step 4: End-to-End Manifest Creation Check ({sizeMiB} MiB, CsmEncoderSession -> ManifestId + FileDigest) ===");
            RunManifestCreateMatrix(fileSingle, dataSingle, sizeMiB, kernelProfile, rounds);

            Console.WriteLine($"\n=== Step 5: Multi-File Concurrency Lanes (256 MiB aggregate/round) ===");
            var mfPolicies = new MultiFilePolicy[]
            {
                new("SeqPerFile(K=1)", Pipelined: false, Workers: 1, BatchBytes: 768 * 1024, MaxChunks: 64, BudgetMode.None),
                new("Pipe768K-W1-Unthr", Pipelined: true, Workers: 1, BatchBytes: 768 * 1024, MaxChunks: 64, BudgetMode.None),
                new("Pipe768K-W1-ScanBgt", Pipelined: true, Workers: 1, BatchBytes: 768 * 1024, MaxChunks: 64, BudgetMode.PerScan),
                new("Pipe768K-W1-BatBgt", Pipelined: true, Workers: 1, BatchBytes: 768 * 1024, MaxChunks: 64, BudgetMode.PerBatch),
                new("Pipe768K-W1-ActGate", Pipelined: true, Workers: 1, BatchBytes: 768 * 1024, MaxChunks: 64, BudgetMode.ActiveGate),
                new("Batch3840K-W4-Unthr", Pipelined: false, Workers: 4, BatchBytes: 3840 * 1024, MaxChunks: 128, BudgetMode.None),
                new("Pipe1792K-W4-Unthr", Pipelined: true, Workers: 4, BatchBytes: 1792 * 1024, MaxChunks: 128, BudgetMode.None),
                new("Pipe1792K-W4-BatBgt", Pipelined: true, Workers: 4, BatchBytes: 1792 * 1024, MaxChunks: 128, BudgetMode.PerBatch),
            };

            int mfRounds = Math.Max(7, rounds - 2);
            RunMultiFileFileLane("file-4x64MiB", files4x64, 256, kernelProfile, mfPolicies, mfRounds);
            RunMultiFileFileLane("file-8x32MiB", files8x32, 256, kernelProfile, mfPolicies, mfRounds);
            RunMultiFileNonSeekMemLane("nonseek-mem-8x32MiB", mem8x32, 256, kernelProfile, mfPolicies, mfRounds);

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

    private static void WarmupFile(string path)
    {
        byte[] buf = new byte[256 * 1024];
        using var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.SequentialScan);
        while (fs.Read(buf, 0, buf.Length) > 0)
        {
        }
    }

    private static void VerifyAll(
        byte[] data16,
        byte[] dataSingle,
        string fileSingle,
        byte[] allZero4,
        byte[] periodic4,
        FastCdcProfile fastCdcProfile,
        ChunkingKernelProfile kernelProfile)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        var configs = new ScanConfig[]
        {
            new("Batch-768K-W4", false, 4, 768 * 1024, 64),
            new("Batch-3840K-W4", false, 4, 3840 * 1024, 128),
            new("Pipe-768K-W1", true, 1, 768 * 1024, 64),
            new("Pipe-768K-W2", true, 2, 768 * 1024, 64),
            new("Pipe-768K-W4", true, 4, 768 * 1024, 64),
            new("Pipe-1792K-W1", true, 1, 1792 * 1024, 128),
            new("Pipe-1792K-W4", true, 4, 1792 * 1024, 128),
            new("Batch-Cap8-W4", false, 4, 768 * 1024, 8),
            new("Pipe-Cap8-W4", true, 4, 768 * 1024, 8),
        };

        var edgeBuffers = new (string Name, byte[] Bytes)[]
        {
            ("empty", []),
            ("1-byte", [0x42]),
            ("min-minus-1", data16[..(fastCdcProfile.Minimum - 1)]),
            ("min", data16[..fastCdcProfile.Minimum]),
            ("min+62", data16[..(fastCdcProfile.Minimum + 62)]),
            ("min+63", data16[..(fastCdcProfile.Minimum + 63)]),
            ("min+64", data16[..(fastCdcProfile.Minimum + 64)]),
            ("max", data16[..fastCdcProfile.Maximum]),
            ("all-zero-4m", allZero4),
            ("periodic17-4m", periodic4),
        };

        foreach (HashSuiteId suite in suites)
        {
            ChunkKernelChunk[] ref16 = ChunkingReference.Chunk(data16, kernelProfile, suite);
            ManifestInfo expectedManifest16 = CreateProductionManifest(data16, suite);

            const int startOff = 77777;
            ChunkKernelChunk[] refSlice = ChunkingReference.Chunk(data16.AsSpan(startOff), kernelProfile, suite);
            ManifestInfo expectedManifestSlice = CreateProductionManifest(data16.AsSpan(startOff), suite);

            ChunkKernelChunk[] refSingle = ChunkingReference.Chunk(dataSingle, kernelProfile, suite);
            ManifestInfo expectedManifestSingle = CreateProductionManifest(dataSingle, suite);

            foreach (ScanConfig cfg in configs)
            {
                // MemoryStream full 16 MiB
                using (var ms = new MemoryStream(data16, writable: false))
                {
                    VerifyOneScan(ms, kernelProfile, fastCdcProfile, suite, cfg, ref16, expectedManifest16, yieldAsync: false, $"Mem16-{suite.Value}-{cfg.Label}");
                }

                // Non-zero initial Position
                using (var ms = new MemoryStream(data16, writable: false))
                {
                    ms.Position = startOff;
                    VerifyOneScan(ms, kernelProfile, fastCdcProfile, suite, cfg, refSlice, expectedManifestSlice, yieldAsync: false, $"Slice-{suite.Value}-{cfg.Label}");
                    if (ms.Position != ms.Length)
                    {
                        throw new InvalidOperationException($"Position mismatch in Slice-{suite.Value}-{cfg.Label}");
                    }
                }

                // Non-seekable stream with 64 KiB short reads + async Task.Yield callback lease & non-concurrency check
                using (var ms = new MemoryStream(data16, writable: false))
                using (var ns = new NonSeekableStream(ms, maxReadBytes: 64 * 1024))
                {
                    VerifyOneScan(ns, kernelProfile, fastCdcProfile, suite, cfg, ref16, expectedManifest16, yieldAsync: true, $"NonSeek64K-Yield-{suite.Value}-{cfg.Label}");
                }

                // FileStream full single size
                using (var fs = new FileStream(fileSingle, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan))
                {
                    VerifyOneScan(fs, kernelProfile, fastCdcProfile, suite, cfg, refSingle, expectedManifestSingle, yieldAsync: false, $"File-{suite.Value}-{cfg.Label}");
                }

                // Edge cases
                foreach (var edge in edgeBuffers)
                {
                    ChunkKernelChunk[] expectedEdge = ChunkingReference.Chunk(edge.Bytes, kernelProfile, suite);
                    ManifestInfo expectedEdgeManifest = CreateProductionManifest(edge.Bytes, suite);
                    using var ms = new MemoryStream(edge.Bytes, writable: false);
                    VerifyOneScan(ms, kernelProfile, fastCdcProfile, suite, cfg, expectedEdge, expectedEdgeManifest, yieldAsync: false, $"Edge-{edge.Name}-{suite.Value}-{cfg.Label}");
                }

                // Cooperative cancellation from callback and mid-stream drain check
                VerifyCancellationAndDrain(data16, kernelProfile, suite, cfg);
            }

            // Exhausted GlobalWorkerBudget fallback check
            using (var ms = new MemoryStream(data16, writable: false))
            {
                var emptyBudget = new GlobalWorkerBudget(0);
                var chunks = new List<ChunkKernelChunk>();
                ScanPipelinedAsync(ms, kernelProfile, suite, (c, _, _) => { chunks.Add(c); return ValueTask.CompletedTask; }, 4, 2 * 1024 * 1024, 128, emptyBudget, perBatchBudget: false, new ScanTelemetry())
                    .AsTask().GetAwaiter().GetResult();
                AssertChunksEqual(ref16, [.. chunks], $"BudgetZeroFallback-{suite.Value}");
            }
        }

        Console.WriteLine("ALL exactness, ManifestId/FileDigest, non-seekable short-read, async yield lease/ordering, cancellation drain, and edge checks PASSED 100%.");
    }

    private static ManifestInfo CreateProductionManifest(ReadOnlySpan<byte> data, HashSuiteId suite)
    {
        using var src = new MemoryStream(data.ToArray(), writable: false);
        using var dst = new MemoryStream();
        return ChunkManifest.CreateAsync(src, dst, new ManifestCreationOptions { HashSuite = suite })
            .GetAwaiter().GetResult();
    }

    private static void VerifyOneScan(
        Stream source,
        ChunkingKernelProfile kernelProfile,
        FastCdcProfile fastCdcProfile,
        HashSuiteId suite,
        ScanConfig cfg,
        ChunkKernelChunk[] expectedChunks,
        ManifestInfo expectedManifest,
        bool yieldAsync,
        string label)
    {
        int idx = 0;
        long nextOffset = 0;
        int inCallback = 0;
        int activeWorkers = 0;
        var tel = new ScanTelemetry();

        using var csmOut = new MemoryStream();
        var registration = ChunkScanConfiguration.ResolveProfileRegistration(FastCdcProfile.Stable64KProfileId);
        using var encoder = CsmEncoderSession.CreateAsync(
            csmOut,
            suite,
            registration.Id,
            registration.Fingerprint,
            includeBlockIndex: false,
            CancellationToken.None).GetAwaiter().GetResult();

        async ValueTask SinkAsync(ChunkKernelChunk chunk, ReadOnlyMemory<byte> content, CancellationToken ct)
        {
            if (Interlocked.Increment(ref inCallback) != 1)
            {
                throw new InvalidOperationException($"CONCURRENT CALLBACK in {label}!");
            }

            try
            {
                if (idx >= expectedChunks.Length ||
                    chunk.Offset != nextOffset ||
                    chunk.Length != content.Length ||
                    chunk.Offset != expectedChunks[idx].Offset ||
                    chunk.Length != expectedChunks[idx].Length ||
                    chunk.Id != expectedChunks[idx].Id)
                {
                    throw new InvalidOperationException($"CHUNK MISMATCH in {label} at idx={idx}!");
                }

                byte[]? snapshot = null;
                if (yieldAsync)
                {
                    snapshot = content.ToArray();
                    await Task.Yield();
                    if (!content.Span.SequenceEqual(snapshot))
                    {
                        throw new InvalidOperationException($"BORROWED MEMORY MUTATED across Task.Yield in {label} at idx={idx}!");
                    }
                }

                Hash256 rehash = HashSuiteHasher.Hash(suite, content.Span);
                if (new ChunkId(rehash) != chunk.Id)
                {
                    throw new InvalidOperationException($"BORROWED MEMORY HASH MISMATCH in {label} at idx={idx}!");
                }

                await encoder.AppendAsync(chunk.Id, checked((uint)chunk.Length), ct).ConfigureAwait(false);
                nextOffset += chunk.Length;
                idx++;
            }
            finally
            {
                Interlocked.Decrement(ref inCallback);
            }
        }

        if (cfg.Pipelined)
        {
            ScanPipelinedAsync(source, kernelProfile, suite, SinkAsync, cfg.Workers, cfg.BatchBytes, cfg.MaxChunks, budget: null, perBatchBudget: false, tel, activeWorkerCounter: new StrongBoxInt(0, v => activeWorkers = v))
                .AsTask().GetAwaiter().GetResult();
        }
        else
        {
            ScanBatchAsync(source, kernelProfile, suite, SinkAsync, cfg.Workers, cfg.BatchBytes, cfg.MaxChunks, tel)
                .AsTask().GetAwaiter().GetResult();
        }

        if (activeWorkers != 0)
        {
            throw new InvalidOperationException($"LEAKED WORKER in {label}: activeWorkers={activeWorkers}");
        }

        CsmWriteResult writeResult = encoder.CompleteAsync(CancellationToken.None).GetAwaiter().GetResult();
        if (idx != expectedChunks.Length ||
            writeResult.ChunkCount != (ulong)expectedManifest.ChunkCount ||
            writeResult.ContentLength != (ulong)expectedManifest.ContentLength ||
            writeResult.ManifestId != expectedManifest.ManifestId ||
            writeResult.FileDigest != expectedManifest.FileDigest)
        {
            throw new InvalidOperationException($"MANIFEST MISMATCH in {label}: chunks={idx}/{expectedChunks.Length}, manifestId={writeResult.ManifestId}/{expectedManifest.ManifestId}");
        }
    }

    private static void AssertChunksEqual(ChunkKernelChunk[] expected, ChunkKernelChunk[] actual, string label)
    {
        if (expected.Length != actual.Length)
        {
            throw new InvalidOperationException($"Chunk count mismatch in {label}: {actual.Length} != {expected.Length}");
        }

        for (int i = 0; i < expected.Length; i++)
        {
            if (expected[i] != actual[i])
            {
                throw new InvalidOperationException($"Chunk mismatch in {label} at {i}");
            }
        }
    }

    private static void VerifyCancellationAndDrain(
        byte[] data,
        ChunkingKernelProfile kernelProfile,
        HashSuiteId suite,
        ScanConfig cfg)
    {
        using var ms = new MemoryStream(data, writable: false);
        using var cts = new CancellationTokenSource();
        int count = 0;
        var workerCounter = new StrongBoxInt(0);
        bool canceled = false;

        try
        {
            ValueTask SinkAsync(ChunkKernelChunk chunk, ReadOnlyMemory<byte> content, CancellationToken ct)
            {
                if (++count == 5)
                {
                    cts.Cancel();
                    ct.ThrowIfCancellationRequested();
                }

                return ValueTask.CompletedTask;
            }

            if (cfg.Pipelined)
            {
                ScanPipelinedAsync(ms, kernelProfile, suite, SinkAsync, cfg.Workers, cfg.BatchBytes, cfg.MaxChunks, budget: null, perBatchBudget: false, new ScanTelemetry(), workerCounter, cts.Token)
                    .AsTask().GetAwaiter().GetResult();
            }
            else
            {
                ScanBatchAsync(ms, kernelProfile, suite, SinkAsync, cfg.Workers, cfg.BatchBytes, cfg.MaxChunks, new ScanTelemetry(), cts.Token)
                    .AsTask().GetAwaiter().GetResult();
            }
        }
        catch (OperationCanceledException)
        {
            canceled = true;
        }

        if (!canceled || count != 5 || Volatile.Read(ref workerCounter.Value) != 0)
        {
            throw new InvalidOperationException($"CANCELLATION/DRAIN FAILED in {cfg.Label}: canceled={canceled}, count={count}, activeWorkers={workerCounter.Value}");
        }
    }

    internal sealed class StrongBoxInt
    {
        public int Value;
        private readonly Action<int>? _onFinal;

        public StrongBoxInt(int value, Action<int>? onFinal = null)
        {
            Value = value;
            _onFinal = onFinal;
        }

        public void ReportFinal() => _onFinal?.Invoke(Volatile.Read(ref Value));
    }

    private static void RunAmdahlAttribution(byte[] data, int sizeMiB, ChunkingKernelProfile profile, int rounds)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        var boundaries = new List<(int Start, int Length)>(data.Length / 65536 + 16);

        // Precompute boundaries once for pure hash-only micro-attribution.
        {
            var st = new ChunkBoundaryState(profile);
            int chunkStart = 0;
            int scanned = 0;
            while (scanned < data.Length)
            {
                ChunkBoundaryScanResult res = st.Scan(data.AsSpan(scanned));
                scanned += res.Consumed;
                if (res.HasBoundary)
                {
                    boundaries.Add((chunkStart, scanned - chunkStart));
                    chunkStart = scanned;
                }
            }

            int finalLen = st.Finish();
            if (finalLen > 0)
            {
                boundaries.Add((chunkStart, finalLen));
            }
        }

        Console.WriteLine($"Chunks={boundaries.Count}, MeanChunk={data.Length / (double)boundaries.Count / 1024.0:F2} KiB");
        Console.WriteLine($"{"Suite",-8} {"Stage",-18} {"p50 ms",8} {"IQR ms",7} {"min ms",8} {"max ms",8} {"GiB/s",7} {"Share/Ceiling",24}");
        Console.WriteLine(new string('-', 96));

        // Warmup CutOnly
        for (int w = 0; w < 3; w++)
        {
            _ = MeasureCutOnly(data, profile);
        }

        var cutTimes = new List<double>(rounds);
        for (int r = 0; r < rounds; r++)
        {
            cutTimes.Add(MeasureCutOnly(data, profile));
        }

        double cutP50 = Percentile(cutTimes, 0.50);
        double cutIqr = Percentile(cutTimes, 0.75) - Percentile(cutTimes, 0.25);
        Console.WriteLine(FormattableString.Invariant(
            $"{"-",-8} {"CutOnly(AVX2)",-18} {cutP50,8:F2} {cutIqr,7:F2} {cutTimes.Min(),8:F2} {cutTimes.Max(),8:F2} {(sizeMiB / 1024.0) / (cutP50 / 1000.0),7:F2} {"baseline",24}"));

        var parIds = new ChunkId[boundaries.Count];
        foreach (HashSuiteId suite in suites)
        {
            string s = suite == HashSuiteIds.Blake3256V1 ? "BLAKE3" : "SHA256";
            for (int wu = 0; wu < 3; wu++)
            {
                foreach (int w in AmdahlWorkers)
                {
                    _ = MeasureHashOnly(data, boundaries, parIds, suite, w);
                }

                using var ms = new MemoryStream(data, writable: false);
                ChunkingKernel.ScanAsync(ms, profile, suite, (_, _, _) => ValueTask.CompletedTask).AsTask().GetAwaiter().GetResult();
            }

            var hTimes = AmdahlWorkers.ToDictionary(w => w, _ => new List<double>(rounds));
            var prodTimes = new List<double>(rounds);

            for (int r = 0; r < rounds; r++)
            {
                IEnumerable<int> order = (r & 1) == 0 ? AmdahlWorkers : AmdahlWorkers.Reverse();
                foreach (int w in order)
                {
                    hTimes[w].Add(MeasureHashOnly(data, boundaries, parIds, suite, w));
                }

                using var ms = new MemoryStream(data, writable: false);
                long t0 = Stopwatch.GetTimestamp();
                ChunkingKernel.ScanAsync(ms, profile, suite, (_, _, _) => ValueTask.CompletedTask).AsTask().GetAwaiter().GetResult();
                prodTimes.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);
            }

            double h1 = Percentile(hTimes[1], 0.50);
            double hashFrac = h1 / (cutP50 + h1);
            double ceilInf = 1.0 / (1.0 - hashFrac);
            Console.WriteLine(FormattableString.Invariant(
                $"{s,-8} {"HashOnly(W=1)",-18} {h1,8:F2} {Percentile(hTimes[1], 0.75) - Percentile(hTimes[1], 0.25),7:F2} {hTimes[1].Min(),8:F2} {hTimes[1].Max(),8:F2} {(sizeMiB / 1024.0) / (h1 / 1000.0),7:F2} {$"h={hashFrac * 100:F1}%, inf={ceilInf:F2}x",24}"));

            foreach (int w in AmdahlParallelWorkers)
            {
                double hw = Percentile(hTimes[w], 0.50);
                double ceilW = 1.0 / ((1.0 - hashFrac) + hashFrac / w);
                double actualCeil = (cutP50 + h1) / (cutP50 + hw);
                Console.WriteLine(FormattableString.Invariant(
                    $"{s,-8} {$"HashOnly(W={w})",-18} {hw,8:F2} {Percentile(hTimes[w], 0.75) - Percentile(hTimes[w], 0.25),7:F2} {hTimes[w].Min(),8:F2} {hTimes[w].Max(),8:F2} {(sizeMiB / 1024.0) / (hw / 1000.0),7:F2} {$"ideal={ceilW:F2}x meas={actualCeil:F2}x",24}"));
            }

            double prodP50 = Percentile(prodTimes, 0.50);
            Console.WriteLine(FormattableString.Invariant(
                $"{s,-8} {"ProdScan(K=1)",-18} {prodP50,8:F2} {Percentile(prodTimes, 0.75) - Percentile(prodTimes, 0.25),7:F2} {prodTimes.Min(),8:F2} {prodTimes.Max(),8:F2} {(sizeMiB / 1024.0) / (prodP50 / 1000.0),7:F2} {$"cut+h1={cutP50 + h1:F2} ms",24}"));
        }
    }

    private static double MeasureCutOnly(byte[] data, ChunkingKernelProfile profile)
    {
        var st = new ChunkBoundaryState(profile);
        int chunkStart = 0;
        int scanned = 0;
        int count = 0;
        long t0 = Stopwatch.GetTimestamp();
        while (scanned < data.Length)
        {
            ChunkBoundaryScanResult res = st.Scan(data.AsSpan(scanned));
            scanned += res.Consumed;
            if (res.HasBoundary)
            {
                count++;
                chunkStart = scanned;
            }
        }

        if (st.Finish() > 0)
        {
            count++;
        }

        double ms = Stopwatch.GetElapsedTime(t0).TotalMilliseconds;
        if (count == 0 || chunkStart < 0)
        {
            throw new InvalidOperationException("Impossible cut-only result.");
        }

        return ms;
    }

    private static double MeasureHashOnly(
        byte[] data,
        List<(int Start, int Length)> boundaries,
        ChunkId[] output,
        HashSuiteId suite,
        int workers)
    {
        long t0 = Stopwatch.GetTimestamp();
        if (workers == 1)
        {
            for (int i = 0; i < boundaries.Count; i++)
            {
                var (s, l) = boundaries[i];
                output[i] = new ChunkId(HashSuiteHasher.Hash(suite, data.AsSpan(s, l)));
            }
        }
        else
        {
            Parallel.For(0, boundaries.Count, new ParallelOptions { MaxDegreeOfParallelism = workers }, i =>
            {
                var (s, l) = boundaries[i];
                output[i] = new ChunkId(HashSuiteHasher.Hash(suite, data.AsSpan(s, l)));
            });
        }

        return Stopwatch.GetElapsedTime(t0).TotalMilliseconds;
    }

    private static void RunSingleFileMatrix(
        string filePath,
        byte[] data,
        int sizeMiB,
        ChunkingKernelProfile profile,
        ScanConfig[] configs,
        int rounds)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        string[] modes = ["file", "memory", "nonseek-mem", "nonseek-64k", "nonseek-file"];

        Console.WriteLine($"{"Mode",-13} {"Suite",-7} {"Config",-15} {"p50 ms",8} {"IQR ms",7} {"min ms",8} {"max ms",8} {"GiB/s",6} {"PairX",7} {"CPU ms",7} {"Rent MiB",9} {"Alloc KiB",10} {"GC 0/1/2",9}");
        Console.WriteLine(new string('-', 128));

        foreach (string mode in modes)
        {
            foreach (HashSuiteId suite in suites)
            {
                string suiteShort = suite == HashSuiteIds.Blake3256V1 ? "BLAKE3" : "SHA256";
                foreach (ScanConfig cfg in configs)
                {
                    _ = MeasureSingle(mode, filePath, data, profile, suite, cfg);
                    _ = MeasureSingle(mode, filePath, data, profile, suite, cfg);
                }

                var wallMap = configs.ToDictionary(c => c.Label, _ => new List<double>(rounds));
                var cpuMap = configs.ToDictionary(c => c.Label, _ => new List<double>(rounds));
                var allocMap = configs.ToDictionary(c => c.Label, _ => new List<double>(rounds));
                var gcMap = configs.ToDictionary(c => c.Label, _ => (G0: 0, G1: 0, G2: 0));
                var lastTel = new Dictionary<string, ScanTelemetry>();

                for (int r = 0; r < rounds; r++)
                {
                    IEnumerable<ScanConfig> order = (r & 1) == 0 ? configs : configs.Reverse();
                    foreach (ScanConfig cfg in order)
                    {
                        var res = MeasureSingle(mode, filePath, data, profile, suite, cfg);
                        wallMap[cfg.Label].Add(res.WallMs);
                        cpuMap[cfg.Label].Add(res.CpuMs);
                        allocMap[cfg.Label].Add(res.Telemetry.AllocatedBytes / 1024.0);
                        var g = gcMap[cfg.Label];
                        gcMap[cfg.Label] = (g.G0 + res.Telemetry.Gen0, g.G1 + res.Telemetry.Gen1, g.G2 + res.Telemetry.Gen2);
                        lastTel[cfg.Label] = res.Telemetry;
                    }
                }

                List<double> baseWalls = wallMap["Prod-Seq(K=1)"];
                foreach (ScanConfig cfg in configs)
                {
                    List<double> walls = wallMap[cfg.Label];
                    double p50 = Percentile(walls, 0.50);
                    double iqr = Percentile(walls, 0.75) - Percentile(walls, 0.25);
                    double min = walls.Min();
                    double max = walls.Max();
                    double cpuP50 = Percentile(cpuMap[cfg.Label], 0.50);
                    double allocP50 = Percentile(allocMap[cfg.Label], 0.50);
                    double gibSec = (sizeMiB / 1024.0) / (p50 / 1000.0);
                    double pairX = MedianPairedRatio(baseWalls, walls);
                    var g = gcMap[cfg.Label];
                    ScanTelemetry tel = lastTel[cfg.Label];
                    string noiseFlag = cfg.Label == "Prod-Seq(K=1)" && max / min > 1.8 ? " [NOISE]" : "";
                    Console.WriteLine(FormattableString.Invariant(
                        $"{mode,-13} {suiteShort,-7} {cfg.Label,-15} {p50,8:F2} {iqr,7:F2} {min,8:F2} {max,8:F2} {gibSec,6:F2} {pairX,6:F2}x {cpuP50,7:F1} {tel.PeakPooledBytes / (1024.0 * 1024.0),9:F2} {allocP50,10:F1} {$"{g.G0}/{g.G1}/{g.G2}",9}{noiseFlag}"));
                }
            }
        }
    }

    private static void RunManifestCreateMatrix(
        string filePath,
        byte[] data,
        int sizeMiB,
        ChunkingKernelProfile profile,
        int rounds)
    {
        FastCdcProfile fastCdc = FastCdcProfile.CreateStable64K();
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        string[] modes = ["file", "nonseek-64k"];
        var configs = new ScanConfig[]
        {
            new("Prod-Create(K1)", false, 1, 768 * 1024, 64),
            new("Pipe-768K-W1", true, 1, 768 * 1024, 64),
            new("Batch-3840K-W4", false, 4, 3840 * 1024, 128),
            new("Pipe-1792K-W4", true, 4, 1792 * 1024, 128),
        };

        Console.WriteLine($"{"Mode",-13} {"Suite",-7} {"Config",-16} {"p50 ms",8} {"IQR ms",7} {"min ms",8} {"GiB/s",6} {"PairX",7} {"CPU ms",7} {"Rent MiB",9} {"Alloc KiB",10}");
        Console.WriteLine(new string('-', 112));

        foreach (string mode in modes)
        {
            foreach (HashSuiteId suite in suites)
            {
                string suiteShort = suite == HashSuiteIds.Blake3256V1 ? "BLAKE3" : "SHA256";
                foreach (ScanConfig cfg in configs)
                {
                    _ = MeasureManifestCreate(mode, filePath, data, fastCdc, profile, suite, cfg);
                }

                var wallMap = configs.ToDictionary(c => c.Label, _ => new List<double>(rounds));
                var cpuMap = configs.ToDictionary(c => c.Label, _ => new List<double>(rounds));
                var allocMap = configs.ToDictionary(c => c.Label, _ => new List<double>(rounds));
                var poolMap = new Dictionary<string, long>();
                ManifestId? expectedId = null;
                Hash256? expectedDigest = null;

                for (int r = 0; r < rounds; r++)
                {
                    IEnumerable<ScanConfig> order = (r & 1) == 0 ? configs : configs.Reverse();
                    foreach (ScanConfig cfg in order)
                    {
                        var res = MeasureManifestCreate(mode, filePath, data, fastCdc, profile, suite, cfg);
                        if (expectedId is null)
                        {
                            expectedId = res.ManifestId;
                            expectedDigest = res.FileDigest;
                        }
                        else if (res.ManifestId != expectedId || res.FileDigest != expectedDigest)
                        {
                            throw new InvalidOperationException($"ManifestCreate mismatch in {mode}/{suiteShort}/{cfg.Label}");
                        }

                        wallMap[cfg.Label].Add(res.WallMs);
                        cpuMap[cfg.Label].Add(res.CpuMs);
                        allocMap[cfg.Label].Add(res.AllocBytes / 1024.0);
                        poolMap[cfg.Label] = res.PeakPoolBytes;
                    }
                }

                List<double> baseWalls = wallMap["Prod-Create(K1)"];
                foreach (ScanConfig cfg in configs)
                {
                    List<double> walls = wallMap[cfg.Label];
                    double p50 = Percentile(walls, 0.50);
                    double iqr = Percentile(walls, 0.75) - Percentile(walls, 0.25);
                    Console.WriteLine(FormattableString.Invariant(
                        $"{mode,-13} {suiteShort,-7} {cfg.Label,-16} {p50,8:F2} {iqr,7:F2} {walls.Min(),8:F2} {(sizeMiB / 1024.0) / (p50 / 1000.0),6:F2} {MedianPairedRatio(baseWalls, walls),6:F2}x {Percentile(cpuMap[cfg.Label], 0.50),7:F1} {poolMap[cfg.Label] / (1024.0 * 1024.0),9:F2} {Percentile(allocMap[cfg.Label], 0.50),10:F1}"));
                }
            }
        }
    }

    private static void RunMultiFileFileLane(
        string laneName,
        string[] filePaths,
        int totalMiB,
        ChunkingKernelProfile profile,
        MultiFilePolicy[] policies,
        int rounds)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        Console.WriteLine($"--- Multi-file lane: {laneName} ({filePaths.Length} concurrent files, {totalMiB} MiB total/round) ---");
        Console.WriteLine($"{"Suite",-7} {"Policy",-20} {"p50 ms",8} {"IQR ms",7} {"min ms",8} {"max ms",8} {"Agg GiB/s",10} {"PairX",7} {"CPU ms",7} {"RentPool MiB",13} {"Alloc KiB",10} {"GC 0/1/2",9}");
        Console.WriteLine(new string('-', 128));

        foreach (HashSuiteId suite in suites)
        {
            string suiteShort = suite == HashSuiteIds.Blake3256V1 ? "BLAKE3" : "SHA256";
            foreach (MultiFilePolicy pol in policies)
            {
                _ = MeasureMultiFile(filePaths, memBuffers: null, profile, suite, pol);
            }

            var wallMap = policies.ToDictionary(p => p.Label, _ => new List<double>(rounds));
            var cpuMap = policies.ToDictionary(p => p.Label, _ => new List<double>(rounds));
            var allocMap = policies.ToDictionary(p => p.Label, _ => new List<double>(rounds));
            var gcMap = policies.ToDictionary(p => p.Label, _ => (G0: 0, G1: 0, G2: 0));
            var poolMap = new Dictionary<string, long>();

            for (int r = 0; r < rounds; r++)
            {
                IEnumerable<MultiFilePolicy> order = (r & 1) == 0 ? policies : policies.Reverse();
                foreach (MultiFilePolicy pol in order)
                {
                    var res = MeasureMultiFile(filePaths, memBuffers: null, profile, suite, pol);
                    wallMap[pol.Label].Add(res.WallMs);
                    cpuMap[pol.Label].Add(res.CpuMs);
                    allocMap[pol.Label].Add(res.AllocBytes / 1024.0);
                    var g = gcMap[pol.Label];
                    gcMap[pol.Label] = (g.G0 + res.G0, g.G1 + res.G1, g.G2 + res.G2);
                    poolMap[pol.Label] = res.TotalPeakPoolBytes;
                }
            }

            List<double> baseWalls = wallMap["SeqPerFile(K=1)"];
            foreach (MultiFilePolicy pol in policies)
            {
                List<double> walls = wallMap[pol.Label];
                double p50 = Percentile(walls, 0.50);
                double iqr = Percentile(walls, 0.75) - Percentile(walls, 0.25);
                double min = walls.Min();
                double max = walls.Max();
                double aggGib = (totalMiB / 1024.0) / (p50 / 1000.0);
                double pairX = MedianPairedRatio(baseWalls, walls);
                var g = gcMap[pol.Label];
                string noiseFlag = pol.Label == "SeqPerFile(K=1)" && max / min > 1.8 ? " [NOISE]" : "";
                Console.WriteLine(FormattableString.Invariant(
                    $"{suiteShort,-7} {pol.Label,-20} {p50,8:F2} {iqr,7:F2} {min,8:F2} {max,8:F2} {aggGib,10:F2} {pairX,6:F2}x {Percentile(cpuMap[pol.Label], 0.50),7:F1} {poolMap[pol.Label] / (1024.0 * 1024.0),13:F2} {Percentile(allocMap[pol.Label], 0.50),10:F1} {$"{g.G0}/{g.G1}/{g.G2}",9}{noiseFlag}"));
            }
        }
    }

    private static void RunMultiFileNonSeekMemLane(
        string laneName,
        byte[][] memBuffers,
        int totalMiB,
        ChunkingKernelProfile profile,
        MultiFilePolicy[] policies,
        int rounds)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        Console.WriteLine($"--- Multi-file lane: {laneName} ({memBuffers.Length} concurrent non-seekable MemoryStreams, {totalMiB} MiB total/round) ---");
        Console.WriteLine($"{"Suite",-7} {"Policy",-20} {"p50 ms",8} {"IQR ms",7} {"min ms",8} {"max ms",8} {"Agg GiB/s",10} {"PairX",7} {"CPU ms",7} {"RentPool MiB",13} {"Alloc KiB",10} {"GC 0/1/2",9}");
        Console.WriteLine(new string('-', 128));

        foreach (HashSuiteId suite in suites)
        {
            string suiteShort = suite == HashSuiteIds.Blake3256V1 ? "BLAKE3" : "SHA256";
            foreach (MultiFilePolicy pol in policies)
            {
                _ = MeasureMultiFile(filePaths: null, memBuffers, profile, suite, pol);
            }

            var wallMap = policies.ToDictionary(p => p.Label, _ => new List<double>(rounds));
            var cpuMap = policies.ToDictionary(p => p.Label, _ => new List<double>(rounds));
            var allocMap = policies.ToDictionary(p => p.Label, _ => new List<double>(rounds));
            var gcMap = policies.ToDictionary(p => p.Label, _ => (G0: 0, G1: 0, G2: 0));
            var poolMap = new Dictionary<string, long>();

            for (int r = 0; r < rounds; r++)
            {
                IEnumerable<MultiFilePolicy> order = (r & 1) == 0 ? policies : policies.Reverse();
                foreach (MultiFilePolicy pol in order)
                {
                    var res = MeasureMultiFile(filePaths: null, memBuffers, profile, suite, pol);
                    wallMap[pol.Label].Add(res.WallMs);
                    cpuMap[pol.Label].Add(res.CpuMs);
                    allocMap[pol.Label].Add(res.AllocBytes / 1024.0);
                    var g = gcMap[pol.Label];
                    gcMap[pol.Label] = (g.G0 + res.G0, g.G1 + res.G1, g.G2 + res.G2);
                    poolMap[pol.Label] = res.TotalPeakPoolBytes;
                }
            }

            List<double> baseWalls = wallMap["SeqPerFile(K=1)"];
            foreach (MultiFilePolicy pol in policies)
            {
                List<double> walls = wallMap[pol.Label];
                double p50 = Percentile(walls, 0.50);
                double iqr = Percentile(walls, 0.75) - Percentile(walls, 0.25);
                double min = walls.Min();
                double max = walls.Max();
                double aggGib = (totalMiB / 1024.0) / (p50 / 1000.0);
                double pairX = MedianPairedRatio(baseWalls, walls);
                var g = gcMap[pol.Label];
                string noiseFlag = pol.Label == "SeqPerFile(K=1)" && max / min > 1.8 ? " [NOISE]" : "";
                Console.WriteLine(FormattableString.Invariant(
                    $"{suiteShort,-7} {pol.Label,-20} {p50,8:F2} {iqr,7:F2} {min,8:F2} {max,8:F2} {aggGib,10:F2} {pairX,6:F2}x {Percentile(cpuMap[pol.Label], 0.50),7:F1} {poolMap[pol.Label] / (1024.0 * 1024.0),13:F2} {Percentile(allocMap[pol.Label], 0.50),10:F1} {$"{g.G0}/{g.G1}/{g.G2}",9}{noiseFlag}"));
            }
        }
    }

    private static Stream OpenSingleSource(string mode, string filePath, byte[] data) =>
        mode switch
        {
            "file" => new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan),
            "memory" => new MemoryStream(data, writable: false),
            "nonseek-mem" => new NonSeekableStream(new MemoryStream(data, writable: false)),
            "nonseek-64k" => new NonSeekableStream(new MemoryStream(data, writable: false), maxReadBytes: 64 * 1024),
            "nonseek-file" => new NonSeekableStream(new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan)),
            _ => throw new ArgumentOutOfRangeException(nameof(mode), mode, null),
        };

    private static (double WallMs, double CpuMs, ScanTelemetry Telemetry) MeasureSingle(
        string mode,
        string filePath,
        byte[] data,
        ChunkingKernelProfile profile,
        HashSuiteId suite,
        ScanConfig cfg)
    {
        using Stream source = OpenSingleSource(mode, filePath, data);
        var tel = new ScanTelemetry();
        using Process proc = Process.GetCurrentProcess();
        int g0 = GC.CollectionCount(0);
        int g1 = GC.CollectionCount(1);
        int g2 = GC.CollectionCount(2);
        long alloc0 = GC.GetTotalAllocatedBytes(precise: false);
        TimeSpan cpu0 = proc.TotalProcessorTime;
        long t0 = Stopwatch.GetTimestamp();

        if (cfg.Workers == 1 && !cfg.Pipelined)
        {
            tel.PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
            var counters = new ChunkingKernelCounters();
            ChunkingKernel.ScanAsync(source, profile, suite, (_, _, _) => ValueTask.CompletedTask, counters).AsTask().GetAwaiter().GetResult();
            tel.BytesCopied = counters.BytesCopied;
        }
        else if (cfg.Pipelined)
        {
            ScanPipelinedAsync(source, profile, suite, (_, _, _) => ValueTask.CompletedTask, cfg.Workers, cfg.BatchBytes, cfg.MaxChunks, budget: null, perBatchBudget: false, tel).AsTask().GetAwaiter().GetResult();
        }
        else
        {
            ScanBatchAsync(source, profile, suite, (_, _, _) => ValueTask.CompletedTask, cfg.Workers, cfg.BatchBytes, cfg.MaxChunks, tel).AsTask().GetAwaiter().GetResult();
        }

        double wallMs = Stopwatch.GetElapsedTime(t0).TotalMilliseconds;
        double cpuMs = (proc.TotalProcessorTime - cpu0).TotalMilliseconds;
        tel.AllocatedBytes = GC.GetTotalAllocatedBytes(precise: false) - alloc0;
        tel.Gen0 = GC.CollectionCount(0) - g0;
        tel.Gen1 = GC.CollectionCount(1) - g1;
        tel.Gen2 = GC.CollectionCount(2) - g2;
        return (wallMs, cpuMs, tel);
    }

    private static (double WallMs, double CpuMs, long AllocBytes, long PeakPoolBytes, ManifestId ManifestId, Hash256 FileDigest) MeasureManifestCreate(
        string mode,
        string filePath,
        byte[] data,
        FastCdcProfile fastCdc,
        ChunkingKernelProfile profile,
        HashSuiteId suite,
        ScanConfig cfg)
    {
        using Stream source = OpenSingleSource(mode, filePath, data);
        using var dst = new MemoryStream(capacity: 64 * 1024);
        var tel = new ScanTelemetry();
        using Process proc = Process.GetCurrentProcess();
        long alloc0 = GC.GetTotalAllocatedBytes(precise: false);
        TimeSpan cpu0 = proc.TotalProcessorTime;
        long t0 = Stopwatch.GetTimestamp();

        ManifestId manifestId;
        Hash256 fileDigest;
        if (cfg.Workers == 1 && !cfg.Pipelined)
        {
            tel.PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
            ManifestInfo info = ChunkManifest.CreateAsync(source, dst, new ManifestCreationOptions { HashSuite = suite }).GetAwaiter().GetResult();
            manifestId = info.ManifestId;
            fileDigest = info.FileDigest;
        }
        else
        {
            var registration = ChunkScanConfiguration.ResolveProfileRegistration(FastCdcProfile.Stable64KProfileId);
            using CsmEncoderSession encoder = CsmEncoderSession.CreateAsync(dst, suite, registration.Id, registration.Fingerprint, includeBlockIndex: false, CancellationToken.None).GetAwaiter().GetResult();
            ValueTask OnChunkAsync(ChunkKernelChunk chunk, ReadOnlyMemory<byte> _, CancellationToken ct) =>
                encoder.AppendAsync(chunk.Id, checked((uint)chunk.Length), ct);

            if (cfg.Pipelined)
            {
                ScanPipelinedAsync(source, profile, suite, OnChunkAsync, cfg.Workers, cfg.BatchBytes, cfg.MaxChunks, budget: null, perBatchBudget: false, tel).AsTask().GetAwaiter().GetResult();
            }
            else
            {
                ScanBatchAsync(source, profile, suite, OnChunkAsync, cfg.Workers, cfg.BatchBytes, cfg.MaxChunks, tel).AsTask().GetAwaiter().GetResult();
            }

            CsmWriteResult res = encoder.CompleteAsync(CancellationToken.None).GetAwaiter().GetResult();
            manifestId = res.ManifestId;
            fileDigest = res.FileDigest;
        }

        double wallMs = Stopwatch.GetElapsedTime(t0).TotalMilliseconds;
        double cpuMs = (proc.TotalProcessorTime - cpu0).TotalMilliseconds;
        long allocBytes = GC.GetTotalAllocatedBytes(precise: false) - alloc0;
        return (wallMs, cpuMs, allocBytes, tel.PeakPooledBytes, manifestId, fileDigest);
    }

    private static (double WallMs, double CpuMs, long TotalPeakPoolBytes, long AllocBytes, int G0, int G1, int G2) MeasureMultiFile(
        string[]? filePaths,
        byte[][]? memBuffers,
        ChunkingKernelProfile profile,
        HashSuiteId suite,
        MultiFilePolicy pol)
    {
        int count = filePaths?.Length ?? memBuffers!.Length;
        GlobalWorkerBudget? budget = pol.Mode is BudgetMode.PerScan or BudgetMode.PerBatch
            ? new GlobalWorkerBudget(Environment.ProcessorCount)
            : null;
        int activeScans = 0;
        var tels = new ScanTelemetry[count];
        for (int i = 0; i < count; i++)
        {
            tels[i] = new ScanTelemetry();
        }

        using Process proc = Process.GetCurrentProcess();
        int g0 = GC.CollectionCount(0);
        int g1 = GC.CollectionCount(1);
        int g2 = GC.CollectionCount(2);
        long alloc0 = GC.GetTotalAllocatedBytes(precise: false);
        TimeSpan cpu0 = proc.TotalProcessorTime;
        long t0 = Stopwatch.GetTimestamp();

        var tasks = new Task[count];
        for (int i = 0; i < count; i++)
        {
            int idx = i;
            tasks[idx] = Task.Run(async () =>
            {
                int active = Interlocked.Increment(ref activeScans);
                try
                {
                    using Stream src = filePaths is not null
                        ? new FileStream(filePaths[idx], FileMode.Open, FileAccess.Read, FileShare.Read, 256 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan)
                        : new NonSeekableStream(new MemoryStream(memBuffers![idx], writable: false));

                    int effectiveW = pol.Mode == BudgetMode.ActiveGate && active > 1 ? 1 : pol.Workers;
                    if (effectiveW == 1 && !pol.Pipelined)
                    {
                        tels[idx].PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
                        await ChunkingKernel.ScanAsync(src, profile, suite, (_, _, _) => ValueTask.CompletedTask).ConfigureAwait(false);
                    }
                    else if (pol.Pipelined)
                    {
                        await ScanPipelinedAsync(
                            src,
                            profile,
                            suite,
                            (_, _, _) => ValueTask.CompletedTask,
                            effectiveW,
                            pol.BatchBytes,
                            pol.MaxChunks,
                            budget,
                            perBatchBudget: pol.Mode == BudgetMode.PerBatch,
                            tels[idx]).ConfigureAwait(false);
                    }
                    else
                    {
                        await ScanBatchAsync(
                            src,
                            profile,
                            suite,
                            (_, _, _) => ValueTask.CompletedTask,
                            effectiveW,
                            pol.BatchBytes,
                            pol.MaxChunks,
                            tels[idx]).ConfigureAwait(false);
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
        long allocBytes = GC.GetTotalAllocatedBytes(precise: false) - alloc0;
        return (
            wallMs,
            cpuMs,
            tels.Sum(t => t.PeakPooledBytes),
            allocBytes,
            GC.CollectionCount(0) - g0,
            GC.CollectionCount(1) - g1,
            GC.CollectionCount(2) - g2);
    }

    // =========================================================================
    // Topology A: Bounded Batch Cut + Parallel.For Hash (Reusable Arrays, Explicit Byte & Chunk Caps)
    // =========================================================================

    internal static async ValueTask ScanBatchAsync(
        Stream source,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        ChunkKernelSink sink,
        int workers,
        int batchBytes,
        int maxPendingChunks,
        ScanTelemetry telemetry,
        CancellationToken cancellationToken = default)
    {
        int bufferCap = batchBytes + profile.Maximum;
        byte[] buffer = ArrayPool<byte>.Shared.Rent(bufferCap);
        telemetry.PeakPooledBytes = buffer.Length;

        var entries = new ChunkEntryList(maxPendingChunks);
        var parallelOptions = new ParallelOptions
        {
            MaxDegreeOfParallelism = workers,
            CancellationToken = cancellationToken,
        };

        try
        {
            var boundaryState = new ChunkBoundaryState(profile);
            int chunkStart = 0;
            int scanned = 0;
            int filled = 0;
            long chunkOffset = 0;
            bool eof = false;

            while (true)
            {
                cancellationToken.ThrowIfCancellationRequested();

                // Read up to bufferCap or until a read returns 0 (EOF), keeping compaction minimal.
                if (!eof && bufferCap - filled < ChunkingKernel.IoBufferSize && chunkStart > 0)
                {
                    int pending = filled - chunkStart;
                    buffer.AsSpan(chunkStart, pending).CopyTo(buffer);
                    telemetry.BytesCopied += pending;
                    chunkStart = 0;
                    scanned = pending;
                    filled = pending;
                }

                while (!eof && filled < bufferCap && entries.Count < maxPendingChunks)
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    int requested = Math.Min(ChunkingKernel.IoBufferSize, bufferCap - filled);
                    int read = await source.ReadAsync(buffer.AsMemory(filled, requested), cancellationToken).ConfigureAwait(false);
                    if ((uint)read > (uint)requested)
                    {
                        throw new InvalidOperationException($"Source stream returned {read} bytes for {requested}-byte read.");
                    }

                    if (read == 0)
                    {
                        eof = true;
                        break;
                    }

                    filled += read;

                    while (scanned < filled && entries.Count < maxPendingChunks)
                    {
                        ChunkBoundaryScanResult res = boundaryState.Scan(buffer.AsSpan(scanned, filled - scanned));
                        scanned += res.Consumed;
                        if (!res.HasBoundary)
                        {
                            continue;
                        }

                        int payloadLen = scanned - chunkStart;
                        entries.Add(chunkStart, payloadLen);
                        chunkStart = scanned;
                    }
                }

                // Finish cutting any buffered bytes if we hit maxPendingChunks or bufferCap?
                // Wait: if entries.Count == maxPendingChunks we flush first and continue scanning from `scanned` next iteration.
                if (eof && entries.Count < maxPendingChunks)
                {
                    while (scanned < filled && entries.Count < maxPendingChunks)
                    {
                        ChunkBoundaryScanResult res = boundaryState.Scan(buffer.AsSpan(scanned, filled - scanned));
                        scanned += res.Consumed;
                        if (!res.HasBoundary)
                        {
                            continue;
                        }

                        int payloadLen = scanned - chunkStart;
                        entries.Add(chunkStart, payloadLen);
                        chunkStart = scanned;
                    }

                    if (scanned == filled)
                    {
                        int finalLen = boundaryState.Finish();
                        if (finalLen > 0)
                        {
                            entries.Add(chunkStart, finalLen);
                            chunkStart = filled;
                        }
                    }
                }

                if (entries.Count == 0)
                {
                    if (eof && scanned == filled)
                    {
                        break;
                    }

                    continue;
                }

                telemetry.BatchesDispatched++;
                telemetry.ChunksHashed += entries.Count;

                if (workers <= 1 || entries.Count == 1)
                {
                    for (int i = 0; i < entries.Count; i++)
                    {
                        var (s, l) = entries.Ranges[i];
                        entries.Ids[i] = new ChunkId(HashSuiteHasher.Hash(hashSuite, buffer.AsSpan(s, l)));
                    }
                }
                else
                {
                    Parallel.For(0, entries.Count, parallelOptions, i =>
                    {
                        var (s, l) = entries.Ranges[i];
                        entries.Ids[i] = new ChunkId(HashSuiteHasher.Hash(hashSuite, buffer.AsSpan(s, l)));
                    });
                }

                for (int i = 0; i < entries.Count; i++)
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    var (s, l) = entries.Ranges[i];
                    await sink(new ChunkKernelChunk(chunkOffset, l, entries.Ids[i]), buffer.AsMemory(s, l), cancellationToken).ConfigureAwait(false);
                    chunkOffset = checked(chunkOffset + l);
                }

                entries.Clear();

                if (eof && scanned == filled && chunkStart == filled)
                {
                    break;
                }

                if (chunkStart > 0 && (eof || bufferCap - filled < ChunkingKernel.IoBufferSize))
                {
                    int pending = filled - chunkStart;
                    if (pending > 0)
                    {
                        buffer.AsSpan(chunkStart, pending).CopyTo(buffer);
                        telemetry.BytesCopied += pending;
                    }

                    scanned -= chunkStart;
                    filled = pending;
                    chunkStart = 0;
                }
            }
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
    }

    // =========================================================================
    // Topology B: Double-Buffered Sliding-Window Pipeline (Read+Cut N+1 Overlaps Parallel Hash N)
    // Strictly single-threaded source.ReadAsync, NO speculative cutting, ordered non-concurrent sink.
    // =========================================================================

    internal static async ValueTask ScanPipelinedAsync(
        Stream source,
        ChunkingKernelProfile profile,
        HashSuiteId hashSuite,
        ChunkKernelSink sink,
        int workers,
        int batchBytes,
        int maxPendingChunks,
        GlobalWorkerBudget? budget,
        bool perBatchBudget,
        ScanTelemetry telemetry,
        StrongBoxInt? activeWorkerCounter = null,
        CancellationToken cancellationToken = default)
    {
        int scanGranted = workers;
        if (budget is not null && !perBatchBudget)
        {
            scanGranted = budget.TryAcquire(workers);
            if (scanGranted <= 0)
            {
                telemetry.PeakPooledBytes = Math.Max(profile.Maximum, 4 * ChunkingKernel.IoBufferSize);
                await ChunkingKernel.ScanAsync(source, profile, hashSuite, sink, cancellationToken).ConfigureAwait(false);
                activeWorkerCounter?.ReportFinal();
                return;
            }
        }

        int bufferCap = batchBytes + profile.Maximum;
        byte[] buf0 = ArrayPool<byte>.Shared.Rent(bufferCap);
        byte[] buf1 = ArrayPool<byte>.Shared.Rent(bufferCap);
        telemetry.PeakPooledBytes = (long)buf0.Length + buf1.Length;

        var list0 = new ChunkEntryList(maxPendingChunks);
        var list1 = new ChunkEntryList(maxPendingChunks);

        using var pipeCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        CancellationToken pipeToken = pipeCts.Token;

        Task? inflightHash = null;

        try
        {
            var boundaryState = new ChunkBoundaryState(profile);
            byte[] curBuf = buf0;
            byte[] prevBuf = buf1;
            ChunkEntryList curList = list0;
            ChunkEntryList prevList = list1;

            int curFilled = 0;
            int curScanned = 0;
            int curChunkStart = 0;
            bool eof = false;
            long chunkOffset = 0;

            Task? StartHash(byte[] slab, ChunkEntryList entries)
            {
                int count = entries.Count;
                if (count == 0)
                {
                    return null;
                }

                telemetry.BatchesDispatched++;
                telemetry.ChunksHashed += count;

                int dop = perBatchBudget && budget is not null
                    ? budget.TryAcquire(workers)
                    : scanGranted;

                if (dop <= 0 || count == 1)
                {
                    // Inline sequential hash when budget is exhausted or only 1 chunk exists.
                    if (perBatchBudget && budget is not null && dop > 0)
                    {
                        budget.Release(dop);
                    }

                    for (int i = 0; i < count; i++)
                    {
                        pipeToken.ThrowIfCancellationRequested();
                        var (s, l) = entries.Ranges[i];
                        entries.Ids[i] = new ChunkId(HashSuiteHasher.Hash(hashSuite, slab.AsSpan(s, l)));
                    }

                    return Task.CompletedTask;
                }

                if (activeWorkerCounter is not null)
                {
                    Interlocked.Increment(ref activeWorkerCounter.Value);
                }

                var opts = new ParallelOptions
                {
                    MaxDegreeOfParallelism = dop,
                    CancellationToken = pipeToken,
                };

                return Task.Run(() =>
                {
                    try
                    {
                        if (dop == 1)
                        {
                            for (int i = 0; i < count; i++)
                            {
                                pipeToken.ThrowIfCancellationRequested();
                                var (s, l) = entries.Ranges[i];
                                entries.Ids[i] = new ChunkId(HashSuiteHasher.Hash(hashSuite, slab.AsSpan(s, l)));
                            }
                        }
                        else
                        {
                            Parallel.For(0, count, opts, i =>
                            {
                                var (s, l) = entries.Ranges[i];
                                entries.Ids[i] = new ChunkId(HashSuiteHasher.Hash(hashSuite, slab.AsSpan(s, l)));
                            });
                        }
                    }
                    finally
                    {
                        if (perBatchBudget && budget is not null)
                        {
                            budget.Release(dop);
                        }

                        if (activeWorkerCounter is not null)
                        {
                            Interlocked.Decrement(ref activeWorkerCounter.Value);
                        }
                    }
                }, CancellationToken.None);
            }

            async ValueTask FillAndCutAsync(byte[] buf, ChunkEntryList entries)
            {
                entries.Clear();
                // Drain any bytes carried over from the previous chunk-cap flush first.
                while (curScanned < curFilled && entries.Count < maxPendingChunks)
                {
                    ChunkBoundaryScanResult res = boundaryState.Scan(buf.AsSpan(curScanned, curFilled - curScanned));
                    curScanned += res.Consumed;
                    if (!res.HasBoundary)
                    {
                        continue;
                    }

                    entries.Add(curChunkStart, curScanned - curChunkStart);
                    curChunkStart = curScanned;
                }

                while (!eof && curFilled < bufferCap && entries.Count < maxPendingChunks)
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    int requested = Math.Min(ChunkingKernel.IoBufferSize, bufferCap - curFilled);
                    int read = await source.ReadAsync(buf.AsMemory(curFilled, requested), cancellationToken).ConfigureAwait(false);
                    if ((uint)read > (uint)requested)
                    {
                        throw new InvalidOperationException($"Source stream returned {read} bytes for {requested}-byte read.");
                    }

                    if (read == 0)
                    {
                        eof = true;
                        break;
                    }

                    curFilled += read;

                    while (curScanned < curFilled && entries.Count < maxPendingChunks)
                    {
                        ChunkBoundaryScanResult res = boundaryState.Scan(buf.AsSpan(curScanned, curFilled - curScanned));
                        curScanned += res.Consumed;
                        if (!res.HasBoundary)
                        {
                            continue;
                        }

                        entries.Add(curChunkStart, curScanned - curChunkStart);
                        curChunkStart = curScanned;
                    }
                }

                if (eof && curScanned == curFilled && entries.Count < maxPendingChunks)
                {
                    int finalLen = boundaryState.Finish();
                    if (finalLen > 0)
                    {
                        entries.Add(curChunkStart, finalLen);
                        curChunkStart = curFilled;
                    }
                }
            }

            async ValueTask DrainPrevAsync(byte[] buf, ChunkEntryList entries)
            {
                for (int i = 0; i < entries.Count; i++)
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    var (s, l) = entries.Ranges[i];
                    await sink(new ChunkKernelChunk(chunkOffset, l, entries.Ids[i]), buf.AsMemory(s, l), cancellationToken).ConfigureAwait(false);
                    chunkOffset = checked(chunkOffset + l);
                }

                entries.Clear();
            }

            // Prime batch 0.
            await FillAndCutAsync(curBuf, curList).ConfigureAwait(false);
            if (curList.Count == 0)
            {
                return;
            }

            while (true)
            {
                cancellationToken.ThrowIfCancellationRequested();

                // Move ONLY the un-emitted tail [curChunkStart, curFilled) into the alternate slab.
                // Regions in curList [0, curChunkStart) are strictly disjoint and become read-only for hash workers.
                int pending = curFilled - curChunkStart;
                if (pending > 0)
                {
                    curBuf.AsSpan(curChunkStart, pending).CopyTo(prevBuf);
                    telemetry.BytesCopied += pending;
                }

                int nextScanned = curScanned - curChunkStart;
                int nextFilled = pending;

                // Start hashing current batch in background while coordinator reads+cuts next batch into prevBuf.
                inflightHash = StartHash(curBuf, curList);

                byte[] hashBuf = curBuf;
                ChunkEntryList hashList = curList;

                // Swap slabs for next batch read+cut.
                curBuf = prevBuf;
                curList = prevList;
                prevBuf = hashBuf;
                prevList = hashList;
                curChunkStart = 0;
                curScanned = nextScanned;
                curFilled = nextFilled;

                bool hasNextSource = !eof || curScanned < curFilled || boundaryState.PendingChunkLength > 0;
                if (hasNextSource)
                {
                    await FillAndCutAsync(curBuf, curList).ConfigureAwait(false);
                }
                else
                {
                    curList.Clear();
                }

                // Wait for background hashing of hashBuf to finish, then deliver strictly in order.
                if (inflightHash is not null)
                {
                    await inflightHash.ConfigureAwait(false);
                    inflightHash = null;
                }

                await DrainPrevAsync(hashBuf, hashList).ConfigureAwait(false);

                if (curList.Count == 0)
                {
                    break;
                }
            }
        }
        catch
        {
            pipeCts.Cancel();
            if (inflightHash is not null)
            {
                try { await inflightHash.ConfigureAwait(false); } catch { }
                inflightHash = null;
            }

            throw;
        }
        finally
        {
            if (inflightHash is not null)
            {
                try { await inflightHash.ConfigureAwait(false); } catch { }
            }

            ArrayPool<byte>.Shared.Return(buf0);
            ArrayPool<byte>.Shared.Return(buf1);
            if (budget is not null && !perBatchBudget)
            {
                budget.Release(scanGranted);
            }

            activeWorkerCounter?.ReportFinal();
        }
    }

    private static double MedianPairedRatio(List<double> baseline, List<double> candidate)
    {
        var ratios = new List<double>(baseline.Count);
        for (int i = 0; i < baseline.Count; i++)
        {
            ratios.Add(baseline[i] / candidate[i]);
        }

        return Percentile(ratios, 0.50);
    }

    private static double Percentile(List<double> values, double p)
    {
        double[] sorted = [.. values];
        Array.Sort(sorted);
        if (sorted.Length == 1)
        {
            return sorted[0];
        }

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
