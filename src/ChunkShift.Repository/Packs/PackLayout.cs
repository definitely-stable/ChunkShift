using ChunkShift.Primitives;

namespace ChunkShift.Repository.Packs;

internal readonly record struct PackId(Hash256 Value);
internal readonly record struct PackDigest(Hash256 Value);
internal readonly record struct PackDescriptor(
    PackId PackId, PackDigest PackDigest, HashSuiteId HashSuite, long PhysicalBytes, int FrameCount);

internal enum PackEncoding : ushort { Raw, ZstdSingleChunk }

internal readonly record struct PackLocation(
    ChunkObjectKey Key, int Ordinal, long Offset, int RawLength, int StoredLength, uint Crc32C, PackEncoding Encoding);

internal sealed class PackLimitException(string message) : InvalidOperationException(message);
internal sealed class PackDescriptorMismatchException() : IOException("Pack differs from the expected descriptor.");

/// <summary>Writer arithmetic only. The reader derives coordinates backwards from physical length.</summary>
internal static class PackLayout
{
    internal const int HeaderBytes = 64;
    internal const int DirectoryStride = 24;
    internal const int HashStride = 36;
    internal const int IndexStride = DirectoryStride + HashStride;
    internal const int FooterBytes = 64;
    internal const int TrailerBytes = 40;
    internal const int TailBytes = FooterBytes + TrailerBytes;
    internal const int FixedBytes = HeaderBytes + TailBytes;
    internal const int MinimumPackBytes = FixedBytes + IndexStride;
    internal const int WindowBytes = 1 << 20;
    internal const int BatchBytes = 64 * 1024;

    internal static ushort SuiteCode(HashSuiteId suite) =>
        suite == HashSuiteIds.Blake3256V1 ? (ushort)1 :
        suite == HashSuiteIds.Sha256V1 ? (ushort)2 :
        throw new NotSupportedException("Unsupported pack hash suite.");

    internal static bool FitsWire(ulong payload, uint count)
    {
        ulong overhead = FixedBytes + (ulong)count * IndexStride;
        return payload <= (ulong)count * uint.MaxValue && payload <= ulong.MaxValue - overhead;
    }

    internal static PackLayoutSize Measure(long payload, int count)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(payload);
        ArgumentOutOfRangeException.ThrowIfNegative(count);
        if (!FitsWire((ulong)payload, (uint)count))
        {
            throw new ArgumentOutOfRangeException(nameof(payload), "Payload cannot fit this number of frames.");
        }

        long overhead = FixedBytes + (long)count * IndexStride;
        if (payload > long.MaxValue - overhead)
        {
            throw new NotSupportedException("Pack exceeds Int64 positions.");
        }

        long directory = HeaderBytes + payload;
        long hash = directory + (long)count * DirectoryStride;
        return new(directory, hash, hash + (long)count * HashStride, overhead + payload);
    }
}

internal readonly record struct PackLayoutSize(long DirectoryOffset, long HashIndexOffset, long FooterOffset, long PhysicalBytes);

/// <summary>Caller ceilings for one pack. No universal target size or chunking profile.</summary>
internal sealed record PackLimits
{
    internal long MaxPhysicalBytes { get; init; } = 256L << 20;
    internal int MaxFrames { get; init; } = 65_536;
    internal int MaxIndexBytes { get; init; } = 8 << 20;
    internal long MaxMetadataBytes { get; init; } = 16L << 20;
    internal int MaxRawBytes { get; init; } = 16 << 20;
    internal int MaxStoredBytes { get; init; } = 16 << 20;
    internal int MaxCandidateBytes { get; init; } = 17 << 20;
    internal int MaxMaterializedBytes { get; init; } = 16 << 20;
    internal int MaxWindowBytes { get; init; } = PackLayout.WindowBytes;
    internal long MaxDecodedBytes { get; init; } = 1L << 30;
    internal PackCodecActivity? Activity { get; init; }
    internal bool AcceleratedCrc { get; init; }

