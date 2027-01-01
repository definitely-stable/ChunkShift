using System.Runtime.CompilerServices;
using ChunkShift.Primitives;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.Packs;

/// <summary>One caller-owned source, stable and exclusively leased throughout a read.</summary>
internal static class PackIO
{
    // All indexes on a stream share a position gate. Distinct wrappers over
    // the same underlying position are outside the exclusive-source contract.
    private static readonly ConditionalWeakTable<Stream, SemaphoreSlim> Gates = new();

    internal static async ValueTask ReadAsync(Stream source, long offset, Memory<byte> bytes, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (bytes.IsEmpty)
        {
            return;
        }
        // Do not bypass overridden stream behavior, including fault-injection streams.
        var file = source.GetType() == typeof(FileStream) ? (FileStream)source : null;
        var gate = file == null ? Gates.GetValue(source, static _ => new SemaphoreSlim(1, 1)) : null;
        if (gate != null)
        {
            await gate.WaitAsync(ct).ConfigureAwait(false);
        }
        try
        {
            if (file == null)
            {
                source.Position = offset;
                Require(source.Position == offset, "Invalid seek result.");
            }
            while (!bytes.IsEmpty)
            {
                ct.ThrowIfCancellationRequested();
                int read = file == null
                    ? await source.ReadAsync(bytes, ct).ConfigureAwait(false)
                    : await RandomAccess.ReadAsync(file.SafeFileHandle, bytes, offset, ct).ConfigureAwait(false);
                Require(read > 0 && read <= bytes.Length, "Truncated pack or invalid read count.");
                bytes = bytes[read..];
                offset = checked(offset + read);
            }
            ct.ThrowIfCancellationRequested();
        }
        finally
        {
            gate?.Release();
        }
    }

    internal static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }
}

internal readonly record struct PackTail(long PhysicalBytes, int FrameCount, long DirectoryOffset,
    int DirectoryBytes, int IndexBytes, uint MetadataCrc, bool HasZstd);

/// <summary>Independent backward parser. Never calls writer size planning or serialization.</summary>
internal static class PackReader
{
    internal static async Task<PackTail> DiscoverTailAsync(Stream source, PackLimits limits,
        CancellationToken ct = default) =>
        await ReadTailAsync(source, limits, new byte[104], ct).ConfigureAwait(false);

    private static async Task<PackTail> ReadTailAsync(Stream source, PackLimits limits,
        byte[] bytes, CancellationToken ct)
    {
        ArgumentNullException.ThrowIfNull(source);
        ArgumentNullException.ThrowIfNull(limits);
        limits.Validate();
        ct.ThrowIfCancellationRequested();
        if (!source.CanSeek || !source.CanRead)
        {
            throw new ArgumentException("Expected a readable seekable source.", nameof(source));
        }
        long physical = source.Length;
        PackIO.Require(physical >= 228, "Pack below minimum length.");
        if (physical > limits.MaxPhysicalBytes)
        {
            throw new PackLimitException("Physical pack limit exceeded.");
        }
        await PackIO.ReadAsync(source, physical - 104, bytes, ct).ConfigureAwait(false);
        PackIO.Require(source.Length == physical, "Source length changed.");
        return ParseTail(bytes, physical, limits);
    }

