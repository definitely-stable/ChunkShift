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
