#if SCAN007_DIAGNOSTICS
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using ChunkShift.Chunking;
using ChunkShift.Primitives;
using ChunkShift.Tests.Fuzzing;
using static ChunkShift.Benchmarks.Scan007BenchmarkHarness;

namespace ChunkShift.Benchmarks;

internal static partial class Scan007Lab
{
    private const int Prefix = 137;
    private const int Seed = 20261227;
    private const int Maximum = 256 << 10;
    private const int Misaligned = 2 * Maximum + 17;
    private static readonly TimeSpan Timeout = TimeSpan.FromSeconds(30);
    private static readonly HashSuiteId Blake = HashSuiteIds.Blake3256V1;

    private sealed class ReadWitness(byte[] bytes, int origin, int advertisedExtra = 0, int limit = int.MaxValue)
        : MemoryStream(bytes, writable: false)
    {
        internal List<Interval> Calls { get; } = [];
        public override long Length => base.Length + advertisedExtra;

        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            cancellationToken.ThrowIfCancellationRequested();
            Calls.Add(new Interval(Position - origin, buffer.Length));
            return ValueTask.FromResult(base.Read(buffer.Span[..Math.Min(limit, buffer.Length)]));
        }
    }

    private static async Task<int> VerifyAsync()
    {
        int failures = 0;
        int cases = 0;
        async Task Case(string name, Func<Task> exercise)
        {
            cases++;
            try
            {
                await exercise().WaitAsync(TimeSpan.FromMinutes(3)).ConfigureAwait(false);
                Emit(new { kind = "case", name, passed = true });
            }
            catch (Exception ex)
            {
                failures++;
                Emit(new { kind = "case", name, passed = false, error = ex.ToString() });
            }
        }

        foreach (var profile in new[] { Stable, new FastCdcProfile(256, 1024, 4096) })
        {
            await Case($"oracle-{profile.Maximum}", () => OracleAsync(profile, mutate: false)).ConfigureAwait(false);
        }
        await Case("mutated-delivery", () => OracleAsync(Stable, mutate: true)).ConfigureAwait(false);
        foreach (var suite in new[] { Blake, HashSuiteIds.Sha256V1 })
        {
            foreach (string mode in new[] { "gated-tail", "no-convergence", "tiny-reads", "file-sync", "file-async", "file-irregular" })
            {
                await Case(mode + "-" + suite.Value, () => ExactAsync(mode, suite)).ConfigureAwait(false);
            }
        }
        foreach (string mode in new[] { "early-eof", "drain-eof", "cancel-stitch", "cancel-pending", "handler-fault" })
        {
            await Case(mode, () => TerminalAsync(mode)).ConfigureAwait(false);
        }
        await Case("file-eof", FileEofAsync).ConfigureAwait(false);
        foreach (int attempt in new[] { 1, 2, 4, 6 })
        {
            await Case($"failed-rent-{attempt}", () => RentFaultAsync(attempt)).ConfigureAwait(false);
        }
        await Case("actual-bucket-peak", CheckPeakAsync).ConfigureAwait(false);
        await Case("skipped-hash-accounting", CheckSkippedAsync).ConfigureAwait(false);
        Emit(new { kind = "verification", runtime = RuntimeInformation.FrameworkDescription, cases, failures });
        return failures == 0 ? 0 : 1;
    }

    private static async Task OracleAsync(FastCdcProfile profile, bool mutate)
    {
        int calls = 0;
        int boundaries = 0;
        bool injected = false;
        async ValueTask<ParallelScanOutput> Candidate(ReadOnlyMemory<byte> data, FastCdcProfile actualProfile,
            HashSuiteId suite, int[] splits, CancellationToken token)
        {
            int k = splits.Length + 1;
            var meter = new BatchMeter();
            var probe = new Scan007Probe(meter, splits);
            var expectedReads = new List<Interval>();
            int previous = 0;
            foreach (int end in splits.Append(data.Length))
            {
                expectedReads.Add(new Interval(previous, end - previous));
                previous = end;
            }
            int cap = Math.Max(profile.Maximum, expectedReads.Max(x => x.Length));
            var output = new List<ChunkKernelChunk>();
            using var source = new ReadWitness(data.ToArray(), 0);
            await probe.RunAsync(source, actualProfile, suite, (chunk, content, _) =>
            {
                Require(content.Span.SequenceEqual(data.Span.Slice(checked((int)chunk.Offset), chunk.Length)),
                    "wrong borrowed bytes");
                output.Add(chunk);
                return ValueTask.CompletedTask;
            }, k, cap, false, null, token).ConfigureAwait(false);
            Require(source.CanRead && source.Position == data.Length, "unexpected final position or ownership");
            if (k > 1)
            {
                // Both the scheduler trace AND actual stream requests must match.
                Require(expectedReads.SequenceEqual(source.Calls) && expectedReads.SequenceEqual(probe.ScheduledReads),
                    "candidate did not apply the requested cuts");
                probe.VerifySuccess(k, data.Length, output);
                boundaries += splits.Length;
            }
            else
            {
                Require(probe.ScheduledReads.Count == 0, "K=1 must use the sequential kernel");
            }
            meter.CheckReleased();
            calls++;
            Emit(new
            {
                kind = "oracle", Seed, profile.Maximum, suite = suite.Value, sourceBytes = data.Length,
                sourceHash = Convert.ToHexString(SHA256.HashData(data.Span)), splits,
                actual = source.Calls, launched = probe.ScheduledReads,
                ordered = Digest(CollectionsMarshal.AsSpan(output)), probe.PeakQueue,
                probe.RequestedBytes, probe.PeakBytes, probe.Telemetry.WastedSpeculativeBytes,
            });
            if (mutate && k > 1 && output.Count > 0)
            {
                // Deliberately corrupt one delivery *after* verifying real split application.
                output[0] = output[0] with { Length = output[0].Length + 1 };
                injected = true;
            }
            return new ParallelScanOutput([.. output],
                new ScanDiagnosticTelemetry(probe.Telemetry.WastedSpeculativeBytes, probe.Telemetry.BytesCopied));
        }

        try
        {
            await ScannerDifferentialOracle.VerifyParallelSegmentScannerAsync(
                Candidate, "Scan007BenchmarkHarness.ScanSpeculativeParallelAsync", profile,
                seed: Seed, segmentCounts: [1, 2, 4, 8], randomJitterTrials: 8,
                checkWastedWorkBound: true).ConfigureAwait(false);
            Require(!mutate && calls >= 150 && boundaries > 0, "oracle missed cases or ignored a changed boundary");
            Emit(new { kind = "coverage", profile.Maximum, calls, boundaries });
        }
        catch (ScannerOracleException error) when (mutate && injected)
        {
            Emit(new { kind = "negative", profile.Maximum, detail = error.Message });
        }
    }

    private static async Task ExactAsync(string mode, HashSuiteId suite)
    {
        bool adaptive = mode is not ("no-convergence" or "file-irregular");
        bool file = mode.StartsWith("file-", StringComparison.Ordinal);
        byte[] bytes = new byte[Prefix + 11 * Misaligned + 73];
        bytes.AsSpan(0, Prefix).Fill(0xAD);
        if (file || mode == "tiny-reads")
        {
            new XorShift64(Seed).Fill(bytes.AsSpan(Prefix));
        }
        var expected = ChunkingReference.Chunk(bytes.AsSpan(Prefix), ChunkingKernelProfile.FastCdcGear(Stable), suite);
        using Stream source = file ? TemporaryFile(bytes, mode != "file-sync")
            : new ReadWitness(bytes, Prefix, limit: mode == "tiny-reads" ? 8191 : int.MaxValue);
        source.Position = Prefix;
        var meter = new BatchMeter();
        int cut = expected[0].Length;
        int[]? splits = mode == "file-irregular"
            ? [cut - 1, cut, cut + 1, 2 * Maximum + 1, bytes.Length - Prefix - 1]
            : null;
        int capacity = splits == null ? Misaligned : bytes.Length - Prefix;
        var probe = new Scan007Probe(meter, splits);
        int delivered = 0;
        await probe.RunAsync(source, Stable, suite, async (chunk, content, token) =>
        {
            Require(!probe.InCallback && !token.IsCancellationRequested, "overlap or late delivery");
            probe.InCallback = true;
            try
            {
                Require(expected[delivered++] == chunk, "differential mismatch");
                await Task.Yield();
                Require(content.Span.SequenceEqual(bytes.AsSpan(Prefix + checked((int)chunk.Offset), chunk.Length)),
                    "borrowed bytes changed before callback completion");
            }
            finally
            {
                probe.InCallback = false;
            }
        }, 4, capacity, adaptive, null, CancellationToken.None).ConfigureAwait(false);
        Require(delivered == expected.Length && source.CanRead && source.Position == source.Length,
            "incomplete scan or ownership mismatch");
        probe.VerifySuccess(4, bytes.Length - Prefix, expected);
        meter.CheckReleased();
        if (splits != null)
        {
            long cursor = 0;
            var ends = splits.Append(bytes.Length - Prefix).ToHashSet();
            foreach (Interval read in probe.PositionalReads.OrderBy(r => r.Start))
            {
                Require(read.Start == Prefix + cursor && read.Length > 0, "missing or duplicated positional bytes");
                cursor += read.Length;
                ends.Remove(checked((int)cursor));
            }
            Require(ends.Count == 0 && cursor == bytes.Length - Prefix &&
                probe.ScheduledReads.Skip(1).Select(interval => interval.Start).SequenceEqual(splits.Select(i => (long)i)),
                "requested split absent from actual RandomAccess reads");
        }
        if (mode is "gated-tail" or "no-convergence")
        {
            Require(expected[..^1].All(chunk => chunk.Length == Maximum), "expected forced Maximum cuts");
            Require(probe.AbsoluteConvergences.Count == 0, "misaligned zero ranges falsely converged");
            Require(adaptive ? probe.DrainOffset > 0 && probe.DrainCarry > 0 : probe.DrainOffset is null,
                "missing or unexpected sequential handoff");
            Require(probe.Skipped > 0 == adaptive, "skip guard did not match the scenario");
        }
        Emit(new
        {
            kind = "exact", mode, suite = suite.Value, delivered, ordered = Digest(expected),
            splits, probe.PositionalReads, probe.AbsoluteConvergences, probe.DrainOffset, probe.DrainCarry, probe.PeakQueue, probe.PeakBytes,
            probe.RequestedBytes, probe.Telemetry.PeakPooledBytes, probe.Telemetry.WastedSpeculativeBytes,
            probe.Skipped, probe.ReadCalls, probe.BytesRead, probe.Returns,
        });
    }

    private static FileStream TemporaryFile(byte[] bytes, bool asyncHandle, bool writable = false)
    {
        string path = Path.GetTempFileName();
        File.WriteAllBytes(path, bytes);
        return new FileStream(path, FileMode.Open, writable ? FileAccess.ReadWrite : FileAccess.Read, FileShare.Read, 4096,
            FileOptions.DeleteOnClose | (asyncHandle ? FileOptions.Asynchronous : FileOptions.None));
    }

    private static async Task FileEofAsync()
    {
        // Fault injection only. The normal experiment requires an immutable file.
        using var source = TemporaryFile(new byte[3 * Misaligned], asyncHandle: true, writable: true);
        using var release = new ManualResetEventSlim();
        var meter = new BatchMeter();
        var probe = new Scan007Probe(meter)
        {
            BeforeWorker = _ => Require(release.Wait(Timeout), "file worker stalled"),
        };
        var task = probe.RunAsync(source, Stable, Blake, Ignore, 2, Misaligned, false, null, CancellationToken.None);
        try
        {
            Require(!task.IsCompleted && probe.ScheduledReads.Count == 2, "workers did not hold advertised length");
            source.SetLength(source.Length - 1);
        }
        finally
        {
            release.Set();
        }
        try
        {
            await task.WaitAsync(Timeout).ConfigureAwait(false);
            throw new InvalidDataException("successful scan of truncated file");
        }
        catch (EndOfStreamException)
        {
            probe.CheckReleased();
            meter.CheckReleased();
        }
    }

    private static async Task TerminalAsync(string mode)
    {
        bool pending = mode is "cancel-pending" or "handler-fault";
        bool early = mode is "early-eof" or "drain-eof";
        bool cancel = mode.StartsWith("cancel-", StringComparison.Ordinal);
        var meter = new BatchMeter();
        using var releaseWorker = new ManualResetEventSlim();
        var workerEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var handlerEntered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var probe = new Scan007Probe(meter)
        {
            BeforeWorker = slot =>
            {
                if (slot == 1 && pending)
                {
                    workerEntered.TrySetResult();
                    Require(releaseWorker.Wait(Timeout), "worker was not released");
                }
            },
        };
        var fault = new IOException("injected sink failure");
        int calls = 0;
        using var cts = new CancellationTokenSource();
        using var source = new ReadWitness(new byte[11 * Misaligned + 73], 0, early ? 1 : 0);
        async ValueTask Sink(ChunkKernelChunk chunk, ReadOnlyMemory<byte> content, CancellationToken token)
        {
            Require(!token.IsCancellationRequested, "new callback after observed cancellation");
            calls++;
            if (mode == "cancel-stitch" && calls == 3)
            {
                Require(chunk.Offset == 2 * Maximum, "expected first stitched chunk");
                cts.Cancel();
            }
            if (pending)
            {
                probe.InCallback = true;
                try
                {
                    await workerEntered.Task.WaitAsync(Timeout, token).ConfigureAwait(false);
                    handlerEntered.SetResult();
                    Require(content.Length == chunk.Length && probe.Returns == 0, "premature return");
                    if (!cancel)
                    {
                        throw fault;
                    }
                    cts.Cancel();
                    token.ThrowIfCancellationRequested();
                }
                finally
                {
                    probe.InCallback = false;
                }
            }
        }

        var operation = probe.RunAsync(source, Stable, Blake, Sink, 4, Misaligned, mode == "drain-eof", null, cts.Token);
        if (pending)
        {
            try
            {
                await handlerEntered.Task.WaitAsync(Timeout).ConfigureAwait(false);
                Require(!operation.IsCompleted && probe.Returns == 0, "returned before worker join");
            }
            finally
            {
                releaseWorker.Set();
            }
        }
        try
        {
            await operation.WaitAsync(Timeout).ConfigureAwait(false);
            throw new InvalidDataException($"unexpected success for {mode}, callbacks={calls}");
        }
        catch (EndOfStreamException) when (early)
        {
            Require((probe.DrainOffset != null) == (mode == "drain-eof"), "wrong EOF path");
        }
        catch (OperationCanceledException error) when (cancel && error.CancellationToken == cts.Token)
        {
            Require(calls == (pending ? 1 : 3), "wrong terminal callback count");
        }
        catch (IOException error) when (ReferenceEquals(error, fault))
        {
            Require(calls == 1, "continued after callback error");
        }
        probe.CheckReleased();
        meter.CheckReleased();
        Require(source.CanRead, "caller-owned source closed");
    }

    private static async Task RentFaultAsync(int attempt)
    {
        var meter = new BatchMeter();
        var probe = new Scan007Probe(meter) { FailRent = attempt };
        using var source = new MemoryStream(new byte[Misaligned + 1], writable: false);
        var budget = new GlobalWorkerBudget(3);
        try
        {
            await probe.RunAsync(source, Stable, Blake, Ignore, 4, Misaligned, true, budget,
                CancellationToken.None).ConfigureAwait(false);
            throw new InvalidDataException("missing rent failure");
        }
        catch (IOException error) when (ReferenceEquals(error, probe.Failure))
        {
            int returnedBudget = budget.TryAcquire(4);
            Emit(new { kind = "rent-fault", attempt, probe.Rentals, probe.Returns, returnedBudget });
            probe.CheckReleased();
            meter.CheckReleased();
            Require(returnedBudget == 3, "lost or duplicated worker slots");
        }
    }

    private static ValueTask Ignore(ChunkKernelChunk chunk, ReadOnlyMemory<byte> content, CancellationToken token) =>
        ValueTask.CompletedTask;

    private static async Task<Scan007Probe> CountersAsync()
    {
        var meter = new BatchMeter();
        var probe = new Scan007Probe(meter);
        using var source = new MemoryStream(new byte[8 * Misaligned + 1], writable: false);
        await probe.RunAsync(source, Stable, Blake, Ignore, 4, Misaligned, true, null,
            CancellationToken.None).ConfigureAwait(false);
        probe.CheckReleased();
        meter.CheckReleased();
        Emit(new
        {
            kind = "pool", probe.RequestedBytes, probe.PeakBytes, probe.Telemetry.PeakPooledBytes,
            probe.Skipped, probe.Telemetry.SpeculativeHashSkippedBytes,
        });
        return probe;
    }

    private static async Task CheckPeakAsync()
    {
        var probe = await CountersAsync().ConfigureAwait(false);
        Require(probe.PeakBytes > probe.RequestedBytes && probe.PeakBytes == probe.Telemetry.PeakPooledBytes,
            "PeakPooledBytes omitted the oversized bucket");
    }

    private static async Task CheckSkippedAsync()
    {
        var probe = await CountersAsync().ConfigureAwait(false);
        Require(probe.Skipped > 0 && probe.Skipped == probe.Telemetry.SpeculativeHashSkippedBytes,
            "skipped speculative hash bytes were not reported");
    }
}
#endif