    internal void Validate()
    {
        if (MaxPhysicalBytes < 0 || MaxFrames < 0 || MaxIndexBytes < 0 || MaxMetadataBytes < 0 ||
            MaxRawBytes < 0 || MaxStoredBytes < 0 || MaxCandidateBytes < 0 || MaxMaterializedBytes < 0 ||
            MaxWindowBytes is < 0 or > PackLayout.WindowBytes || MaxDecodedBytes < 0)
        {
            throw new ArgumentException("Invalid pack resource limits.");
        }
    }

    internal void CheckRaw(ChunkObjectKey key, int length)
    {
        _ = PackLayout.SuiteCode(key.HashSuite);
        CheckLength(length, MaxRawBytes);
        if (length > MaxDecodedBytes)
        {
            throw new PackLimitException("Single frame exceeds decoded pack work limit.");
        }
    }

    internal static void Grow(ref byte[] buffer, int required, int ceiling)
    {
        if (buffer.Length < required)
        {
            int capacity = (int)Math.Min(Math.Min(Array.MaxLength, ceiling), Math.Max(required, 2L * buffer.Length));
            buffer = new byte[capacity];
        }
    }

    internal static void CheckLength(long length, int limit)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(length);
        if (length > uint.MaxValue)
        {
            throw new ArgumentOutOfRangeException(nameof(length), "Length exceeds the Pack v1 wire range.");
        }
        if (length > Array.MaxLength)
        {
            throw new NotSupportedException("This implementation requires a frame to fit in one array.");
        }
        if (length > limit)
        {
            throw new PackLimitException("Frame size exceeds the configured limit.");
        }
    }

    internal void CheckCopyBindings(int frames)
    {
        if (PackLayout.FixedBytes + (long)frames * 96 > MaxMetadataBytes)
            throw new PackLimitException("Copy bindings exceed metadata budget.");
    }

    // A row is at most 64 bytes. Allow simultaneous old/new arrays on
    // growth, one I/O batch, header and tail. The final sort is in place.
    internal int WriterCapacity => (int)Math.Min(Math.Min(MaxFrames, Math.Min(MaxIndexBytes, Array.MaxLength) / PackLayout.IndexStride),
        Math.Max(0, MaxMetadataBytes - PackLayout.FixedBytes - PackLayout.BatchBytes) / 128);

    /// <summary>
    /// True if append fits, false if rotation is required. Throw for an impossible single
    /// frame before requesting rotation. Current state belongs to this writer.
    /// </summary>
    internal bool CanAppend(long target, HashSuiteId suite, int count, long physical, long decoded,
        HashSuiteId incoming, long rawLength, long storedLength)
    {
        _ = PackLayout.SuiteCode(incoming);
        CheckLength(rawLength, MaxRawBytes);
        CheckLength(storedLength, MaxStoredBytes);
        if (WriterCapacity == 0 || rawLength > MaxDecodedBytes ||
            storedLength > MaxPhysicalBytes - PackLayout.MinimumPackBytes)
        {
            throw new PackLimitException("Frame and index cannot fit an empty pack.");
        }

        return count == 0
            ? suite == incoming
            : suite == incoming && count < WriterCapacity && rawLength <= MaxDecodedBytes - decoded &&
              PackLayout.IndexStride + storedLength <= Math.Min(target, MaxPhysicalBytes) - physical;
    }
}

/// <summary>Optional local instrumentation at the actual codec entry points.</summary>
internal sealed class PackCodecActivity
{
    private long _encoded, _decoded;
    internal long EncoderCalls => Interlocked.Read(ref _encoded);
    internal long DecoderCalls => Interlocked.Read(ref _decoded);
    internal void Encode() => Interlocked.Increment(ref _encoded);
    internal void Decode() => Interlocked.Increment(ref _decoded);
}
