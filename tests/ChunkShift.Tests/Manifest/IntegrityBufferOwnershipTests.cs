using System.Collections.Concurrent;
using System.Diagnostics.Tracing;
using System.Runtime.InteropServices;
using ChunkShift.Primitives;

namespace ChunkShift.Tests.Manifest;

// ArrayPool events are process-wide. Keep this listener out of concurrent
// allocation tests and count only arrays observed by this content stream.
[Collection(CsmStreamingScaleGroup.Name)]
public sealed class IntegrityBufferOwnershipTests
{
    private const int MiB = 1 << 20;

    [Theory]
    [InlineData(1, false)]
    [InlineData(1, true)]
    [InlineData(6, false)]
    [InlineData(6, true)]
    public async Task FailedRead_ReturnsEachRentalOnce(int failOnRead, bool cancel)
    {
        // The first record needs five 1 MiB reads. The final record grows
        // the rental to 2 MiB before read six.
        byte[] content = new byte[7 * MiB];
        byte[] manifest = await VerifyContentIntegrityTests.CreateFixedSliceManifestAsync(
            content, HashSuiteIds.Blake3256V1, 5 * MiB);
        using var cancellation = new CancellationTokenSource();
        using var source = new InterruptedStream(content, failOnRead, cancel ? cancellation : null);
        using var metadata = new MemoryStream(manifest, writable: false);
        using var returns = new PoolReturns();

        Task<ManifestVerificationResult> verification =
            ChunkManifest.VerifyContentIntegrityAsync(source, metadata, cancellation.Token);
        if (cancel)
        {
            OperationCanceledException error =
                await Assert.ThrowsAnyAsync<OperationCanceledException>(() => verification);
            Assert.Equal(cancellation.Token, error.CancellationToken);
        }
        else
        {
            await Assert.ThrowsAsync<IOException>(() => verification);
        }

        Assert.True(source.CanRead);
        Assert.True(metadata.CanRead);
        Assert.NotEmpty(source.Rentals);
        Assert.All(source.Rentals, rental => Assert.Equal(1, returns.Count(rental)));
    }

    private sealed class InterruptedStream(byte[] content, int failOnRead, CancellationTokenSource? cancel)
        : MemoryStream(content, writable: false)
    {
        private int _reads;

        public override bool CanSeek => false;

        internal HashSet<(int Id, int Size)> Rentals { get; } = [];

        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (!MemoryMarshal.TryGetArray((ReadOnlyMemory<byte>)buffer, out var segment))
            {
                throw new InvalidOperationException("The read did not use an array.");
            }

            Rentals.Add((segment.Array!.GetHashCode(), segment.Array.Length));
            return ++_reads == failOnRead
                ? FailAsync(cancellationToken)
                : base.ReadAsync(buffer, cancellationToken);
        }

        private async ValueTask<int> FailAsync(CancellationToken cancellationToken)
        {
            await Task.Yield();
            cancel?.Cancel();
            cancellationToken.ThrowIfCancellationRequested();
            throw new IOException("Interrupted content read.");
        }
    }

    private sealed class PoolReturns : EventListener
    {
        private readonly ConcurrentDictionary<(int Id, int Size), int> _counts = new();

        internal int Count((int Id, int Size) rental) => _counts.GetValueOrDefault(rental);

        protected override void OnEventSourceCreated(EventSource source)
        {
            if (source.Name == "System.Buffers.ArrayPoolEventSource")
            {
                EnableEvents(source, EventLevel.Verbose);
            }
        }

        protected override void OnEventWritten(EventWrittenEventArgs data)
        {
            if (data.EventName == "BufferReturned" && data.Payload is [int id, int size, ..] && size >= MiB)
            {
                _counts.AddOrUpdate((id, size), 1, static (_, count) => count + 1);
            }
        }
    }
}
