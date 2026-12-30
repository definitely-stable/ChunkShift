#if SCAN007_DIAGNOSTICS
using System.Buffers;
using ChunkShift.Chunking;
using ChunkShift.Primitives;
using static ChunkShift.Benchmarks.Scan007BenchmarkHarness;
using static ChunkShift.Benchmarks.Scan007Lab;

namespace ChunkShift.Benchmarks;

// One shared meter for all files in the same diagnostic batch. Sum of per-file
// peaks is a different statistic, even on runs where the two happen to match.
internal sealed class BatchMeter
{
    private readonly object _sync = new();
    private long _active;
    private int _queued;
    private int _leases;
    internal int PeakLeases { get; private set; }
    internal long PeakBytes { get; private set; }
    internal int PeakQueued { get; private set; }

    internal void Update(long bytes, int queued)
    {
        lock (_sync)
        {
            _active += bytes;
            _queued += queued;
            _leases += Math.Sign(bytes);
            Require(_active >= 0 && _queued >= 0 && _leases >= 0, "negative active resources");
            PeakLeases = Math.Max(PeakLeases, _leases);
            PeakBytes = Math.Max(PeakBytes, _active);
            PeakQueued = Math.Max(PeakQueued, _queued);
        }
    }

    internal byte[] Rent(int minimumLength)
    {
        lock (_sync)
        {
            byte[] rented = ArrayPool<byte>.Shared.Rent(minimumLength);
            Update(rented.Length, 0);
            return rented;
        }
    }

    internal void Return(byte[] array, bool clearArray)
    {
        lock (_sync)
        {
            ArrayPool<byte>.Shared.Return(array, clearArray);
            Update(-array.Length, 0);
        }
    }

    internal void CheckReleased() => Require(_active == 0 && _queued == 0 && _leases == 0, "live resources after batch");
}

internal readonly record struct Interval(long Start, int Length);

internal sealed class Scan007Probe(BatchMeter meter, int[]? splits = null) : ArrayPool<byte>
{
    private static readonly AsyncLocal<Scan007Probe?> Scope = new();
    private readonly List<Task> _tasks = [];
    private readonly HashSet<byte[]> _active = [];
    private int _dequeued;
    private long _live;
    private long _reads;
    private long _received;
    private long _offered;
    private int _attempts;

    internal static Scan007Probe? Current => Scope.Value;
    internal ArrayPool<byte> Pool => this;
    internal bool HasPlan => splits is { Length: > 0 };
    internal int FailRent { get; init; }
    internal IOException Failure { get; } = new("Injected SCAN-007 rent failure");
    internal Action<int>? BeforeWorker { get; init; }
    internal bool InCallback { get; set; }
    internal SpeculativeTelemetry Telemetry { get; } = new() { SpeculativeHashSkippedBytes = 0 };
    internal List<Interval> PositionalReads { get; } = [];
    internal List<Interval> ScheduledReads { get; } = [];
    internal List<long> AbsoluteConvergences { get; } = [];
    internal long? DrainOffset { get; private set; }
    internal int DrainCarry { get; private set; }
    internal long ReadCalls => _reads;
    internal long BytesRead => _received;
    internal long BytesOffered => _offered;
    internal int PeakQueue { get; private set; }
    internal int Returns { get; private set; }
    internal int Rentals { get; private set; }
    internal long RequestedBytes { get; private set; }
    internal List<int> LeasedLengths { get; } = [];
    internal long PeakBytes { get; private set; }
    internal long Skipped { get; private set; }

    internal async Task RunAsync(Stream source, FastCdcProfile profile, HashSuiteId suite, ChunkKernelSink sink,
        int workers, int size, bool adaptive, GlobalWorkerBudget? budget, CancellationToken token)
    {
        Require(Current == null, "overlapping probe scope");
        Scope.Value = this;
        try
        {
            await ScanSpeculativeParallelAsync(source, ChunkingKernelProfile.FastCdcGear(profile), suite,
                sink, workers, size, adaptive, budget, Telemetry, token).ConfigureAwait(false);
        }
        finally
        {
            Scope.Value = null;
            // A fault can leave queued slots unconsumed but all workers must be joined.
            meter.Update(0, _dequeued - _tasks.Count);
        }
    }

