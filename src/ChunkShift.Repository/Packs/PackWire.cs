using ChunkShift.Primitives;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Packs.PackLayout;

namespace ChunkShift.Repository.Packs;

/// <summary>Serialization of the fixed sections, in forward write order.</summary>
internal static class PackWire
{
    internal static void Header(Span<byte> bytes, HashSuiteId suite, PackId id)
    {
        bytes.Clear();
        "CSHPACK1"u8.CopyTo(bytes);
        WriteUInt16LittleEndian(bytes[8..], 1);
        WriteUInt16LittleEndian(bytes[10..], HeaderBytes);
        WriteUInt16LittleEndian(bytes[12..], SuiteCode(suite));
        id.Value.CopyTo(bytes[16..48]);
    }

    internal static void Directory(Span<byte> bytes, in PackRow row)
    {
        WriteUInt64LittleEndian(bytes, checked((ulong)row.Offset));
        WriteUInt32LittleEndian(bytes[8..], checked((uint)row.RawLength));
        WriteUInt32LittleEndian(bytes[12..], checked((uint)row.StoredLength));
        WriteUInt32LittleEndian(bytes[16..], row.Crc32C);
        WriteUInt16LittleEndian(bytes[20..], (ushort)row.Encoding);
        WriteUInt16LittleEndian(bytes[22..], 0);
    }

    internal static void HashEntry(Span<byte> bytes, in PackRow row)
    {
        row.Id.Value.CopyTo(bytes);
        WriteUInt32LittleEndian(bytes[32..], checked((uint)row.Ordinal));
    }

    internal static void Tail(Span<byte> bytes, PackLayoutSize size, int count,
        uint metadataCrc, bool hasZstd, bool accelerated)
    {
        bytes.Clear();
        "CSHPKFT1"u8.CopyTo(bytes);
        WriteUInt32LittleEndian(bytes[8..], checked((uint)count));
        WriteUInt32LittleEndian(bytes[12..], metadataCrc);
        WriteUInt64LittleEndian(bytes[16..], checked((ulong)(size.DirectoryOffset - HeaderBytes)));
        WriteUInt64LittleEndian(bytes[24..], checked((ulong)size.DirectoryOffset));
        WriteUInt64LittleEndian(bytes[32..], checked((ulong)(size.HashIndexOffset - size.DirectoryOffset)));
        WriteUInt64LittleEndian(bytes[40..], checked((ulong)size.HashIndexOffset));
        WriteUInt64LittleEndian(bytes[48..], checked((ulong)(size.FooterOffset - size.HashIndexOffset)));
        WriteUInt32LittleEndian(bytes[56..], hasZstd ? 1u : 0u);

        Span<byte> trailer = bytes[FooterBytes..];
        "CSHPKTR1"u8.CopyTo(trailer);
        WriteUInt64LittleEndian(trailer[8..], checked((ulong)size.FooterOffset));
        WriteUInt32LittleEndian(trailer[16..], FooterBytes);
        WriteUInt16LittleEndian(trailer[20..], 1);
        WriteUInt64LittleEndian(trailer[24..], checked((ulong)size.PhysicalBytes));
        uint crc = ~RawPackCrc32C.Append(uint.MaxValue, bytes[..(FooterBytes + 32)], accelerated);
        WriteUInt32LittleEndian(trailer[32..], crc);
    }
}

internal readonly record struct PackRow(
    ChunkId Id, long Offset, int Ordinal, int RawLength, int StoredLength, uint Crc32C, PackEncoding Encoding)
{
    internal static int Compare(PackRow left, PackRow right)
    {
        Span<byte> a = stackalloc byte[32];
        Span<byte> b = stackalloc byte[32];
        left.Id.Value.CopyTo(a);
        right.Id.Value.CopyTo(b);
        return a.SequenceCompareTo(b);
    }

    internal PackLocation Location(HashSuiteId suite) =>
        new(new ChunkObjectKey(suite, Id), Ordinal, Offset, RawLength, StoredLength, Crc32C, Encoding);
}
