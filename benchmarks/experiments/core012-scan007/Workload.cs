using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.X86;
using ChunkShift.Chunking;
using ChunkShift.Primitives;
using static ChunkShift.Benchmarks.Scan007BenchmarkHarness;

namespace ChunkShift.Benchmarks;

internal static partial class Scan007Lab
{
    private sealed record Result(string File, long Bytes, int Chunks, string Ordered);

    private sealed class Delivery(string path, long length)
    {
        private readonly ChunkKernelChunk[] _chunks = new ChunkKernelChunk[checked((int)(length / Stable.Minimum + 1))];
        private int _count;
        internal long First { get; private set; }

        internal ValueTask Record(ChunkKernelChunk chunk, ReadOnlyMemory<byte> content, CancellationToken token)
        {
            if (_count == 0) First = Stopwatch.GetTimestamp();
            _chunks[_count++] = chunk;
            return ValueTask.CompletedTask;
        }

        internal Result Finish(FileStream stream)
        {
            Require(_count > 0 && stream.Position == length && stream.Length == length, "incomplete input");
            var rows = _chunks.AsSpan(0, _count);
            long cursor = 0;
            foreach (var chunk in rows)
            {
                Require(chunk.Offset == cursor && chunk.Length > 0 && chunk.Length <= Stable.Maximum, "invalid chunk range");
                cursor += chunk.Length;
            }
            Require(cursor == length, "gap in delivered output");
            return new Result(Path.GetFileName(path), length, _count, Digest(rows));
        }

#if SCAN007_DIAGNOSTICS
        internal void Check(Scan007Probe probe, int workers, long size) =>
            probe.VerifySuccess(workers, size, new ArraySegment<ChunkKernelChunk>(_chunks, 0, _count));
#endif
    }

    private static FileStream Open(string path) => new(path, FileMode.Open, FileAccess.Read, FileShare.Read,
        ChunkingKernel.IoBufferSize, FileOptions.Asynchronous | FileOptions.SequentialScan);

    private static async Task WorkloadAsync(string root, string topology, string suite, int k)
    {
        string[] paths = topology switch
        {
            "one" => [Path.Combine(root, "seq-256.bin")],
            "eight" => [.. Enumerable.Range(0, 8).Select(i => Path.Combine(root, $"part-{i}.bin"))],
            _ => throw new ArgumentOutOfRangeException(nameof(topology)),
        };
        HashSuiteId hash = suite switch
        {
            "blake" => HashSuiteIds.Blake3256V1,
            "sha" => HashSuiteIds.Sha256V1,
            _ => throw new ArgumentOutOfRangeException(nameof(suite)),
        };
        Require(k is 1 or 2 or 4 or 8, "unknown K");
        var environment = new
        {
            runtime = RuntimeInformation.FrameworkDescription,
            os = RuntimeInformation.OSDescription,
            arch = RuntimeInformation.ProcessArchitecture.ToString(),
            cpus = Environment.ProcessorCount,
            avx2 = Avx2.IsSupported,
            blake3 = typeof(Blake3.Hasher).Assembly.GetName().Version?.ToString(),
            serverGc = System.Runtime.GCSettings.IsServerGC,
            frequency = Stopwatch.Frequency,
            segment = Segment,
            profile = new { Stable.Minimum, Stable.Target, Stable.Maximum },
        };
        Emit(new { kind = "configuration", environment, topology, suite, k });
#if SCAN007_DIAGNOSTICS
        var diagnostics = new Diagnostics(paths.Length, k);
        using var events = k == 1 ? new KernelPoolEvents() : null;
        var results = await BatchAsync(paths, hash, k, diagnostics, events).ConfigureAwait(false);
#else
        var warm = await BatchAsync(paths, hash, k, measured: false).ConfigureAwait(false);
        foreach (string path in paths)
        {
            using var file = Open(path);
            await file.CopyToAsync(Stream.Null, ChunkingKernel.IoBufferSize).ConfigureAwait(false);
        }
        var results = await BatchAsync(paths, hash, k, measured: true).ConfigureAwait(false);
        Require(warm.SequenceEqual(results), "warm output disagreed with measured output");
#endif
        Emit(new { kind = "results", files = results });
    }