    internal void ValidatePlan(long length, int capacity)
    {
        long previous = 0;
        foreach (int split in splits!)
        {
            Require(split > previous && split < length && split - previous <= capacity, "invalid split plan");
            previous = split;
        }
        Require(length - previous <= capacity, "last segment exceeds capacity");
    }

    internal int NextLength(int index, long start, long length) =>
        checked((int)((index == splits!.Length ? length : splits[index]) - start));

    public override byte[] Rent(int minimumLength)
    {
        if (++_attempts == FailRent)
        {
            throw Failure;
        }
        byte[] array = meter.Rent(minimumLength);
        Require(array.Length >= minimumLength && _active.Add(array), "invalid or overlapping lease");
        Rentals++;
        RequestedBytes += minimumLength;
        LeasedLengths.Add(array.Length);
        _live += array.Length;
        PeakBytes = Math.Max(PeakBytes, _live);
        return array;
    }

    public override void Return(byte[] array, bool clearArray = false)
    {
        Require(!InCallback && _tasks.All(task => task.IsCompleted), "lease returned before callback or worker join");
        Require(_active.Remove(array), "unknown or duplicate return");
        Returns++;
        _live -= array.Length;
        meter.Return(array, clearArray);
    }

    internal void CheckReleased()
    {
        Require(_tasks.All(task => task.IsCompleted), "worker still active");
        Require(_live == 0 && _active.Count == 0 && Rentals == Returns,
            $"unbalanced leases, rented {Rentals}, returned {Returns}, active {_live}");
    }

    internal void Read(int want, int got, long? offset = null)
    {
        if (offset.HasValue)
        {
            lock (PositionalReads)
            {
                PositionalReads.Add(new Interval(offset.Value, got));
            }
        }
        Interlocked.Increment(ref _reads);
        Interlocked.Add(ref _received, got);
        Interlocked.Add(ref _offered, want);
    }

    internal void Scheduled(Task worker, long relative, int size, int inFlight)
    {
        _tasks.Add(worker);
        ScheduledReads.Add(new Interval(relative, size));
        Require(_tasks.Count - _dequeued == inFlight, "queue accounting mismatch");
        PeakQueue = Math.Max(PeakQueue, inFlight);
        meter.Update(0, 1);
    }

    internal void Dequeued()
    {
        _dequeued++;
        meter.Update(0, -1);
    }

    internal void Converged(long logicalCut, int distance)
    {
        Require(ScheduledReads[_dequeued - 1].Start + distance == logicalCut,
            "reused a speculative suffix at another absolute offset");
        AbsoluteConvergences.Add(logicalCut);
    }

    internal void Completed(List<SpeculativeChunk> chunks)
    {
        foreach (var chunk in chunks)
        {
            if (!chunk.HasHash)
            {
                Skipped += chunk.Length;
            }
        }
    }

    internal void Draining(long offset, int carried)
    {
        Require(DrainOffset is null && _dequeued == _tasks.Count, "drain began with queued work");
        DrainOffset = offset;
        DrainCarry = carried;
    }

    internal void VerifySuccess(int workers, long length, IReadOnlyList<ChunkKernelChunk> result)
    {
        CheckReleased();
        Require(_received == length && _offered >= length && _dequeued == _tasks.Count, "incorrect input coverage");
        Require(PeakQueue <= workers && Rentals == workers + 2, "wrong worker or buffer count");
        Require(Telemetry.SegmentsTotal == ScheduledReads.Count, "wrong segment count");
        Require(Telemetry.PeakPooledBytes == PeakBytes && Telemetry.SpeculativeHashSkippedBytes == Skipped,
            "reported pool peak or skipped hash bytes disagrees with observation");
        Require(Telemetry.SegmentsConverged == AbsoluteConvergences.Count, "missing convergence witness");
        var canonical = result.Select(record => record.Offset).ToHashSet();
        Require(AbsoluteConvergences.All(canonical.Contains), "convergence did not reuse an absolute cut");
        long submitted = 0;
        foreach (Interval interval in ScheduledReads)
        {
            Require(interval.Start == submitted && interval.Length > 0, "gapped segment launch");
            submitted += interval.Length;
        }
        Require(submitted == (DrainOffset ?? length), "wrong transition offset");
        Require(Telemetry.WastedSpeculativeBytes >= 0 &&
            Telemetry.WastedSpeculativeBytes <= submitted - ScheduledReads[0].Length,
            "speculative waste exceeds actual speculative input");
    }
}
#endif
