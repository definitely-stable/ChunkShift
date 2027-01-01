using System.Diagnostics;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text.Json;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

internal static partial class Program
{
    private static async Task MeasureAsync(
        int count, HashSuiteId suite, bool bidx, int sessions, string runId)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(count);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(count, 100_000_000);
        ArgumentOutOfRangeException.ThrowIfLessThan(sessions, 1);

        // Allocate the input ring and a fixed output window before timing.
        _ = Pairs.Length;
        using var output = new WindowStream(count);
        int warmup = Math.Min(8, sessions);
        CsmWriteResult expected = default;
        for (int i = 0; i < warmup; i++)
        {
            output.ResetCounters();
            expected = await WriteAsync(output, count, suite, bidx);
        }

        long calls = output.Calls;
        Require((ulong)output.Bytes == expected.PhysicalLength, "Warmup byte count");
        using var process = Process.GetCurrentProcess();
        GC.Collect();
        GC.WaitForPendingFinalizers();
        GC.Collect();
        var before = Snapshot.Take(process);
        long cpuBefore = process.TotalProcessorTime.Ticks;
        long allocatedBefore = GC.GetTotalAllocatedBytes(precise: true);
        long start = Stopwatch.GetTimestamp();
        for (int i = 0; i < sessions; i++)
        {
            output.ResetCounters();
            var observed = await WriteAsync(output, count, suite, bidx);
            Require(observed == expected && calls == output.Calls &&
                (ulong)output.Bytes == expected.PhysicalLength, "Timed writer output changed");
        }
        long finish = Stopwatch.GetTimestamp();
        long allocatedAfter = GC.GetTotalAllocatedBytes(precise: true);
        long cpuAfter = process.TotalProcessorTime.Ticks;
        var after = Snapshot.Take(process);
        await Task.Delay(1000);
        var idle = Snapshot.Take(process);

        Console.WriteLine(JsonSerializer.Serialize(new
        {
            RunId = runId, Runtime = RuntimeInformation.FrameworkDescription,
            Architecture = RuntimeInformation.ProcessArchitecture.ToString(),
            Environment.ProcessorCount, Suite = suite.Value, Bidx = bidx,
            Count = count, Sessions = sessions, Warmup = warmup, PairPeriod = Period,
            CallsPerSession = calls, BytesPerSession = output.Bytes,
            expected.ContentLength, expected.ChunkBlockCount,
            ManifestId = expected.ManifestId.ToString(), FileDigest = expected.FileDigest.ToHexLower(),
            WallSeconds = Stopwatch.GetElapsedTime(start, finish).TotalSeconds,
            CpuSeconds = (cpuAfter - cpuBefore) / (double)TimeSpan.TicksPerSecond,
            AllocatedBytes = allocatedAfter - allocatedBefore,
            Before = before, After = after, IdleMs = 1000, Idle = idle,
        }));
    }

    private static async Task InspectArraysAsync(string runId)
    {
        FieldInfo[] fields = typeof(CsmEncoderSession)
            .GetFields(BindingFlags.Instance | BindingFlags.NonPublic)
            .Where(static field => field.FieldType.IsArray)
            .ToArray();

        using var output = new WindowStream(Period);
        using var session = await OpenAsync(output, HashSuiteIds.Default, bidx: true);
        var seen = new HashSet<Array>();
        long total = 0;
        for (int i = 0; i <= Period; i++)
        {
            if (i > 0)
            {
                Pair pair = Pairs[i - 1];
                await session.AppendAsync(pair.Id, pair.Length, CancellationToken.None);
            }
            if (i is not (0 or 1 or 64 or 65 or 4096 or 4097 or 8192 or 8193))
            {
                continue;
            }

            long live = 0;
            int arrays = 0;
            int large = 0;
            foreach (var values in fields.Select(field => field.GetValue(session)).OfType<Array>())
            {
                int bytes = values switch
                {
                    ChunkId[] ids => checked(ids.Length * Unsafe.SizeOf<ChunkId>()),
                    uint[] lengths => checked(lengths.Length * sizeof(uint)),
                    byte[] data => data.Length,
                    _ => throw new InvalidDataException("Unexpected encoder array"),
                };
                if (bytes == 0)
                {
                    continue;
                }

                arrays++;
                live += bytes;
                if (bytes >= 85000)
                {
                    large++;
                }
                if (seen.Add(values))
                {
                    total += bytes;
                }
            }

            Console.WriteLine(JsonSerializer.Serialize(new
            {
                RunId = runId, Runtime = RuntimeInformation.FrameworkDescription, Records = i,
                ActiveArrays = arrays, ActivePayloadBytes = live, CumulativePayloadBytes = total,
                ArraysAtLeast85000Bytes = large,
            }));
        }
        _ = await session.CompleteAsync(CancellationToken.None);
    }

    private sealed record Snapshot(
        long CpuTicks, long AllocatedBytes, long Rss, long PeakRss, long ManagedBytes,
        long LastGcLohBytes, int Gen0, int Gen1, int Gen2)
    {
        internal static Snapshot Take(Process process)
        {
            process.Refresh();
            return new Snapshot(
                process.TotalProcessorTime.Ticks, GC.GetTotalAllocatedBytes(precise: true),
                process.WorkingSet64, process.PeakWorkingSet64, GC.GetTotalMemory(false),
                GC.GetGCMemoryInfo().GenerationInfo[3].SizeAfterBytes,
                GC.CollectionCount(0), GC.CollectionCount(1), GC.CollectionCount(2));
        }
    }

    // Consume every byte at the same cost for all lanes without growing
    // a MemoryStream or retaining the whole encoded output.
    private sealed class WindowStream(int count) : Stream
    {
        private readonly byte[] _window = new byte[
            Math.Max(44 + 36 * Capacity, 24 + 16 * ((count + Capacity - 1) / Capacity))];

        internal long Calls { get; private set; }
        internal long Bytes { get; private set; }
        internal void ResetCounters() => Calls = Bytes = 0;

        public override ValueTask WriteAsync(
            ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            cancellationToken.ThrowIfCancellationRequested();
            buffer.Span.CopyTo(_window);
            Calls++;
            Bytes += buffer.Length;
            return ValueTask.CompletedTask;
        }

        public override bool CanRead => false;
        public override bool CanWrite => true;
        public override bool CanSeek => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override void SetLength(long value) => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
