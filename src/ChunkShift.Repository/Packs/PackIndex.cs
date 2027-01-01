using System.Security.Cryptography;
using ChunkShift.Primitives;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Packs.PackIO;

namespace ChunkShift.Repository.Packs;

/// <summary>
/// Structural snapshot bound to one caller-owned stream. The inverse map
/// stores sorted row + 1, so zero also detects missing/repeated ordinals.
/// </summary>
internal sealed class PackIndex
{
    private readonly Stream _source;
    private readonly PackLimits _limits;
    private readonly byte[] _header;
    private readonly byte[] _index;
    private readonly byte[] _tailBytes;
    private readonly int[] _inverse;
    private readonly PackTail _tail;
    private readonly int _maxStored;
    private readonly int _maxOutput;

    internal PackId PackId { get; }
    internal HashSuiteId HashSuite { get; }
    internal int FrameCount => _tail.FrameCount;
    internal long PhysicalBytes => _tail.PhysicalBytes;
    internal long DirectoryOffset => _tail.DirectoryOffset;
    internal int MaximumStoredLength => _maxStored;
    internal long DecodedBytes { get; }
    internal long MetadataBytes => 168 + (long)_index.Length + 4L * FrameCount;

    internal PackIndex(Stream source, PackLimits limits, PackId id, HashSuiteId suite, byte[] header,
        byte[] index, byte[] tailBytes, PackTail tail, CancellationToken ct)
    {
        _source = source;
        _limits = limits;
        PackId = id;
        HashSuite = suite;
        _header = header;
        _index = index;
        _tailBytes = tailBytes;
        _tail = tail;
        _inverse = new int[FrameCount];

        long cursor = 64;
        bool compressed = false;
        for (int i = 0; i < FrameCount; i++)
        {
            ct.ThrowIfCancellationRequested();
            var row = DirectoryEntry(i);
            uint raw = ReadUInt32LittleEndian(row[8..]);
            uint stored = ReadUInt32LittleEndian(row[12..]);
            Require(ReadUInt64LittleEndian(row) == (ulong)cursor &&
                cursor <= DirectoryOffset && stored <= DirectoryOffset - cursor, "Invalid payload range.");
            PackLimits.CheckLength(raw, limits.MaxRawBytes);
            PackLimits.CheckLength(stored, limits.MaxStoredBytes);
            if (raw > limits.MaxDecodedBytes - DecodedBytes)
            {
                throw new PackLimitException("Decoded pack work exceeds limit.");
            }
            ushort encoding = ReadUInt16LittleEndian(row[20..]);
            if (encoding > 1 || ReadUInt16LittleEndian(row[22..]) != 0)
            {
                throw new NotSupportedException("Unsupported frame encoding or flags.");
            }
            if (encoding == 0)
            {
                Require(raw == stored, "Raw length mismatch.");
            }
            else
            {
                Require(stored != 0, "Empty zstd representation.");
                compressed = true;
                _maxOutput = Math.Max(_maxOutput, (int)raw);
            }
            DecodedBytes += raw;
            _maxStored = Math.Max(_maxStored, (int)stored);
            cursor += stored;

            var entry = HashEntry(i);
            Require(i == 0 || HashEntry(i - 1)[..32].SequenceCompareTo(entry[..32]) < 0,
                "Unsorted or repeated ChunkId.");
            uint ordinal = ReadUInt32LittleEndian(entry[32..]);
            Require(ordinal < FrameCount && _inverse[ordinal] == 0, "Invalid hash index ordinal.");
            _inverse[ordinal] = i + 1;
        }
        Require(cursor == DirectoryOffset && compressed == tail.HasZstd, "Payload coverage or required feature mismatch.");
        ct.ThrowIfCancellationRequested();
    }

    private ReadOnlySpan<byte> DirectoryEntry(int ordinal) => _index.AsSpan(ordinal * 24, 24);
    private ReadOnlySpan<byte> HashEntry(int row) => _index.AsSpan(_tail.DirectoryBytes + row * 36, 36);

