using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

// Qualification is separate from movement. The expected full-image digest
// must come from the caller's fixture inventory, not from the in-file seal.
// The caller exclusively owns a stable, seekable stream; no publication lease.
internal sealed class CopyThroughSource
{
    internal sealed record Chunk(string Key, int Offset, int Length);
    internal sealed record Group(long Offset, int Stored, int Raw, int Encoding, uint Crc,
        string EncodedSha256, IReadOnlyList<Chunk> Chunks);

    private readonly Stream _stream;
    private readonly long _physical;
    internal HashSuiteId Suite { get; }
    internal int Bound { get; }
    internal string ImageSha256 { get; }
    internal IReadOnlyList<Group> Groups { get; }

    internal CopyThroughSource(Stream stream, HashSuiteId suite, string expectedImageSha256)
    {
        Require(stream.CanRead && stream.CanSeek && stream.Length is >= 269 and <= 40L * 1048576,
            "Source extent.");
        _stream = stream;
        _physical = stream.Length;
        Suite = suite;
        ImageSha256 = expectedImageSha256;
        CheckImage();
        using (var verified = new IndexedLabPackReader(stream, suite))
            verified.VerifyAll();
        byte[] h = ReadAt(0, 64);
        Bound = I32(h, 12);
        int count = I32(h, 16), chunks = I32(h, 20);
        long gs = I64(h, 40), cs = gs + count * 32L, hs = cs + chunks * 32L;
        var keys = new string[chunks];
        for (int i = 0; i < chunks; i++)
        {
            byte[] e = ReadAt(hs + 36L * i, 36);
            keys[I32(e, 32)] = Convert.ToHexStringLower(e.AsSpan(0, 32));
        }
        var groups = new Group[count];
        for (int i = 0; i < count; i++)
        {
            byte[] g = ReadAt(gs + 32L * i, 32);
            long offset = I64(g, 0);
            int stored = I32(g, 8), raw = I32(g, 12), first = I32(g, 16), n = I32(g, 20);
            var members = new Chunk[n];
            for (int j = 0; j < n; j++)
            {
                byte[] e = ReadAt(cs + 32L * (first + j), 32);
                members[j] = new Chunk(keys[first + j], I32(e, 4), I32(e, 8));
            }
            byte[] body = ReadAt(offset, stored);
            uint crc = BinaryPrimitives.ReadUInt32LittleEndian(g.AsSpan(28));
            Require(~RawPackCrc32C.Append(uint.MaxValue, body) == crc, "Qualification CRC.");
            groups[i] = new Group(offset, stored, raw, I32(g, 24), crc,
                Convert.ToHexStringLower(SHA256.HashData(body)), Array.AsReadOnly(members));
        }
        Groups = Array.AsReadOnly(groups);
        CheckImage();
    }

    private void CheckImage()
    {
        Require(_stream.Length == _physical, "Source extent changed.");
        _stream.Position = 0;
        Require(Convert.ToHexStringLower(SHA256.HashData(_stream)) == ImageSha256,
            "Expected source image digest mismatch.");
    }

    // Only encoded bytes are read here. No decompressor or compressor exists
    // in the movement path. A stale or corrupted selected extent fails closed.
    internal byte[] ReadEncoded(int ordinal)
    {
        Require(ordinal >= 0 && ordinal < Groups.Count && _stream.Length == _physical, "Source extent/ordinal.");
        Group group = Groups[ordinal];
        byte[] bytes = ReadAt(group.Offset, group.Stored);
        Require(~RawPackCrc32C.Append(uint.MaxValue, bytes) == group.Crc &&
            Convert.ToHexStringLower(SHA256.HashData(bytes)) == group.EncodedSha256, "Encoded bytes changed.");
        return bytes;
    }

    private byte[] ReadAt(long offset, int count)
    {
        Require(offset >= 0 && count >= 0 && offset <= _physical && count <= _physical - offset, "Read extent.");
        _stream.Position = offset;
        byte[] data = new byte[count];
        _stream.ReadExactly(data);
        return data;
    }

    private static int I32(byte[] b, int p) => BinaryPrimitives.ReadInt32LittleEndian(b.AsSpan(p));
    private static long I64(byte[] b, int p) => BinaryPrimitives.ReadInt64LittleEndian(b.AsSpan(p));
    internal static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidDataException(message);
    }
}
