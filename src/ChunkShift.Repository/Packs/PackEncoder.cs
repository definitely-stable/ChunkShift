using ZstdSharp;
using ZstdSharp.Unsafe;

namespace ChunkShift.Repository.Packs;

/// <summary>One serial encoder, reused across rotations. Level zero selects Raw.</summary>
internal sealed class PackEncoder : IDisposable
{
    private readonly PackLimits _limits;
    private readonly int _minimumSavingsBps;
    private readonly Compressor? _compressor;
    private byte[] _candidate = [];
    private bool _disposed;

    internal long Generation { get; private set; }
    internal int Attempts { get; private set; }
    internal int ScratchBytes => _candidate.Length;

    internal PackEncoder(PackLimits limits, int level = 0, int minimumSavingsBps = 500)
    {
        limits.Validate();
        if (level is not (0 or 1 or 3))
        {
            throw new ArgumentOutOfRangeException(nameof(level));
        }
        ArgumentOutOfRangeException.ThrowIfNegative(minimumSavingsBps);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(minimumSavingsBps, 10_000);
        _limits = limits;
        _minimumSavingsBps = minimumSavingsBps;
        if (level != 0)
        {
            _compressor = new Compressor(level);
            _compressor.SetParameter(ZSTD_cParameter.ZSTD_c_windowLog, 20);
        }
    }

    internal PackInput Prepare(ReadOnlyMemory<byte> raw, ChunkObjectKey key)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        return PackInput.Encode(this, key, raw, _limits);
    }

    internal ReadOnlyMemory<byte> TryCompress(ReadOnlySpan<byte> raw)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        Generation = checked(Generation + 1);
        if (_compressor == null || raw.IsEmpty ||
            Math.Min(raw.Length, PackLayout.WindowBytes) > _limits.MaxWindowBytes)
        {
            return default;
        }

        // Charge the complete frame including fixed per-entry metadata.
        // The pack-wide 168 bytes are common to both representations.
        // Zstd can need more destination space than the eventual frame.
        // Limiting its scratch to the physical allowance loses exact fits.
        int max = Math.Min(_limits.MaxCandidateBytes, Array.MaxLength);
        int capacity = (int)Math.Min((ulong)max, Compressor.GetCompressBoundLong((ulong)raw.Length));
        if (capacity == 0)
        {
            return default;
        }
        PackLimits.Grow(ref _candidate, capacity, max);
        Attempts++;
        _limits.Activity?.Encode();
        if (!_compressor.TryWrap(raw, _candidate.AsSpan(0, capacity), out int written) ||
            written >= raw.Length || written > _limits.MaxStoredBytes ||
            written > _limits.MaxPhysicalBytes - PackLayout.MinimumPackBytes ||
            (raw.Length - (long)written) * 10_000 < (raw.Length + (long)PackLayout.IndexStride) * _minimumSavingsBps)
        {
            return default;
        }

        var stored = _candidate.AsMemory(0, written);
        _ = PackDecoder.ReadHeader(stored.Span, raw.Length, _limits.MaxWindowBytes, out _);
        return stored;
    }

    public void Dispose()
    {
        if (!_disposed)
        {
            _disposed = true;
            _compressor?.Dispose();
            _candidate = [];
        }
    }
}

/// <summary>Borrowed until append completes. The owner must keep stored bytes stable.</summary>
internal readonly struct PackInput
{
    private readonly PackEncoder? _encoder;
    private readonly long _generation;
    private readonly ReadOnlyMemory<byte> _stored;
    internal ChunkObjectKey Key { get; }
    internal int RawLength { get; }
    internal int StoredLength => _stored.Length;
    internal PackEncoding Encoding { get; }
    internal ReadOnlyMemory<byte> Stored => _encoder != null && _encoder.Generation != _generation
        ? throw new InvalidOperationException("Compression buffer has been reused.") : _stored;

    private PackInput(ChunkObjectKey key, int rawLength, PackEncoding encoding, ReadOnlyMemory<byte> stored,
        PackEncoder? encoder = null)
    {
        Key = key;
        RawLength = rawLength;
        Encoding = encoding;
        _stored = stored;
        _encoder = encoder;
        _generation = encoder?.Generation ?? 0;
    }

    internal static PackInput Raw(ReadOnlyMemory<byte> raw, ChunkObjectKey key, PackLimits limits)
    {
        limits.CheckRaw(key, raw.Length);
        PackLimits.CheckLength(raw.Length, limits.MaxStoredBytes);
        VerifyKey(key, raw.Span);
        return new(key, raw.Length, PackEncoding.Raw, raw);
    }

    internal static PackInput Encode(PackEncoder encoder, ChunkObjectKey key, ReadOnlyMemory<byte> raw, PackLimits limits)
    {
        limits.CheckRaw(key, raw.Length);
        VerifyKey(key, raw.Span);
        var compressed = encoder.TryCompress(raw.Span);
        if (!compressed.IsEmpty)
        {
            return new(key, raw.Length, PackEncoding.ZstdSingleChunk, compressed, encoder);
        }
        PackLimits.CheckLength(raw.Length, limits.MaxStoredBytes);
        return new(key, raw.Length, PackEncoding.Raw, raw);
    }

    /// <summary>Import a supplied independent zstd representation with full verification.</summary>
    internal static PackInput ImportZstd(ChunkObjectKey key, int rawLength, ReadOnlyMemory<byte> stored,
        uint expectedCrc, PackLimits limits)
    {
        limits.Validate();
        limits.CheckRaw(key, rawLength);
        PackLimits.CheckLength(stored.Length, limits.MaxStoredBytes);
        PackIO.Require(~RawPackCrc32C.Append(uint.MaxValue, stored.Span, limits.AcceleratedCrc) == expectedCrc,
            "Imported frame checksum mismatch.");
        using var decoder = new PackDecoder(limits);
        decoder.Verify(new(key, 0, 0, rawLength, stored.Length, expectedCrc, PackEncoding.ZstdSingleChunk),
            stored.Span, new byte[rawLength]);
        return new(key, rawLength, PackEncoding.ZstdSingleChunk, stored);
    }

    internal static PackInput Transfer(PackVerification verified, int ordinal, ReadOnlyMemory<byte> bytes)
    {
        var frame = verified.Index.At(ordinal);
        verified.CheckBinding(frame, bytes.Span);
        return new(frame.Key, frame.RawLength, frame.Encoding, bytes);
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
