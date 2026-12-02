using System.Buffers.Binary;
using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;
using ZstdSharp.Unsafe;

namespace ChunkShift.Repository.CompressionLab;

// Independent parser: no writer offsets/records used. Owns only a decoder,
// not the stable caller-owned stream. Full verification precedes lookup.
internal sealed class IndexedLabPackReader : IDisposable
{
    private sealed record Group(long Offset, int Stored, int Raw, int First, int Count, int Encoding, uint Crc);
    private sealed record Entry(int Group, int Offset, int Length);
    internal sealed record ReadResult(byte[] Bytes, int Fetched, int Decoded);
    private readonly Stream _source;
    private readonly HashSuiteId _suite;
    private readonly Group[] _groups;
    private readonly Entry[] _entries;
    private readonly string[] _keys;
    private readonly string[] _sorted;
    private readonly int[] _ordinals;
    private readonly Decompressor _decoder;
    private readonly long _physical;
    private readonly ReaderOperationProfile? _profile;
    private readonly bool _acceleratedCrc;
    private readonly byte[]? _storedScratch;
    private readonly byte[]? _rawScratch;
    internal int PayloadScratchBytes => (_storedScratch?.Length ?? 0) + (_rawScratch?.Length ?? 0);
    private int _cached = -1;
    private byte[]? _cache;
    private bool _verified;

    internal long PhysicalBytes => _physical;
    internal long PayloadBytes { get; }
    internal long MetadataBytes => PhysicalBytes - PayloadBytes;
    internal int GroupCount => _groups.Length;
    internal int RawGroupCount => _groups.Count(g => g.Encoding == 0);
    internal int ChunkCount => _entries.Length;
    internal int RawBytes { get; }

    internal IndexedLabPackReader(Stream source, HashSuiteId expectedSuite, bool reuseSingleChunkBuffers = false, ReaderOperationProfile? profile = null, bool acceleratedCrc = false)
    {
        Require(source.CanRead && source.CanSeek && source.Length is >= 269 and <= 40L * 1048576, "File extent.");
        Require(profile is null || reuseSingleChunkBuffers, "Profiling requires B1.");
        _profile = profile;
        Require(!acceleratedCrc || reuseSingleChunkBuffers, "Accelerated CRC requires B1.");
        _acceleratedCrc = acceleratedCrc;
        _source = source;
        _suite = expectedSuite;
        _physical = source.Length;
        long sealAt = _physical - 32;
        using (var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256))
        {
            source.Position = 0;
            byte[] window = new byte[65536];
            long remaining = sealAt;
            while (remaining > 0)
            {
                int n = (int)Math.Min(window.Length, remaining);
                source.ReadExactly(window.AsSpan(0, n));
                hash.AppendData(window.AsSpan(0, n));
                remaining -= n;
            }
            byte[] seal = new byte[32];
            source.ReadExactly(seal);
            Require(CryptographicOperations.FixedTimeEquals(hash.GetHashAndReset(), seal), "File seal.");
        }

        byte[] h = ReadAt(0, 64);
        Require(h.AsSpan(0, 8).SequenceEqual("CSCLAB02"u8), "Header magic.");
        int sid = I32(h, 8), bound = I32(h, 12), gcount = I32(h, 16), ncount = I32(h, 20);
        Require((sid == 1 && expectedSuite == HashSuiteIds.Blake3256V1) ||
            (sid == 2 && expectedSuite == HashSuiteIds.Sha256V1), "Suite.");
        RawBytes = I32(h, 24);
        Require(bound is 262144 or 1048576 && gcount is > 0 and <= 8192 &&
            ncount >= gcount && ncount <= 8192 && RawBytes is > 0 and <= 32 * 1048576 &&
            I32(h, 28) == 0 && Zero(h.AsSpan(48)), "Header bounds.");
        PayloadBytes = I64(h, 32);
        long footer = _physical - 104;
        long indexSize = 32L * gcount + 68L * ncount;
        Require(PayloadBytes > 0 && PayloadBytes <= RawBytes && footer >= 64 + indexSize &&
            PayloadBytes == footer - 64 - indexSize, "Section geometry.");
        long gs = 64 + PayloadBytes, cs = gs + 32L * gcount, hs = cs + 32L * ncount;
        Require(I64(h, 40) == gs, "Header index offset.");
        byte[] f = ReadAt(footer, 72);
        Require(f.AsSpan(0, 8).SequenceEqual("CSCLEND2"u8) && I64(f, 8) == _physical &&
            I64(f, 16) == gs && I64(f, 24) == cs && I64(f, 32) == hs &&
            I32(f, 40) == gcount && I32(f, 44) == ncount && I32(f, 48) == RawBytes &&
            I32(f, 52) == bound && Zero(f.AsSpan(56)), "Footer geometry.");

