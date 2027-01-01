using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.Catalogs;

// The planner and executor consume the same ordered partial-pack selections.
// The digest is bound while sorting and checked again before publication.
internal sealed class OrdinalPlan(string path) : IDisposable
{
    private readonly FileStream _file = new(path, FileMode.CreateNew, FileAccess.ReadWrite,
        FileShare.None, 65536, FileOptions.DeleteOnClose | FileOptions.SequentialScan);
    private readonly IncrementalHash _hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);

    internal long Length => _file.Length;

    internal void Write(int ordinal, long budget)
    {
        if (_file.Position > budget - sizeof(int))
            throw new IndexLimitException("Ordinal plan exceeds the temporary byte limit.");
        Span<byte> row = stackalloc byte[sizeof(int)];
        BinaryPrimitives.WriteInt32LittleEndian(row, ordinal);
        _file.Write(row);
        _hash.AppendData(row);
    }

    internal Hash256 Rewind()
    {
        _file.Position = 0;
        return Hash256.FromBytes(_hash.GetHashAndReset());
    }

    internal int Read()
    {
        Span<byte> row = stackalloc byte[sizeof(int)];
        _file.ReadExactly(row);
        _hash.AppendData(row);
        return BinaryPrimitives.ReadInt32LittleEndian(row);
    }

    internal void Finish(Hash256 digest)
    {
        if (_file.Position != _file.Length || !Hash256.FromBytes(_hash.GetHashAndReset()).FixedTimeEquals(digest))
            throw new InvalidDataException("Ordinal plan changed during execution.");
        _file.SetLength(0);
    }

    public void Dispose()
    {
        _hash.Dispose();
        _file.Dispose();
    }
}