    private static async Task<Result[]> BatchAsync(string[] paths, HashSuiteId hash, int k,
#if SCAN007_DIAGNOSTICS
        Diagnostics diagnostics, KernelPoolEvents? events)
#else
        bool measured)
#endif
    {
        var streams = new FileStream[paths.Length];
        var output = new Delivery[paths.Length];
        var start = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
#if !SCAN007_DIAGNOSTICS
        var profile = ChunkingKernelProfile.FastCdcGear(Stable);
#endif
        async Task RunOneAsync(int i)
        {
            await start.Task.ConfigureAwait(false);
#if SCAN007_DIAGNOSTICS
            await diagnostics.RunAsync(i, streams[i], hash, output[i], events).ConfigureAwait(false);
#else
            await ScanSpeculativeParallelAsync(streams[i], profile, hash, output[i].Record,
                k, Segment, adaptiveGuard: true, budget: null, telemetry: null).ConfigureAwait(false);
#endif
        }
        try
        {
            long length = (256L << 20) / paths.Length;
            for (int i = 0; i < paths.Length; i++)
            {
                streams[i] = Open(paths[i]);
                Require(streams[i].Length == length && streams[i].IsAsync, "wrong file size or handle mode");
                output[i] = new Delivery(paths[i], length);
            }
            Task all = Task.WhenAll(Enumerable.Range(0, streams.Length).Select(RunOneAsync));
#if SCAN007_DIAGNOSTICS
            start.SetResult();
            await all.ConfigureAwait(false);
            diagnostics.Complete(output, events, length);
#else
            using var process = Process.GetCurrentProcess();
            int gen0 = GC.CollectionCount(0), gen1 = GC.CollectionCount(1), gen2 = GC.CollectionCount(2);
            TimeSpan cpu = process.TotalProcessorTime;
            long allocated = GC.GetTotalAllocatedBytes(precise: true);
            long begin = Stopwatch.GetTimestamp();
            start.SetResult();
            await all.ConfigureAwait(false);
            long end = Stopwatch.GetTimestamp();
            long allocationDelta = GC.GetTotalAllocatedBytes(precise: true) - allocated;
            process.Refresh();
            double cpuSeconds = (process.TotalProcessorTime - cpu).TotalSeconds;
            if (measured)
            {
                int[] collections = [GC.CollectionCount(0) - gen0, GC.CollectionCount(1) - gen1, GC.CollectionCount(2) - gen2];
                var info = GC.GetGCMemoryInfo();
                long? lohLastGc = info.Index == 0 ? null : info.GenerationInfo[3].SizeAfterBytes;
                long peak = process.PeakWorkingSet64;
                long rss = process.WorkingSet64;
                await Task.Delay(TimeSpan.FromSeconds(1)).ConfigureAwait(false);
                process.Refresh();
                long idle = process.WorkingSet64;
                double seconds = (end - begin) / (double)Stopwatch.Frequency;
                double[] firstUs = [.. output.Select(item => 1e6 * (item.First - begin) / Stopwatch.Frequency)];
                Require(seconds > 0 && cpuSeconds > 0 && allocationDelta > 0 && firstUs.All(us => us > 0 && us <= seconds * 1e6),
                    "invalid timing or allocation observation");
                Emit(new
                {
                    kind = "timing", seconds, cpuSeconds, firstUs, allocationDelta,
                    collections, lohLastGc, lastGcIndex = info.Index, peak, rss, idle,
                });
            }
#endif
            return [.. output.Select((item, i) => item.Finish(streams[i]))];
        }
        finally
        {
            foreach (var stream in streams) stream?.Dispose();
        }
    }
}