    private static PackTail ParseTail(ReadOnlySpan<byte> b, long physical, PackLimits limits)
    {
        ReadOnlySpan<byte> t = b[64..];
        PackIO.Require(t[..8].SequenceEqual("CSHPKTR1"u8) && b[..8].SequenceEqual("CSHPKFT1"u8), "Bad tail magic.");
        if (ReadUInt16LittleEndian(t[20..]) != 1)
        {
            throw new NotSupportedException("Unsupported trailer version.");
        }
        PackIO.Require(ReadUInt16LittleEndian(t[22..]) == 0 && ReadUInt32LittleEndian(t[36..]) == 0 &&
            ReadUInt32LittleEndian(t[16..]) == 64 && ReadUInt64LittleEndian(t[8..]) == (ulong)(physical - 104) &&
            ReadUInt64LittleEndian(t[24..]) == (ulong)physical, "Noncanonical trailer.");
        PackIO.Require(~RawPackCrc32C.Append(uint.MaxValue, b[..96], limits.AcceleratedCrc) ==
            ReadUInt32LittleEndian(t[32..]), "Tail checksum mismatch.");
        uint required = ReadUInt32LittleEndian(b[56..]);
        if (required > 1)
        {
            throw new NotSupportedException("Unknown required pack feature.");
        }

        uint count = ReadUInt32LittleEndian(b[8..]);
        long index = 60L * count;
        PackIO.Require(count != 0 && index <= physical - 168, "Impossible pack frame count.");
        if (count > Array.MaxLength || index > Array.MaxLength)
        {
            throw new NotSupportedException("Pack index exceeds array support.");
        }
        if (count > limits.MaxFrames || index > limits.MaxIndexBytes ||
            168 + index + 4L * count > limits.MaxMetadataBytes)
        {
            throw new PackLimitException("Pack index exceeds resource limits.");
        }

        long payload = physical - 168 - index;
        long directory = 64 + payload;
        long directoryBytes = 24L * count;
        PackIO.Require((ulong)payload <= (ulong)count * uint.MaxValue &&
            ReadUInt64LittleEndian(b[16..]) == (ulong)payload &&
            ReadUInt64LittleEndian(b[24..]) == (ulong)directory &&
            ReadUInt64LittleEndian(b[32..]) == (ulong)directoryBytes &&
            ReadUInt64LittleEndian(b[40..]) == (ulong)(directory + directoryBytes) &&
            ReadUInt64LittleEndian(b[48..]) == 36UL * count, "Noncanonical pack geometry.");
        if (payload > (long)count * limits.MaxStoredBytes)
        {
            throw new PackLimitException("Payload exceeds combined stored byte limits.");
        }
        return new(physical, (int)count, directory, (int)directoryBytes, (int)index,
            ReadUInt32LittleEndian(b[12..]), required == 1);
    }

    internal static Task<PackIndex> OpenIndexAsync(Stream source, PackLimits limits, CancellationToken ct = default) =>
        OpenAsync(source, limits, null, false, ct);

    internal static async Task<PackIndex> OpenAsync(Stream source, PackLimits limits, PackDescriptor? expected,
        bool prepareCopy, CancellationToken ct)
    {
        byte[] tailBytes = new byte[104];
        var tail = await ReadTailAsync(source, limits, tailBytes, ct).ConfigureAwait(false);
        if (prepareCopy && 168 + (long)tail.FrameCount * 96 > limits.MaxMetadataBytes)
        {
            throw new PackLimitException("Copy bindings exceed metadata budget.");
        }
        byte[] header = new byte[64];
        await PackIO.ReadAsync(source, 0, header, ct).ConfigureAwait(false);
        var (id, suite) = ParseHeader(header);
        if (expected is { } d && (id != d.PackId || suite != d.HashSuite ||
            tail.FrameCount != d.FrameCount || tail.PhysicalBytes != d.PhysicalBytes))
        {
            throw new PackDescriptorMismatchException();
        }

        byte[] index = new byte[tail.IndexBytes];
        await PackIO.ReadAsync(source, tail.DirectoryOffset, index, ct).ConfigureAwait(false);
        PackIO.Require(source.Length == tail.PhysicalBytes, "Source length changed.");
        uint crc = RawPackCrc32C.Append(uint.MaxValue, header, limits.AcceleratedCrc);
        PackIO.Require(~RawPackCrc32C.Append(crc, index, limits.AcceleratedCrc) == tail.MetadataCrc,
            "Metadata checksum mismatch.");
        return new PackIndex(source, limits, id, suite, header, index, tailBytes, tail, ct);
    }

    private static (PackId, HashSuiteId) ParseHeader(ReadOnlySpan<byte> b)
    {
        PackIO.Require(b[..8].SequenceEqual("CSHPACK1"u8), "Bad header magic.");
        if (ReadUInt16LittleEndian(b[8..]) != 1)
        {
            throw new NotSupportedException("Unsupported pack version.");
        }
        PackIO.Require(ReadUInt16LittleEndian(b[10..]) == 64 && ReadUInt16LittleEndian(b[14..]) == 0 &&
            !b[48..].ContainsAnyExcept((byte)0), "Noncanonical header.");
        var suite = ReadUInt16LittleEndian(b[12..]) switch
        {
            1 => HashSuiteIds.Blake3256V1,
            2 => HashSuiteIds.Sha256V1,
            _ => throw new NotSupportedException("Unsupported pack hash suite.")
        };
        return (new PackId(Hash256.FromBytes(b[16..48])), suite);
    }

    internal static Task<PackVerification> VerifyAsync(Stream source, PackLimits limits,
        PackDescriptor? expected = null, bool prepareCopy = false, CancellationToken ct = default) =>
        PackVerification.VerifyAsync(source, limits, expected, prepareCopy, ct);
}
