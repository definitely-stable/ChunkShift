using System.Buffers;
using System.Runtime.InteropServices;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

namespace ChunkShift.Tests.Manifest;

public sealed class VerifyIntegrityBufferTests
{
    private const int Small = 64 * 1024;
    private const int Piece = 1 << 20;
    private const int Range = 4 << 20;

    [Theory]
    [InlineData(0L, 0L)]
    [InlineData(1L, 1L)]
    [InlineData(Range - 1L, 1L)]
    [InlineData(Range, 1L)]
    [InlineData(Range + 1L, 2L)]
    [InlineData(int.MaxValue, 512L)]
    [InlineData(long.MaxValue - Range + 1, (1L << 41) - 1)]
    [InlineData(long.MaxValue - Range + 2, 1L << 41)]
    [InlineData(long.MaxValue, 1L << 41)]
    public void CountRanges_RoundsUpWithoutSignedOverflow(long length, long expected)
    {
        Assert.Equal(expected, CsmIntegrityVerifier.CountRanges(length));
    }

    [Theory]
    [InlineData(Small, 0, 1)]         // first read
    [InlineData(Small, 0, 2)]         // trailing byte probe
    [InlineData(Small, Range, 2)]     // first read after a resize
    [InlineData(Small, Range, 3)]     // partially filled replacement
    [InlineData(Piece * 5, 0, 1)]     // incremental hashing
    [InlineData(Piece * 5, 0, 5)]     // final incremental piece
    [InlineData(Small, Range, 0)]     // success through both ranges
    public async Task Sequential_RetainsTheActiveBufferUntilEachReadCompletes(
        int first, int second, int failOnRead)
    {
        int[] lengths = second == 0 ? [first] : [first, second];
        using var manifest = await EncodeZeroRangesAsync(lengths);
        var pool = new TrackingPool();
        using var content = new ReadProbe(first + second, pool, failOnRead);

        Task<ManifestVerificationResult> operation =
            CsmIntegrityVerifier.VerifyAsync(content, manifest, pool, CancellationToken.None);
        if (failOnRead == 0)
        {
            Assert.True((await operation).IsValid);
        }
        else
        {
            Assert.Same(content.Failure, await Assert.ThrowsAsync<IOException>(() => operation));
        }

        Assert.True(content.CanRead);
        Assert.True(manifest.CanRead);
        Assert.Equal(first > Range ? Piece : Small, pool.Requests[0]);
        if (second != 0)
        {
            Assert.Equal(Range, pool.Requests[1]);
        }
        pool.AssertBalanced();
    }

    [Fact]
    public async Task Sequential_ReplacementRentFailure_DoesNotReturnThePreviousBufferTwice()
    {
        using var manifest = await EncodeZeroRangesAsync(Small, Range);
        using var content = new MemoryStream(new byte[Small], writable: false);
        var failure = new InvalidOperationException("Replacement unavailable.");
        var pool = new TrackingPool
        {
            BeforeRent = size =>
            {
                if (size == Range)
                {
                    throw failure;
                }
            },
        };

        Assert.Same(failure, await Assert.ThrowsAsync<InvalidOperationException>(() =>
            CsmIntegrityVerifier.VerifyAsync(content, manifest, pool, CancellationToken.None)));
        Assert.Equal([Small], pool.Requests);
        pool.AssertBalanced();
    }

    private static readonly TimeSpan HangGuard = TimeSpan.FromSeconds(30);

    [ParallelFileFact]
    public async Task Parallel_CancellationAfterProducerCompletion_CannotValidateUnreadContent()
    {
        const int length = 5 * Piece;
        using var manifest = await EncodeZeroRangesAsync(length);
        using var file = CreateFile(length, changeLastByte: true);
        using var source = new CancellationTokenSource();
        using var gate = new ManualResetEventSlim();
        var pool = new TrackingPool { BeforeRent = _ => Assert.True(gate.Wait(HangGuard)) };

        // This memory-backed producer drains synchronously. Hold all workers
        // before their first read so cancellation cannot race a completed hash.
        var operation = CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, source.Token);
        try
        {
            Assert.False(operation.IsCompleted);
            Assert.Equal(manifest.Length, manifest.Position);
            source.Cancel();
        }
        finally
        {
            gate.Set();
        }

