using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.Indexes;

/// <summary>Both artifacts are addressed by SHA-256 over a typed, canonical prefix.</summary>
internal static class IndexWire
{
    internal const int Header = 64;
    internal const int Footer = 32;
    internal const int PackBytes = 76;
    internal const int SlotBytes = 112;
    internal static ReadOnlySpan<byte> SegmentMagic => "CSGIDX01"u8;
    internal static ReadOnlySpan<byte> CatalogMagic => "CSIGEN01"u8;

    internal static long SegmentBytes(int keys, int extras, int packs) =>
        Header + 62L * keys + 34L * extras + (long)PackBytes * packs + Footer;

    internal static HashSuiteId Suite(ushort code) => code switch
    {
        1 => HashSuiteIds.Blake3256V1,
        2 => HashSuiteIds.Sha256V1,
        _ => throw new NotSupportedException("Unsupported index hash suite.")
    };

    internal static Hash256 Hash(ReadOnlySpan<byte> bytes) => Hash256.FromBytes(bytes[..32]);

    internal static int Count(ReadOnlySpan<byte> field)
    {
        uint value = ReadUInt32LittleEndian(field);
        if (value > int.MaxValue) throw new IndexLimitException("Index value exceeds Int32.");
        return (int)value;
    }

    internal static long Position(ReadOnlySpan<byte> field)
    {
        ulong value = ReadUInt64LittleEndian(field);
        if (value > long.MaxValue) throw new IndexLimitException("Index position exceeds Int64.");
        return (long)value;
    }

    internal static void Prefix(Span<byte> header, ReadOnlySpan<byte> magic)
    {
        header[..Header].Clear();
        magic.CopyTo(header);
        WriteUInt16LittleEndian(header[8..], 1);
        WriteUInt16LittleEndian(header[10..], Header);
    }

    internal static void CheckHeader(ReadOnlySpan<byte> bytes, ReadOnlySpan<byte> magic)
    {
        if (!bytes[..8].SequenceEqual(magic) || ReadUInt16LittleEndian(bytes[10..]) != Header)
            throw new InvalidDataException("Invalid index object header.");
        if (ReadUInt16LittleEndian(bytes[8..]) != 1)
            throw new NotSupportedException("Unsupported index version.");
    }

    internal static void PackRow(Span<byte> row, PackDescriptor pack)
    {
        pack.PackId.Value.CopyTo(row);
        pack.PackDigest.Value.CopyTo(row[32..]);
        WriteUInt64LittleEndian(row[64..], checked((ulong)pack.PhysicalBytes));
        WriteUInt32LittleEndian(row[72..], checked((uint)pack.FrameCount));
    }

    internal static PackDescriptor Pack(ReadOnlySpan<byte> row, HashSuiteId suite) =>
        new(new(Hash(row)), new(Hash(row[32..])), suite, Position(row[64..]), Count(row[72..]));

    internal static Hash256 Seal(Span<byte> data)
    {
        SHA256.HashData(data[..^Footer], data[^Footer..]);
        return Hash(data[^Footer..]);
    }

    internal static void CheckDigest(ReadOnlySpan<byte> data, Hash256 expected)
    {
        Span<byte> actual = stackalloc byte[Footer];
        SHA256.HashData(data[..^Footer], actual);
        if (!Hash(data[^Footer..]).FixedTimeEquals(expected) || !Hash(actual).FixedTimeEquals(expected))
            throw new InvalidDataException("Index content does not match the pinned identity.");
    }

    internal static void ReadHeader(Stream source, Span<byte> header, long limit, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (!source.CanRead || !source.CanSeek)
            throw new ArgumentException("Expected a readable seekable source.", nameof(source));
        if (source.Length < Header + Footer) throw new InvalidDataException("Truncated index object.");
        if (source.Length > limit) throw new IndexLimitException("Index object exceeds its byte limit.");
        source.Position = 0;
        ReadExactly(source, header, ct);
    }

    // Only after checking all dimensions against the physical length and
    // policy. Keep private bytes rather than exposing a mutable backing file.
    internal static byte[] ReadBody(Stream source, ReadOnlySpan<byte> header, long bytes, Hash256 expected,
        byte[]? buffer, CancellationToken ct, IndexReadMetrics? metrics = null)
    {
        if (source.Length != bytes || source.Position != Header)
            throw new InvalidDataException("Index object length mismatch.");
        // An exclusively owned window can be larger than this object.
        // Never read, authenticate or interpret its unused suffix.
        int length = checked((int)bytes);
        byte[] storage = buffer ?? GC.AllocateUninitializedArray<byte>(length);
        var image = storage.AsSpan(0, length);
        header.CopyTo(image);
        ReadExactly(source, image[Header..], ct);
        if (source.Length != bytes || source.Position != bytes) throw new InvalidDataException("Unstable index object.");
        long start = metrics == null ? 0 : Stopwatch.GetTimestamp();
        CheckDigest(image, expected);
        if (metrics != null)
        {
            metrics.HashTicks += Stopwatch.GetTimestamp() - start;
            metrics.ImageBytes += length;
        }
        ct.ThrowIfCancellationRequested();
        return storage;
    }

    private static void ReadExactly(Stream stream, Span<byte> remaining, CancellationToken ct)
    {
        while (!remaining.IsEmpty)
        {
            ct.ThrowIfCancellationRequested();
            var buffer = remaining[..Math.Min(remaining.Length, 128 * 1024)];
            int n = stream.Read(buffer);
            if (n <= 0 || n > buffer.Length) throw new InvalidDataException("Invalid index read.");
            remaining = remaining[n..];
        }
    }
}
