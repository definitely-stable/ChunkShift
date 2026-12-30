namespace ChunkShift.Repository.Packs;

/// <summary>Borrowed until append completes. The owner must keep stored bytes stable.</summary>
internal readonly struct PackInput
{
    internal ChunkObjectKey Key { get; }
    internal int RawLength { get; }
    internal int StoredLength => Stored.Length;
    internal PackEncoding Encoding { get; }
    internal ReadOnlyMemory<byte> Stored { get; }

    private PackInput(ChunkObjectKey key, int rawLength, PackEncoding encoding, ReadOnlyMemory<byte> stored)
    {
        Key = key;
        RawLength = rawLength;
        Encoding = encoding;
        Stored = stored;
    }

    internal static PackInput Raw(ReadOnlyMemory<byte> raw, ChunkObjectKey key, PackLimits limits)
    {
        PackLimits.CheckLength(raw.Length, limits.MaxRawBytes);
        PackLimits.CheckLength(raw.Length, limits.MaxStoredBytes);
        VerifyKey(key, raw.Span);
        return new(key, raw.Length, PackEncoding.Raw, raw);
    }

    internal static void VerifyKey(ChunkObjectKey key, ReadOnlySpan<byte> raw)
    {
        using var digest = new ChunkDigest(key.HashSuite);
        digest.Append(raw);
        if (!key.ChunkId.Value.FixedTimeEquals(digest.Finish().Value))
        {
            throw new InvalidDataException("Logical chunk digest mismatch.");
        }
    }
}