        var canceled = await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            operation.WaitAsync(HangGuard));
        Assert.Equal(source.Token, canceled.CancellationToken);
        Assert.Equal([Range, Range], pool.Requests);
        pool.AssertBalanced();
        Assert.True(file.CanRead);

        file.Position = 0;
        manifest.Position = 0;
        var control = await ChunkManifest.VerifyContentIntegrityAsync(file, manifest);
        Assert.Equal(ManifestVerificationFailure.Content, control.Failures);
    }

    [ParallelFileFact]
    public async Task Parallel_WorkerCancellationWithoutCallerCancellation_IsNotSuccess()
    {
        using var manifest = await EncodeZeroRangesAsync(5 * Piece);
        using var file = CreateFile(5 * Piece, changeLastByte: true);
        var pool = new TrackingPool { BeforeRent = _ => throw new OperationCanceledException() };

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, CancellationToken.None)
                .WaitAsync(HangGuard));
        pool.AssertBalanced();
    }

    [ParallelFileFact]
    public async Task Parallel_WorkerRentFailure_InterruptsProducerOnFullQueue()
    {
        // More than twice the worker limit of four. With no readers the
        // producer will block unless a worker's failed rent aborts the queue.
        using var manifest = await EncodeZeroRangesAsync(Enumerable.Repeat(Range, 10).ToArray());
        using var file = CreateFile(10 * Range);
        using var source = new CancellationTokenSource();
        var failure = new InvalidOperationException("Worker lease unavailable.");
        var pool = new TrackingPool { BeforeRent = _ => throw failure };

        try
        {
            Assert.Same(failure, await Assert.ThrowsAsync<InvalidOperationException>(() =>
                CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, source.Token)
                    .WaitAsync(HangGuard)));
            Assert.False(source.IsCancellationRequested);
            pool.AssertBalanced();
        }
        finally
        {
            source.Cancel();
        }
    }

    [ParallelFileFact]
    public async Task Parallel_WorkerFailure_CancelsCooperativeManifestRead()
    {
        using var encoded = await EncodeZeroRangesAsync(5 * Piece);
        using var reachedEof = new ManualResetEventSlim();
        using var manifest = new BlockingEofStream(encoded.ToArray(), reachedEof);
        using var file = CreateFile(5 * Piece);
        using var source = new CancellationTokenSource();
        var failure = new IOException("Worker failed with the producer awaiting EOF.");
        var pool = new TrackingPool
        {
            BeforeRent = _ =>
            {
                Assert.True(reachedEof.Wait(HangGuard));
                throw failure;
            },
        };

        try
        {
            Assert.Same(failure, await Assert.ThrowsAsync<IOException>(() =>
                CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, source.Token)
                    .WaitAsync(HangGuard)));
            Assert.False(source.IsCancellationRequested);
            pool.AssertBalanced();
        }
        finally
        {
            source.Cancel();
        }
    }

    [ParallelFileFact]
    public async Task Parallel_PositionedReadFailure_JoinsWorkersAndReturnsBuffers()
    {
        using var manifest = await EncodeZeroRangesAsync(5 * Piece);
        using var file = CreateFile(5 * Piece);
        using var gate = new ManualResetEventSlim();
        var pool = new TrackingPool { BeforeRent = _ => Assert.True(gate.Wait(HangGuard)) };

        var operation = CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, CancellationToken.None);
        // Close only after path selection and before the first RandomAccess read.
        file.Dispose();
        gate.Set();

        await Assert.ThrowsAsync<ObjectDisposedException>(() => operation.WaitAsync(HangGuard));
        Assert.Equal([Range, Range], pool.Requests);
        pool.AssertBalanced();
        Assert.True(manifest.CanRead);
    }

    [ParallelFileFact]
    public async Task Parallel_ProducerError_JoinsWorkersAndPreservesOriginalError()
    {
        using var manifest = await EncodeZeroRangesAsync(5 * Piece);
        manifest.SetLength(manifest.Length - 1);
        using var file = CreateFile(5 * Piece);
        var pool = new TrackingPool();

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, CancellationToken.None)
                .WaitAsync(HangGuard));
        Assert.Equal([Range, Range], pool.Requests);
        pool.AssertBalanced();
        Assert.True(file.CanRead);
        Assert.True(manifest.CanRead);
    }

    [ParallelFileFact]
    public async Task Parallel_WorkerFaultWinsOverProducerError()
    {
        using var manifest = await EncodeZeroRangesAsync(5 * Piece);
        manifest.SetLength(manifest.Length - 1);
        using var file = CreateFile(5 * Piece);
        using var gate = new ManualResetEventSlim();
        var failure = new IOException("Worker failed while producer rejected the trailer.");
        var pool = new TrackingPool
        {
            BeforeRent = _ =>
            {
                Assert.True(gate.Wait(HangGuard));
                throw failure;
            },
        };

        var operation = CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, CancellationToken.None);
        gate.Set();

        Assert.Same(failure, await Assert.ThrowsAsync<IOException>(() =>
            operation.WaitAsync(HangGuard)));
        pool.AssertBalanced();
    }

    [Theory]
    [InlineData(Range - 1)]
    [InlineData(Range)]
    [InlineData(Range + 1)]
    [InlineData(2 * Range - 1)]
    [InlineData(2 * Range)]
    [InlineData(2 * Range + 1)]
    [InlineData(3 * Range - 1)]
    [InlineData(3 * Range)]
    [InlineData(3 * Range + 1)]
    [InlineData(4 * Range - 1)]
    [InlineData(4 * Range)]
    [InlineData(4 * Range + 1)]
    public async Task ReadOnlyFile_WorkerLeasesAreBoundedByRemainingLengthAndCpu(int length)
    {
        const int prefix = 137;
        using var file = CreateFile(prefix + length);
        file.Position = prefix;
        int[] lengths = Enumerable.Range(0, (length + Piece - 1) / Piece)
            .Select(i => Math.Min(Piece, length - i * Piece))
            .ToArray();
        using var manifest = await EncodeZeroRangesAsync(lengths);
        var pool = new TrackingPool();

        var result = await CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, CancellationToken.None)
            .WaitAsync(HangGuard);

        Assert.True(result.IsValid);
        Assert.False(result.ContentBoundariesVerified);
        Assert.Equal(prefix + length, file.Position);
        Assert.Equal(manifest.Length, manifest.Position);
        pool.AssertBalanced();

        if (length <= Range || Environment.ProcessorCount == 1)
        {
            // Sequential only, with the extra one-byte EOF probe.
            Assert.Equal([Math.Min(length, Range), 1], pool.Requests);
        }
        else
        {
            int workers = Math.Min(Math.Min(Environment.ProcessorCount, 4), (length + Range - 1) / Range);
            Assert.Equal(Enumerable.Repeat(Range, workers), pool.Requests);
        }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task WritableOrDerivedFile_UsesStreamReadsInsteadOfPositionedReads(bool derived)
    {
        const int prefix = 137;
        const int length = 5 * Piece;
        string path = Path.GetTempFileName();
        using (var output = File.Create(path))
        {
            output.SetLength(prefix + length);
        }
        using FileStream file = derived
            ? new FileStreamProbe(path)
            : new FileStream(path, FileMode.Open, FileAccess.ReadWrite, FileShare.None, 4096,
                FileOptions.DeleteOnClose);
        file.Position = prefix;
        using var manifest = await EncodeZeroRangesAsync(length);
        var pool = new TrackingPool();

        var result = await CsmIntegrityVerifier.VerifyAsync(file, manifest, pool, CancellationToken.None)
            .WaitAsync(HangGuard);

        Assert.True(result.IsValid);
        Assert.False(result.ContentBoundariesVerified);
        Assert.Equal(prefix + length, file.Position);
        Assert.Equal([Piece, 1], pool.Requests);
        pool.AssertBalanced();
        if (file is FileStreamProbe probe)
        {
            Assert.True(probe.Reads >= 6);
        }
    }

    [ParallelFileFact]
    public async Task Parallel_ThrowingAbortCallback_PreservesInvalidManifestError()
    {
        using var encoded = await EncodeZeroRangesAsync(5 * Piece);
        using var file = CreateFile(5 * Piece);
        using var manifest = new CallbackAtEof([.. encoded.ToArray(), 0x7f], encoded.Length);

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            ChunkManifest.VerifyContentIntegrityAsync(file, manifest).WaitAsync(HangGuard));

        Assert.Equal(1, manifest.Callbacks);
        Assert.True(file.CanRead);
        Assert.True(manifest.CanRead);
    }

    [ParallelFileFact]
    public async Task Parallel_ThrowingAbortCallback_PreservesPositionedReadError()
    {
        using var encoded = await EncodeZeroRangesAsync(5 * Piece);
        using var file = CreateFile(5 * Piece);
        // The only range is still buffered when the producer checks EOF.
        // Inject the same file fault as Parallel_PositionedReadFailure, before
        // FlushAsync can make this range available to exactly one worker.
        using var manifest = new CallbackAtEof(encoded.ToArray(), encoded.Length, file.Dispose);

        await Assert.ThrowsAsync<ObjectDisposedException>(() =>
            ChunkManifest.VerifyContentIntegrityAsync(file, manifest).WaitAsync(HangGuard));

        Assert.Equal(1, manifest.Callbacks);
        Assert.True(manifest.CanRead);
    }

    private sealed class CallbackAtEof(byte[] bytes, long boundary, Action? onEof = null)
        : MemoryStream(bytes, writable: false)
    {
        private CancellationTokenRegistration _registration;
        private int _callbacks;

        internal int Callbacks => Volatile.Read(ref _callbacks);

        public override ValueTask<int> ReadAsync(
            Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            long left = boundary - Position;
            if (left > 0)
            {
                // Keep any trailing byte out of the reader's initial read-ahead.
                return base.ReadAsync(buffer[..checked((int)Math.Min(left, buffer.Length))], cancellationToken);
            }

            // Keep the registration until stream disposal. In particular it
            // must survive this read returning to EnsureEofAsync.
            _registration = cancellationToken.Register(() =>
            {
                Interlocked.Increment(ref _callbacks);
                throw new InvalidOperationException("Injected cancellation callback error.");
            });
            onEof?.Invoke();
            return base.ReadAsync(buffer, cancellationToken);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                _registration.Dispose();
            }

            base.Dispose(disposing);
        }
    }

    private sealed class FileStreamProbe(string path) :
        FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.DeleteOnClose)
    {
        internal int Reads { get; private set; }

        public override ValueTask<int> ReadAsync(
            Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            Reads++;
            return base.ReadAsync(buffer, cancellationToken);
        }
    }

    private sealed class BlockingEofStream(byte[] bytes, ManualResetEventSlim reachedEof)
        : MemoryStream(bytes, writable: false)
    {
        public override async ValueTask<int> ReadAsync(
            Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (Position == Length)
            {
                reachedEof.Set();
                await Task.Delay(Timeout.Infinite, cancellationToken);
            }

            return base.Read(buffer.Span);
        }
    }

    private static FileStream CreateFile(int length, bool changeLastByte = false)
    {
        string path = Path.GetTempFileName();
        using (var output = File.Create(path))
        {
            output.SetLength(length);
            if (changeLastByte)
            {
                output.Position = length - 1;
                output.WriteByte(1);
            }
        }

        return new FileStream(
            path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.DeleteOnClose);
    }

    private sealed class ParallelFileFactAttribute : FactAttribute
    {
        public ParallelFileFactAttribute()
        {
            if (Environment.ProcessorCount < 2)
            {
                Skip = "The FileStream parallel path requires two logical processors.";
            }
        }
    }

    private static async Task<MemoryStream> EncodeZeroRangesAsync(params int[] lengths)
    {
        ChunkScanConfiguration.ProfileRegistration profile =
            ChunkScanConfiguration.ResolveProfileRegistration(null);
        var encoded = new MemoryStream();
        using var encoder = await CsmEncoderSession.CreateAsync(
            encoded, HashSuiteIds.Default, profile.Id, profile.Fingerprint,
            includeBlockIndex: false, CancellationToken.None);
        byte[] zeros = new byte[lengths.Max()];
        foreach (int length in lengths)
        {
            ChunkId id = new(HashSuiteHasher.Hash(HashSuiteIds.Default, zeros.AsSpan(0, length)));
            await encoder.AppendAsync(id, checked((uint)length), CancellationToken.None);
        }

        _ = await encoder.CompleteAsync(CancellationToken.None);
        encoded.Position = 0;
        return encoded;
    }

    private sealed class ReadProbe(int size, TrackingPool pool, int failOnRead)
        : MemoryStream(new byte[size], writable: false)
    {
        private int _reads;
        internal IOException Failure { get; } = new("Injected read failure.");

        public override async ValueTask<int> ReadAsync(
            Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            Assert.True(MemoryMarshal.TryGetArray((ReadOnlyMemory<byte>)buffer, out var segment));
            Assert.True(pool.IsActive(segment.Array!));
            await Task.Yield();
            Assert.True(pool.IsActive(segment.Array!));
            if (++_reads == failOnRead)
            {
                throw Failure;
            }

            return base.Read(buffer.Span);
        }
    }

    private sealed class TrackingPool : ArrayPool<byte>
    {
        private readonly HashSet<byte[]> _active = [];
        private int _returns;
        private int _duplicates;

        internal List<int> Requests { get; } = [];
        internal Action<int>? BeforeRent { get; init; }

        public override byte[] Rent(int minimumLength)
        {
            BeforeRent?.Invoke(minimumLength);
            var buffer = new byte[minimumLength];
            lock (_active)
            {
                Requests.Add(minimumLength);
                _active.Add(buffer);
            }
            return buffer;
        }

        public override void Return(byte[] array, bool clearArray = false)
        {
            lock (_active)
            {
                _returns++;
                if (!_active.Remove(array))
                {
                    _duplicates++;
                }
            }
        }

        internal bool IsActive(byte[] buffer)
        {
            lock (_active)
            {
                return _active.Contains(buffer);
            }
        }

        internal void AssertBalanced()
        {
            lock (_active)
            {
                Assert.Equal(0, _duplicates);
                Assert.Equal(Requests.Count, _returns);
                Assert.Empty(_active);
            }
        }
    }
}