    internal PackLocation At(int ordinal)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(ordinal);
        ArgumentOutOfRangeException.ThrowIfGreaterThanOrEqual(ordinal, FrameCount);
        var id = new ChunkId(Hash256.FromBytes(HashEntry(_inverse[ordinal] - 1)[..32]));
        return Location(ordinal, new ChunkObjectKey(HashSuite, id));
    }

    private PackLocation Location(int ordinal, ChunkObjectKey key)
    {
        var row = DirectoryEntry(ordinal);
        // The constructor validated every conversion and extent in these private bytes.
        return new(key, ordinal, (long)ReadUInt64LittleEndian(row), (int)ReadUInt32LittleEndian(row[8..]),
            (int)ReadUInt32LittleEndian(row[12..]), ReadUInt32LittleEndian(row[16..]),
            (PackEncoding)ReadUInt16LittleEndian(row[20..]));
    }

    internal bool TryLocate(ChunkObjectKey key, out PackLocation location)
    {
        location = default;
        if (key.HashSuite != HashSuite)
        {
            return false;
        }
        Span<byte> digest = stackalloc byte[32];
        key.ChunkId.Value.CopyTo(digest);
        int start = 0, end = FrameCount;
        while (start < end)
        {
            int mid = start + (end - start) / 2;
            var entry = HashEntry(mid);
            int order = entry[..32].SequenceCompareTo(digest);
            if (order == 0)
            {
                location = Location((int)ReadUInt32LittleEndian(entry[32..]), key);
                return true;
            }
            if (order < 0)
            {
                start = mid + 1;
            }
            else
            {
                end = mid;
            }
        }
        return false;
    }

    internal async ValueTask<byte[]> ReadVerifiedFrameAsync(ChunkObjectKey key, int? expectedLength = null,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        if (!TryLocate(key, out var frame))
        {
            throw new KeyNotFoundException("Logical object is absent from this pack.");
        }
        Require(!expectedLength.HasValue || expectedLength == frame.RawLength, "Unexpected logical length.");
        PackLimits.CheckLength(frame.RawLength, _limits.MaxMaterializedBytes);
        byte[] stored = new byte[frame.StoredLength];
        await ReadStoredAsync(frame, stored, ct).ConfigureAwait(false);
        byte[] raw = frame.Encoding == PackEncoding.Raw ? stored : new byte[frame.RawLength];
        using var decoder = new PackDecoder(_limits);
        decoder.Verify(frame, stored, raw);
        ct.ThrowIfCancellationRequested();
        return raw;
    }

    internal async ValueTask ReadStoredAsync(PackLocation frame, Memory<byte> stored, CancellationToken ct)
    {
        Require(stored.Length == frame.StoredLength, "Incorrect stored interval.");
        await ReadRangeAsync(frame.Offset, stored, ct).ConfigureAwait(false);
        VerifyCrc(frame, stored.Span);
    }

    private async ValueTask ReadRangeAsync(long offset, Memory<byte> stored, CancellationToken ct)
    {
        Require(_source.Length == PhysicalBytes, "Pack length changed.");
        await PackIO.ReadAsync(_source, offset, stored, ct).ConfigureAwait(false);
        Require(_source.Length == PhysicalBytes, "Pack length changed.");
    }

    private void VerifyCrc(PackLocation frame, ReadOnlySpan<byte> stored)
    {
        Require(~RawPackCrc32C.Append(uint.MaxValue, stored, _limits.AcceleratedCrc) == frame.Crc32C,
            "Physical frame checksum mismatch.");
    }

    internal async Task<PackDigest> HashPayloadAsync(byte[] buffer, int batchBytes,
        Hash256[]? bindings, CancellationToken ct)
    {
        using var physical = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        physical.AppendData(_header);
        byte[] output = new byte[_maxOutput];
        using var decoder = new PackDecoder(_limits);
        for (int i = 0; i < FrameCount;)
        {
            // Directory extents were validated as contiguous at open. Always
            // consume the first frame, even when empty or larger than a batch.
            var first = DirectoryEntry(i);
            long offset = (long)ReadUInt64LittleEndian(first);
            int length = (int)ReadUInt32LittleEndian(first[12..]);
            int end = i + 1;
            while (end < FrameCount && length < batchBytes)
            {
                ct.ThrowIfCancellationRequested();
                int next = (int)ReadUInt32LittleEndian(DirectoryEntry(end)[12..]);
                if (next > batchBytes - length) break;
                length += next;
                ++end;
            }
            await ReadRangeAsync(offset, buffer.AsMemory(0, length), ct).ConfigureAwait(false);
            int start = 0;
            for (; i < end; ++i)
            {
                ct.ThrowIfCancellationRequested();
                var frame = At(i);
                var stored = buffer.AsSpan(start, frame.StoredLength);
                VerifyCrc(frame, stored);
                decoder.Verify(frame, stored, frame.Encoding == PackEncoding.Raw
                    ? default : output.AsSpan(0, frame.RawLength));
                if (bindings != null)
                {
                    bindings[i] = PackVerification.Fingerprint(stored);
                }
                start += frame.StoredLength;
            }
            physical.AppendData(buffer.AsSpan(0, length));
        }
        physical.AppendData(_index);
        physical.AppendData(_tailBytes);
        var digest = new PackDigest(Hash256.FromBytes(physical.GetHashAndReset()));
        ct.ThrowIfCancellationRequested();
        return digest;
    }
}
