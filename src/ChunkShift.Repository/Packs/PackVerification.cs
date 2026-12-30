using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.Packs;

/// <summary>
/// A result for one read. Copy preparation optionally retains the SHA-256 of
/// each exact verified representation and reuses the one-frame read buffer.
/// This is a private repack operation, never a cross-generation trust cache.
/// </summary>
internal sealed class PackVerification
{
    private readonly Hash256[]? _bindings;
    private readonly byte[]? _scratch;
    private int _busy;

    internal PackIndex Index { get; }
    internal PackDescriptor Descriptor { get; }
    internal bool MatchedExpected { get; }
    internal int CopiedFrames { get; private set; }
    internal long CopiedStoredBytes { get; private set; }

    private PackVerification(PackIndex index, PackDescriptor descriptor, bool matched,
        Hash256[]? bindings, byte[]? scratch)
    {
        Index = index;
        Descriptor = descriptor;
        MatchedExpected = matched;
        _bindings = bindings;
        _scratch = scratch;
    }

    internal static Task<PackVerification> VerifyForRebuildAsync(Stream source, PackLimits limits, CancellationToken ct) =>
        VerifyAsync(source, limits, expected: null, prepareCopy: false, ct, batchReads: true);

    internal static async Task<PackVerification> VerifyAsync(Stream source, PackLimits limits,
        PackDescriptor? expected, bool prepareCopy, CancellationToken ct, bool batchReads = false)
    {
        if (prepareCopy && expected == null)
        {
            throw new ArgumentException("Copy preparation requires a trusted descriptor.", nameof(expected));
        }
        var index = await PackReader.OpenAsync(source, limits, expected, prepareCopy, ct).ConfigureAwait(false);
        ct.ThrowIfCancellationRequested();
        // Rebuild can fill the same scratch with several whole frames. Never
        // enlarge it past the stored-byte budget or the validated payload.
        long payloadBytes = index.DirectoryOffset - PackLayout.HeaderBytes;
        int batchBytes = batchReads
            ? (int)Math.Min(payloadBytes, Math.Min(PackLayout.BatchBytes, limits.MaxStoredBytes))
            : 0;
        var buffer = new byte[Math.Max(index.MaximumStoredLength, batchBytes)];
        var bindings = prepareCopy ? new Hash256[index.FrameCount] : null;
        var digest = await index.HashPayloadAsync(buffer, batchBytes, bindings, ct).ConfigureAwait(false);
        var observed = new PackDescriptor(index.PackId, digest, index.HashSuite, index.PhysicalBytes, index.FrameCount);
        if (expected is { } d && observed != d)
        {
            throw new PackDescriptorMismatchException();
        }
        return new(index, observed, expected.HasValue, bindings, prepareCopy ? buffer : null);
    }

    internal static Hash256 Fingerprint(ReadOnlySpan<byte> stored)
    {
        Span<byte> digest = stackalloc byte[32];
        SHA256.HashData(stored, digest);
        return Hash256.FromBytes(digest);
    }

    internal void CheckBinding(PackLocation frame, ReadOnlySpan<byte> stored)
    {
        if (!MatchedExpected || _bindings == null || stored.Length != frame.StoredLength ||
            !_bindings[frame.Ordinal].FixedTimeEquals(Fingerprint(stored)))
        {
            throw new InvalidDataException("Copy bytes differ from the verified representation.");
        }
    }

    internal async ValueTask<PackLocation> CopyFrameAsync(int ordinal, PackWriter destination,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        if (!MatchedExpected || _scratch == null || destination.HashSuite != Descriptor.HashSuite ||
            destination.PackId == Descriptor.PackId)
        {
            throw new InvalidOperationException("Copy requires a verified source and a fresh compatible pack.");
        }
        if (Interlocked.Exchange(ref _busy, 1) != 0)
        {
            throw new InvalidOperationException("Concurrent copy from a single scratch buffer.");
        }
        try
        {
            var frame = Index.At(ordinal);
            var bytes = _scratch.AsMemory(0, frame.StoredLength);
            // Check CRC and strong binding on the same bytes submitted to the
            // writer. No caller-supplied path, stream, offset or digest.
            await Index.ReadStoredAsync(frame, bytes, ct).ConfigureAwait(false);
            var input = PackInput.Transfer(this, ordinal, bytes);
            var result = await destination.AppendAsync(input, ct).ConfigureAwait(false);
            CopiedFrames = checked(CopiedFrames + 1);
            CopiedStoredBytes = checked(CopiedStoredBytes + frame.StoredLength);
            return result;
        }
        finally
        {
            Volatile.Write(ref _busy, 0);
        }
    }
}
