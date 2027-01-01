using System.Buffers;
using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Indexes.IndexWire;

namespace ChunkShift.Repository.Catalogs;

internal readonly record struct GenerationId(Hash256 Value);
internal readonly record struct RepositoryHead(GenerationId Id, long Sequence);

/// <summary>Root is retained truth. IndexSpace and Catalog identify a replaceable projection.</summary>
internal sealed record CatalogGeneration(RepositoryHead Head, GenerationId? Parent,
    RootId Root, Hash256 IndexSpace, CatalogId Catalog)
{
    internal const int ImageBytes = 160 + Footer;
    private static readonly SearchValues<char> NameChars = SearchValues.Create("abcdefghijklmnopqrstuvwxyz0123456789-");
    private static ReadOnlySpan<byte> GenerationMagic => "CSREPG01"u8;
    private static ReadOnlySpan<byte> RefMagic => "CSREF001"u8;

    internal static byte[] Encode(RepositoryHead? parent, RootId root, Hash256 space, CatalogId catalog)
    {
        if (parent is { Sequence: < 1 or long.MaxValue })
            throw new IndexLimitException("Invalid or exhausted publication sequence.");
        var data = HeaderFor(GenerationMagic, 160, (parent?.Sequence ?? 0) + 1);
        if (parent is { } p)
        {
            data[12] = 1;
            p.Id.Value.CopyTo(data.AsSpan(32));
        }
        root.Value.CopyTo(data.AsSpan(64));
        catalog.Value.CopyTo(data.AsSpan(96));
        space.CopyTo(data.AsSpan(128));
        Seal(data);
        return data;
    }

    internal static CatalogGeneration Open(Stream file, GenerationId id)
    {
        Span<byte> bytes = stackalloc byte[ImageBytes];
        long sequence = Read(file, bytes, GenerationMagic, id.Value);
        ushort flags = ReadUInt16LittleEndian(bytes[12..]);
        if (flags != (sequence == 1 ? 0 : 1) || flags == 0 && bytes[32..64].ContainsAnyExcept((byte)0))
            throw new InvalidDataException("Invalid generation predecessor.");
        GenerationId? parent = flags == 0 ? null : new GenerationId(Hash(bytes[32..]));
        if (parent == id) throw new InvalidDataException("Self-referential generation.");
        return new(new(id, sequence), parent, new(Hash(bytes[64..])), Hash(bytes[128..]), new(Hash(bytes[96..])));
    }

    internal static void CheckName(string name)
    {
        if (string.IsNullOrEmpty(name) || name.Length > 48 || name[0] is < 'a' or > 'z' ||
            name.AsSpan().ContainsAnyExcept(NameChars))
            throw new ArgumentException("Expected a lowercase ASCII ref name.", nameof(name));
    }

    internal static byte[] EncodeRef(string name, RepositoryHead head)
    {
        CheckName(name);
        var data = HeaderFor(RefMagic, 96, head.Sequence);
        SHA256.HashData(Encoding.ASCII.GetBytes(name), data.AsSpan(32, 32));
        head.Id.Value.CopyTo(data.AsSpan(64));
        Seal(data);
        return data;
    }

    internal static RepositoryHead ReadRef(Stream file, string name)
    {
        CheckName(name);
        Span<byte> bytes = stackalloc byte[96 + Footer];
        long sequence = Read(file, bytes, RefMagic, null);
        if (ReadUInt16LittleEndian(bytes[12..]) != 0 ||
            !bytes[32..64].SequenceEqual(SHA256.HashData(Encoding.ASCII.GetBytes(name))))
            throw new InvalidDataException("Ref name or flags mismatch.");
        return new(new(Hash(bytes[64..])), sequence);
    }

    private static byte[] HeaderFor(ReadOnlySpan<byte> magic, ushort size, long sequence)
    {
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(sequence);
        byte[] bytes = new byte[size + Footer];
        magic.CopyTo(bytes);
        WriteUInt16LittleEndian(bytes.AsSpan(8), 1);
        WriteUInt16LittleEndian(bytes.AsSpan(10), size);
        WriteInt64LittleEndian(bytes.AsSpan(16), sequence);
        return bytes;
    }

    private static long Read(Stream file, Span<byte> bytes, ReadOnlySpan<byte> magic, Hash256? expected)
    {
        if (!file.CanRead || !file.CanSeek) throw new ArgumentException("Expected a readable seekable file.", nameof(file));
        file.Position = 0;
        if (file.Length != bytes.Length) throw new InvalidDataException("Invalid generation or ref length.");
        file.ReadExactly(bytes);
        if (file.Length != bytes.Length || file.Position != bytes.Length)
            throw new InvalidDataException("Unstable generation or ref.");
        CheckDigest(bytes, expected ?? Hash(bytes[^Footer..]));
        if (!bytes[..8].SequenceEqual(magic) || ReadUInt16LittleEndian(bytes[10..]) != bytes.Length - Footer ||
            ReadUInt16LittleEndian(bytes[14..]) != 0 || ReadUInt64LittleEndian(bytes[24..]) != 0)
            throw new InvalidDataException("Invalid generation or ref header.");
        if (ReadUInt16LittleEndian(bytes[8..]) != 1)
            throw new NotSupportedException("Unsupported generation or ref version.");
        long sequence = Position(bytes[16..]);
        if (sequence == 0) throw new InvalidDataException("Invalid publication sequence.");
        return sequence;
    }
}