        _groups = new Group[gcount];
        _entries = new Entry[ncount];
        _keys = new string[ncount];
        _sorted = new string[ncount];
        _ordinals = new int[ncount];
        long next = 64;
        int first = 0, rawSeen = 0;
        for (int i = 0; i < gcount; i++)
        {
            byte[] b = ReadAt(gs + 32L * i, 32);
            long offset = I64(b, 0);
            int stored = I32(b, 8), raw = I32(b, 12), start = I32(b, 16), count = I32(b, 20), encoding = I32(b, 24);
            Require(offset == next && stored > 0 && stored <= gs - next && raw > 0 && raw <= bound &&
                raw <= RawBytes - rawSeen && start == first && count > 0 && count <= ncount - first &&
                ((encoding == 0 && stored == raw) || (encoding == 1 && stored < raw)), "Group extent.");
            _groups[i] = new Group(offset, stored, raw, start, count, encoding,
                BinaryPrimitives.ReadUInt32LittleEndian(b.AsSpan(28)));
            int within = 0;
            for (int ordinal = first; ordinal < first + count; ordinal++)
            {
                byte[] e = ReadAt(cs + 32L * ordinal, 32);
                int length = I32(e, 8);
                Require(I32(e, 0) == i && I32(e, 4) == within && length > 0 && length <= 262144 &&
                    length <= raw - within && Zero(e.AsSpan(12)), "Chunk extent.");
                _entries[ordinal] = new Entry(i, within, length);
                within += length;
            }
            Require(within == raw, "Group coverage.");
            first += count;
            rawSeen += raw;
            next += stored;
        }
        Require(next == gs && first == ncount && rawSeen == RawBytes, "Payload coverage.");
        var seen = new bool[ncount];
        for (int i = 0; i < ncount; i++)
        {
            byte[] e = ReadAt(hs + 36L * i, 36);
            string key = Convert.ToHexStringLower(e.AsSpan(0, 32));
            int ordinal = I32(e, 32);
            Require(ordinal >= 0 && ordinal < ncount && !seen[ordinal] &&
                (i == 0 || StringComparer.Ordinal.Compare(_sorted[i - 1], key) < 0), "Hash index ordering/bijection.");
            seen[ordinal] = true;
            _sorted[i] = key;
            _ordinals[i] = ordinal;
            _keys[ordinal] = key;
        }
        if (reuseSingleChunkBuffers)
        {
            Require(gcount == ncount && _groups.All(g => g.Count == 1 && g.Raw <= 262144),
                "Reusable workspace requires independent chunks.");
            _storedScratch = new byte[_groups.Where(g => g.Encoding == 1).Select(g => g.Stored).DefaultIfEmpty(0).Max()];
            _rawScratch = new byte[_groups.Max(g => g.Raw)];
            Require(PayloadScratchBytes <= 524288, "Payload workspace cap.");
        }
        _decoder = new Decompressor();
        _decoder.SetParameter(ZSTD_dParameter.ZSTD_d_windowLogMax, 20);
    }

    internal void VerifyAll()
    {
        _verified = false;
        _cache = null;
        _cached = -1;
        for (int i = 0; i < _groups.Length; i++)
        {
            Group group = _groups[i];
            if (_rawScratch is null)
            {
                byte[] decoded = Decode(i);
                for (int j = group.First; j < group.First + group.Count; j++)
                    VerifyChunk(j, decoded);
            }
            else
            {
                Span<byte> decoded = _rawScratch.AsSpan(0, group.Raw);
                DecodeInto(i, decoded);
                VerifyChunk(group.First, decoded);
            }
        }
        _verified = true;
    }

    internal ReadResult Read(string key, int expectedLength, bool useCache)
    {
        long started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        Require(_verified && _source.Length == _physical, "Unverified or changed source.");
        int index = Array.BinarySearch(_sorted, key, StringComparer.Ordinal);
        Require(index >= 0, "Missing key.");
        int ordinal = _ordinals[index];
        Entry entry = _entries[ordinal];
        Require(entry.Length == expectedLength, "Expected chunk length.");
        _profile?.Record(ReaderOperationProfile.Stage.Lookup, started);
        if (_rawScratch is not null)
            return ReadReusable(ordinal, useCache);
        bool hit = useCache && _cached == entry.Group && _cache is not null;
        byte[] decoded = hit ? _cache! : Decode(entry.Group);
        VerifyChunk(ordinal, decoded);
        if (useCache)
        {
            _cached = entry.Group;
            _cache = decoded;
        }
        Group group = _groups[entry.Group];
        return new ReadResult(decoded.AsSpan(entry.Offset, entry.Length).ToArray(),
            hit ? 0 : group.Stored, hit ? 0 : group.Raw);
    }

    // The opt-in C1 lane owns two bounded payload arrays. A no-cache
    // read decodes directly into its caller-owned result and leaves an
    // existing cached group intact. Cached bytes never escape the reader.
    private ReadResult ReadReusable(int ordinal, bool useCache)
    {
        Entry entry = _entries[ordinal];
        Group group = _groups[entry.Group];
        Require(entry.Offset == 0 && entry.Length == group.Raw && group.Count == 1, "C1 extent.");
        if (!useCache)
        {
            long started = _profile is null ? 0 : Stopwatch.GetTimestamp();
            byte[] result = new byte[entry.Length];
            _profile?.Record(ReaderOperationProfile.Stage.OutputAlloc, started, entry.Length);
            DecodeInto(entry.Group, result);
            VerifyChunk(ordinal, result);
            return new ReadResult(result, group.Stored, group.Raw);
        }

        bool hit = _cached == entry.Group && _cache is not null;
        Span<byte> buffer = _rawScratch!.AsSpan(0, group.Raw);
        if (!hit)
        {
            // A failed decode must never leave the old cache ordinal
            // pointing to a partly overwritten buffer.
            ClearCache();
            DecodeInto(entry.Group, buffer);
            VerifyChunk(ordinal, buffer);
            _cache = _rawScratch;
            _cached = entry.Group;
        }
        else
            VerifyChunk(ordinal, buffer);
        long copyStart = _profile is null ? 0 : Stopwatch.GetTimestamp();
        byte[] copy = buffer.ToArray();
        _profile?.Record(ReaderOperationProfile.Stage.OutputCopy, copyStart, entry.Length);
        return new ReadResult(copy, hit ? 0 : group.Stored, hit ? 0 : group.Raw);
    }

    private void DecodeInto(int index, Span<byte> destination)
    {
        Require(_source.Length == _physical, "Source extent changed.");
        Group g = _groups[index];
        Require(destination.Length == g.Raw, "Decoded extent.");
        Span<byte> body = g.Encoding == 0 ? destination : _storedScratch!.AsSpan(0, g.Stored);
        long started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        _source.Position = g.Offset;
        _source.ReadExactly(body);
        _profile?.Record(ReaderOperationProfile.Stage.PayloadRead, started, g.Stored);
        started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        Require(~RawPackCrc32C.Append(uint.MaxValue, body, _acceleratedCrc) == g.Crc, "Stored CRC.");
        _profile?.Record(ReaderOperationProfile.Stage.StoredCrc, started, g.Stored);
        if (g.Encoding == 0) return;
        started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        LabZstdEnvelope.Validate(body, g.Raw);
        _profile?.Record(ReaderOperationProfile.Stage.ZstdEnvelope, started, g.Stored);
        try
        {
            started = _profile is null ? 0 : Stopwatch.GetTimestamp();
            Require(_decoder.Unwrap(body, destination) == g.Raw, "Decoded extent.");
            _profile?.Record(ReaderOperationProfile.Stage.ZstdDecode, started, g.Raw);
        }
        catch (ZstdException ex)
        {
            throw new InvalidDataException("Zstd decode.", ex);
        }
    }

    internal void ClearCache()
    {
        _cache = null;
        _cached = -1;
    }

    private byte[] Decode(int index)
    {
        Require(_source.Length == _physical, "Source extent changed.");
        Group g = _groups[index];
        byte[] body = ReadAt(g.Offset, g.Stored);
        Require(~RawPackCrc32C.Append(uint.MaxValue, body, _acceleratedCrc) == g.Crc, "Stored CRC.");
        if (g.Encoding == 0) return body;
        LabZstdEnvelope.Validate(body, g.Raw);
        byte[] result = new byte[g.Raw];
        try
        {
            Require(_decoder.Unwrap(body, result) == g.Raw, "Decoded extent.");
        }
        catch (ZstdException ex)
        {
            throw new InvalidDataException("Zstd decode.", ex);
        }
        return result;
    }

    private void VerifyChunk(int ordinal, ReadOnlySpan<byte> decoded)
    {
        long started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        Entry e = _entries[ordinal];
        using (var digest = new ChunkDigest(_suite))
        {
            digest.Append(decoded.Slice(e.Offset, e.Length));
            Require(digest.Finish().Value.ToHexLower() == _keys[ordinal], "Logical key.");
        }
        _profile?.Record(ReaderOperationProfile.Stage.LogicalHash, started, e.Length);
    }

    private byte[] ReadAt(long offset, int count)
    {
        Require(offset >= 0 && count >= 0 && offset <= _physical && count <= _physical - offset, "Read extent.");
        _source.Position = offset;
        byte[] result = new byte[count];
        _source.ReadExactly(result);
        return result;
    }

    private static bool Zero(ReadOnlySpan<byte> bytes)
    {
        foreach (byte b in bytes) if (b != 0) return false;
        return true;
    }
    private static int I32(byte[] b, int offset) => BinaryPrimitives.ReadInt32LittleEndian(b.AsSpan(offset));
    private static long I64(byte[] b, int offset) => BinaryPrimitives.ReadInt64LittleEndian(b.AsSpan(offset));
    private static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidDataException(message);
    }

    public void Dispose() => _decoder.Dispose();
}
