using System.Buffers.Binary;
using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;
using ZstdSharp.Unsafe;

namespace ChunkShift.Repository.CompressionLab;

// CSCLAB03: private lab-only encoding/granularity/dictionary pack format for REPO-COMP-001 A2.4d
// and REPO-COMP-002. Explicitly NOT Pack v1 and NOT a persisted production format.
internal static class A24dZstdEnvelope
{
    internal static void Validate(ReadOnlySpan<byte> frame, int raw, bool expectDictionary, int maxWindowLog)
    {
        Require(frame.Length >= 5 && BinaryPrimitives.ReadUInt32LittleEndian(frame) == 0xfd2fb528u, "Zstd magic.");
        int p = 4;
        byte d = frame[p++];
        Require((d & 0x18) == 0, "Zstd reserved bits.");
        int dictFlag = d & 3;
        if (expectDictionary)
        {
            Require(dictFlag != 0, "Expected dictionary ID in zstd frame.");
        }
        else
        {
            Require(dictFlag == 0, "Unexpected dictionary ID in dictionary-free zstd frame.");
        }

        bool single = (d & 32) != 0;
        ulong window = 0;
        if (!single)
        {
            Require(p < frame.Length, "Zstd window descriptor.");
            int wd = frame[p++];
            ulong basis = 1UL << (10 + (wd >> 3));
            window = basis + (basis >> 3) * (uint)(wd & 7);
        }

        int dictBytes = dictFlag switch { 0 => 0, 1 => 1, 2 => 2, _ => 4 };
        Require(dictBytes <= frame.Length - p, "Zstd dictionary ID extent.");
        p += dictBytes;

        int sizeFlag = d >> 6;
        int n = sizeFlag switch { 0 => single ? 1 : 0, 1 => 2, 2 => 4, _ => 8 };
        Require(n != 0 && n <= frame.Length - p, "Zstd content size.");
        ulong size = 0;
        for (int i = 0; i < n; i++)
        {
            size |= (ulong)frame[p++] << (8 * i);
        }

        if (n == 2)
        {
            size += 256;
        }

        ulong maxWindow = 1UL << maxWindowLog;
        Require(size == (ulong)raw && (single ? size : window) <= maxWindow, "Zstd content/window bound.");
        bool last;
        do
        {
            Require(frame.Length - p >= 3, "Zstd block header.");
            int h = frame[p] | (frame[p + 1] << 8) | (frame[p + 2] << 16);
            p += 3;
            last = (h & 1) != 0;
            int type = (h >> 1) & 3;
            int blockSize = h >> 3;
            Require(type != 3 && blockSize <= 131072, "Zstd block type/size.");
            int bytes = type == 1 ? 1 : blockSize;
            Require(bytes <= frame.Length - p, "Zstd block extent.");
            p += bytes;
        } while (!last);

        Require(frame.Length - p == ((d & 4) != 0 ? 4 : 0), "Zstd trailing or checksum extent.");
    }

    private static void Require(bool ok, string message)
    {
        if (!ok)
        {
            throw new InvalidDataException(message);
        }
    }
}

internal sealed record A24dWriteOptions(
    int GroupBoundBytes,
    int MaxChunksPerGroup, // 0 = byte-bounded only; 1/4/16 = chunk-count bounded
    int CompressionLevel,  // 1, 3, 6, 9
    int MinSavingsBps = 0, // 0 = strictly smaller; 500 = >=5% savings required to store compressed
    byte[]? DictionaryBytes = null,
    bool AcceleratedCrc = true);

internal sealed record A24dWriteSummary(
    long PhysicalBytes,
    long PayloadBytes,
    long MetadataBytes,
    int GroupCount,
    int RawGroupCount,
    int CompressedGroupCount,
    int ChunkCount,
    int RawTotalBytes,
    string DictionaryIdHex,
    int DictionaryBytes,
    string FileSha256);

internal static class A24dPackWriter
{
    internal const int HeaderBytes = 96;
    internal const int FooterAndSealBytes = 104; // 72 footer + 32 SHA-256 seal
    internal const int MaxChunkBytes = 262144;
    internal const int MaxGroupBoundBytes = 4 * 1024 * 1024;
    internal const int MaxChunks = 16384;
    internal const long MaxRawTotalBytes = 64L * 1024 * 1024;

    private sealed record Group(long Offset, int Stored, int Raw, int First, int Count, int Encoding, uint Crc);
    private sealed record Entry(string Key, int Group, int Offset, int Length);

    internal static string ComputeDictionaryIdHex(byte[]? dictionaryBytes) =>
        dictionaryBytes is { Length: > 0 }
            ? Convert.ToHexStringLower(SHA256.HashData(dictionaryBytes))
            : new string('0', 64);

    internal static A24dWriteSummary Write(
        string path,
        HashSuiteId suite,
        IReadOnlyList<A24dCorpusGenerator.ChunkRecord> chunks,
        A24dWriteOptions options)
    {
        if (options.GroupBoundBytes is < MaxChunkBytes or > MaxGroupBoundBytes)
        {
            throw new InvalidDataException("Group bound out of range.");
        }

        if (options.MaxChunksPerGroup is < 0 or > 64)
        {
            throw new InvalidDataException("MaxChunksPerGroup out of range.");
        }

        if (options.CompressionLevel is < 0 or > 19)
        {
            throw new InvalidDataException("Compression level out of range.");
        }

        if (options.MinSavingsBps is < 0 or >= 10000)
        {
            throw new InvalidDataException("MinSavingsBps out of range.");
        }

        if (chunks.Count is < 1 or > MaxChunks)
        {
            throw new InvalidDataException("Chunk count out of range.");
        }

        long rawSum = 0;
        foreach (var c in chunks)
        {
            if (c.Bytes.Length is < 1 or > MaxChunkBytes)
            {
                throw new InvalidDataException("Chunk byte length out of range.");
            }

            rawSum = checked(rawSum + c.Bytes.Length);
        }

        if (rawSum > MaxRawTotalBytes)
        {
            throw new InvalidDataException("Total raw bytes out of range.");
        }

        int suiteId = suite == HashSuiteIds.Blake3256V1 ? 1
            : suite == HashSuiteIds.Sha256V1 ? 2
            : throw new InvalidDataException("Unsupported suite.");

        bool hasDict = options.DictionaryBytes is { Length: > 0 };
        byte[] dictIdBytes = hasDict ? SHA256.HashData(options.DictionaryBytes!) : new byte[32];
        string dictIdHex = Convert.ToHexStringLower(dictIdBytes);

        var groups = new List<Group>();
        var entries = new List<Entry>(chunks.Count);
        using var stream = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
        using var output = new BinaryWriter(stream, System.Text.Encoding.UTF8, leaveOpen: true);
        using var compressor = options.CompressionLevel > 0 ? new Compressor(options.CompressionLevel) : null;
        if (compressor is not null && hasDict)
        {
            compressor.LoadDictionary(options.DictionaryBytes!);
        }

        output.Write(new byte[HeaderBytes]);
        byte[] rawBuf = new byte[options.GroupBoundBytes];
        int maxEncoded = compressor is null ? 0 : checked((int)Compressor.GetCompressBoundLong((ulong)options.GroupBoundBytes));
        byte[] encBuf = maxEncoded > 0 ? new byte[maxEncoded] : [];
        int used = 0, first = 0, count = 0;

        void Flush()
        {
            if (count == 0)
            {
                return;
            }

            ReadOnlySpan<byte> rawSpan = rawBuf.AsSpan(0, used);
            int encoding = 0;
            ReadOnlySpan<byte> stored = rawSpan;

            if (compressor is not null)
            {
                int compressedLen = compressor.Wrap(rawSpan, encBuf);
                // Guard: must be strictly smaller AND meet MinSavingsBps threshold.
                long requiredMax = options.MinSavingsBps == 0
                    ? used - 1L
                    : (long)used * (10000 - options.MinSavingsBps) / 10000;
                if (compressedLen > 0 && compressedLen <= requiredMax && compressedLen < used)
                {
                    encoding = hasDict ? 2 : 1;
                    stored = encBuf.AsSpan(0, compressedLen);
                }
            }

            uint crc = ~RawPackCrc32C.Append(uint.MaxValue, stored, options.AcceleratedCrc);
            groups.Add(new Group(stream.Position, stored.Length, used, first, count, encoding, crc));
            output.Write(stored);
            first += count;
            count = 0;
            used = 0;
        }

        var seenKeys = new HashSet<string>(StringComparer.Ordinal);
        foreach (var chunk in chunks)
        {
            bool atChunkLimit = options.MaxChunksPerGroup > 0 && count >= options.MaxChunksPerGroup;
            bool atByteLimit = chunk.Bytes.Length > options.GroupBoundBytes - used;
            if (count != 0 && (atChunkLimit || atByteLimit))
            {
                Flush();
            }

            if (!seenKeys.Add(chunk.KeyHex))
            {
                throw new InvalidDataException("Duplicate logical chunk key.");
            }

            entries.Add(new Entry(chunk.KeyHex, groups.Count, used, chunk.Bytes.Length));
            chunk.Bytes.CopyTo(rawBuf, used);
            used += chunk.Bytes.Length;
            count++;
        }

        Flush();

        long groupStart = stream.Position;
        foreach (Group g in groups)
        {
            output.Write(g.Offset);
            output.Write(g.Stored);
            output.Write(g.Raw);
            output.Write(g.First);
            output.Write(g.Count);
            output.Write(g.Encoding);
            output.Write(g.Crc);
        }

        long chunkStart = stream.Position;
        foreach (Entry e in entries)
        {
            output.Write(e.Group);
            output.Write(e.Offset);
            output.Write(e.Length);
            output.Write(new byte[20]);
        }

        long hashStart = stream.Position;
        foreach (var e in entries.Select((entry, ordinal) => (entry.Key, ordinal)).OrderBy(x => x.Key, StringComparer.Ordinal))
        {
            output.Write(Convert.FromHexString(e.Key));
            output.Write(e.ordinal);
        }

        long footer = stream.Position;
        long physical = checked(footer + FooterAndSealBytes);
        int rawTotal = checked((int)rawSum);
        output.Write("CSCLEND3"u8);
        output.Write(physical);
        output.Write(groupStart);
        output.Write(chunkStart);
        output.Write(hashStart);
        output.Write(groups.Count);
        output.Write(entries.Count);
        output.Write(rawTotal);
        output.Write(options.GroupBoundBytes);
        output.Write(new byte[16]);
        output.Flush();

        long sealAt = stream.Position;
        stream.Position = 0;
        output.Write("CSCLAB03"u8);
        output.Write(suiteId);
        output.Write(options.GroupBoundBytes);
        output.Write(options.MaxChunksPerGroup);
        output.Write(options.CompressionLevel);
        output.Write(groups.Count);
        output.Write(entries.Count);
        output.Write(rawTotal);
        output.Write(hasDict ? 1 : 0);
        output.Write(groupStart - HeaderBytes);
        output.Write(groupStart);
        output.Write(dictIdBytes);
        output.Write(new byte[8]);
        output.Flush();

        stream.Position = 0;
        byte[] seal = SHA256.HashData(stream);
        stream.Position = sealAt;
        output.Write(seal);
        output.Flush();
        if (stream.Length != physical)
        {
            throw new InvalidDataException("Writer extent mismatch.");
        }

        stream.Position = 0;
        string fileSha = Convert.ToHexStringLower(SHA256.HashData(stream));
        int rawGroups = groups.Count(g => g.Encoding == 0);
        long payloadBytes = groupStart - HeaderBytes;
        return new A24dWriteSummary(
            physical,
            payloadBytes,
            physical - payloadBytes,
            groups.Count,
            rawGroups,
            groups.Count - rawGroups,
            entries.Count,
            rawTotal,
            dictIdHex,
            options.DictionaryBytes?.Length ?? 0,
            fileSha);
    }
}

internal sealed class A24dPackReader : IDisposable
{
    internal sealed record GroupInfo(long Offset, int Stored, int Raw, int First, int Count, int Encoding, uint Crc);
    internal sealed record ChunkEntry(int Group, int Offset, int Length);
    internal sealed record ReadResult(byte[] Bytes, int FetchedBytes, int DecodedBytes, bool DecoderInvoked);

    private readonly Stream _source;
    private readonly HashSuiteId _suite;
    private readonly GroupInfo[] _groups;
    private readonly ChunkEntry[] _entries;
    private readonly string[] _keys;
    private readonly string[] _sortedKeys;
    private readonly int[] _sortedOrdinals;
    private readonly Decompressor _decoder;
    private readonly long _physical;
    private readonly int _groupBound;
    private readonly int _maxWindowLog;
    private readonly bool _acceleratedCrc;
    private readonly ReaderOperationProfile? _profile;
    private readonly byte[] _storedScratch;
    private readonly byte[] _rawScratch;
    private int _cachedGroup = -1;
    private bool _verified;

    internal long PhysicalBytes => _physical;
    internal long PayloadBytes { get; }
    internal long MetadataBytes => PhysicalBytes - PayloadBytes;
    internal int GroupCount => _groups.Length;
    internal int RawGroupCount => _groups.Count(g => g.Encoding == 0);
    internal int ChunkCount => _entries.Length;
    internal int RawTotalBytes { get; }
    internal int GroupBoundBytes => _groupBound;
    internal int MaxChunksPerGroup { get; }
    internal int CompressionLevel { get; }
    internal bool HasDictionary { get; }
    internal string DictionaryIdHex { get; }
    internal int PayloadScratchBytes => _storedScratch.Length + _rawScratch.Length;
    internal GroupInfo[] Groups => _groups;
    internal ChunkEntry[] Entries => _entries;
    internal string[] Keys => _keys;

    internal A24dPackReader(
        Stream source,
        HashSuiteId expectedSuite,
        byte[]? dictionaryBytes = null,
        bool acceleratedCrc = true,
        ReaderOperationProfile? profile = null)
    {
        Require(source.CanRead && source.CanSeek && source.Length is >= 301 and <= 80L * 1024 * 1024, "File extent.");
        _source = source;
        _suite = expectedSuite;
        _physical = source.Length;
        _acceleratedCrc = acceleratedCrc;
        _profile = profile;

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

        byte[] h = ReadAt(0, A24dPackWriter.HeaderBytes);
        Require(h.AsSpan(0, 8).SequenceEqual("CSCLAB03"u8), "Header magic.");
        int sid = I32(h, 8);
        _groupBound = I32(h, 12);
        MaxChunksPerGroup = I32(h, 16);
        CompressionLevel = I32(h, 20);
        int gcount = I32(h, 24);
        int ncount = I32(h, 28);
        RawTotalBytes = I32(h, 32);
        int flags = I32(h, 36);
        PayloadBytes = I64(h, 40);
        long gsHeader = I64(h, 48);
        byte[] dictIdBytes = h.AsSpan(56, 32).ToArray();
        DictionaryIdHex = Convert.ToHexStringLower(dictIdBytes);
        Require(Zero(h.AsSpan(88, 8)), "Header reserved.");

        Require((sid == 1 && expectedSuite == HashSuiteIds.Blake3256V1) ||
                (sid == 2 && expectedSuite == HashSuiteIds.Sha256V1), "Suite.");
        Require(_groupBound is >= A24dPackWriter.MaxChunkBytes and <= A24dPackWriter.MaxGroupBoundBytes, "Group bound.");
        Require(MaxChunksPerGroup is >= 0 and <= 64 && CompressionLevel is >= 0 and <= 19, "Header params.");
        Require(gcount is > 0 and <= A24dPackWriter.MaxChunks && ncount >= gcount && ncount <= A24dPackWriter.MaxChunks, "Counts.");
        Require(RawTotalBytes is > 0 && RawTotalBytes <= A24dPackWriter.MaxRawTotalBytes, "RawTotal.");
        Require(flags is 0 or 1, "Header flags.");
        HasDictionary = (flags & 1) != 0;
        if (HasDictionary)
        {
            Require(!Zero(dictIdBytes), "Missing dictionary ID in header.");
            Require(dictionaryBytes is { Length: > 0 }, "Dictionary required but not provided.");
            byte[] actualDictId = SHA256.HashData(dictionaryBytes!);
            Require(CryptographicOperations.FixedTimeEquals(actualDictId, dictIdBytes), "Dictionary identity mismatch.");
        }
        else
        {
            Require(Zero(dictIdBytes), "Non-zero dictionary ID without dictionary flag.");
        }

        long footer = _physical - A24dPackWriter.FooterAndSealBytes;
        long indexSize = 32L * gcount + 68L * ncount;
        Require(PayloadBytes > 0 && PayloadBytes <= RawTotalBytes && footer >= A24dPackWriter.HeaderBytes + indexSize &&
                PayloadBytes == footer - A24dPackWriter.HeaderBytes - indexSize, "Section geometry.");
        long gs = A24dPackWriter.HeaderBytes + PayloadBytes;
        long cs = gs + 32L * gcount;
        long hs = cs + 32L * ncount;
        Require(gsHeader == gs, "Header group table offset.");

        byte[] f = ReadAt(footer, 72);
        Require(f.AsSpan(0, 8).SequenceEqual("CSCLEND3"u8) &&
                I64(f, 8) == _physical &&
                I64(f, 16) == gs &&
                I64(f, 24) == cs &&
                I64(f, 32) == hs &&
                I32(f, 40) == gcount &&
                I32(f, 44) == ncount &&
                I32(f, 48) == RawTotalBytes &&
                I32(f, 52) == _groupBound &&
                Zero(f.AsSpan(56, 16)), "Footer geometry.");

        _groups = new GroupInfo[gcount];
        _entries = new ChunkEntry[ncount];
        _keys = new string[ncount];
        _sortedKeys = new string[ncount];
        _sortedOrdinals = new int[ncount];

        long next = A24dPackWriter.HeaderBytes;
        int first = 0, rawSeen = 0;
        int maxStoredCompressed = 0, maxGroupRaw = 0;
        for (int i = 0; i < gcount; i++)
        {
            byte[] b = ReadAt(gs + 32L * i, 32);
            long offset = I64(b, 0);
            int stored = I32(b, 8);
            int raw = I32(b, 12);
            int start = I32(b, 16);
            int count = I32(b, 20);
            int encoding = I32(b, 24);
            uint crc = BinaryPrimitives.ReadUInt32LittleEndian(b.AsSpan(28));

            bool validEncoding =
                (encoding == 0 && stored == raw) ||
                (encoding == 1 && !HasDictionary && stored < raw) ||
                (encoding == 2 && HasDictionary && stored < raw);
            Require(offset == next && stored > 0 && stored <= gs - next &&
                    raw > 0 && raw <= _groupBound && raw <= RawTotalBytes - rawSeen &&
                    start == first && count > 0 && count <= ncount - first &&
                    (MaxChunksPerGroup == 0 || count <= MaxChunksPerGroup) &&
                    validEncoding, "Group extent/encoding.");

            _groups[i] = new GroupInfo(offset, stored, raw, start, count, encoding, crc);
            if (encoding != 0 && stored > maxStoredCompressed)
            {
                maxStoredCompressed = stored;
            }

            if (raw > maxGroupRaw)
            {
                maxGroupRaw = raw;
            }

            int within = 0;
            for (int ordinal = first; ordinal < first + count; ordinal++)
            {
                byte[] e = ReadAt(cs + 32L * ordinal, 32);
                int length = I32(e, 8);
                Require(I32(e, 0) == i && I32(e, 4) == within &&
                        length > 0 && length <= A24dPackWriter.MaxChunkBytes &&
                        length <= raw - within && Zero(e.AsSpan(12, 20)), "Chunk extent.");
                _entries[ordinal] = new ChunkEntry(i, within, length);
                within += length;
            }

            Require(within == raw, "Group coverage.");
            first += count;
            rawSeen += raw;
            next += stored;
        }

        Require(next == gs && first == ncount && rawSeen == RawTotalBytes, "Payload coverage.");

        var seen = new bool[ncount];
        for (int i = 0; i < ncount; i++)
        {
            byte[] e = ReadAt(hs + 36L * i, 36);
            string key = Convert.ToHexStringLower(e.AsSpan(0, 32));
            int ordinal = I32(e, 32);
            Require(ordinal >= 0 && ordinal < ncount && !seen[ordinal] &&
                    (i == 0 || StringComparer.Ordinal.Compare(_sortedKeys[i - 1], key) < 0), "Hash index bijection.");
            seen[ordinal] = true;
            _sortedKeys[i] = key;
            _sortedOrdinals[i] = ordinal;
            _keys[ordinal] = key;
        }

        _storedScratch = maxStoredCompressed > 0 ? new byte[maxStoredCompressed] : [];
        _rawScratch = new byte[maxGroupRaw];
        _maxWindowLog = _groupBound <= 1048576 ? 20 : 22;
        _decoder = new Decompressor();
        _decoder.SetParameter(ZSTD_dParameter.ZSTD_d_windowLogMax, _maxWindowLog);
        if (HasDictionary)
        {
            _decoder.LoadDictionary(dictionaryBytes!);
        }
    }

    internal void VerifyAll()
    {
        _verified = false;
        _cachedGroup = -1;
        for (int i = 0; i < _groups.Length; i++)
        {
            GroupInfo g = _groups[i];
            Span<byte> decoded = _rawScratch.AsSpan(0, g.Raw);
            DecodeGroupInto(i, decoded);
            for (int j = g.First; j < g.First + g.Count; j++)
            {
                VerifyChunk(j, decoded);
            }
        }

        _verified = true;
    }

    internal void ClearCache() => _cachedGroup = -1;

    internal ReadResult Read(string key, int expectedLength, bool useCache)
    {
        long started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        Require(_verified && _source.Length == _physical, "Unverified or mutated source.");
        int index = Array.BinarySearch(_sortedKeys, key, StringComparer.Ordinal);
        Require(index >= 0, "Missing key.");
        int ordinal = _sortedOrdinals[index];
        ChunkEntry entry = _entries[ordinal];
        Require(entry.Length == expectedLength, "Expected chunk length.");
        _profile?.Record(ReaderOperationProfile.Stage.Lookup, started);

        GroupInfo g = _groups[entry.Group];
        // Fast direct-to-output path for single-chunk groups without caching (zero extra copy)
        if (!useCache && g.Count == 1)
        {
            long allocStart = _profile is null ? 0 : Stopwatch.GetTimestamp();
            byte[] result = new byte[entry.Length];
            _profile?.Record(ReaderOperationProfile.Stage.OutputAlloc, allocStart, entry.Length);
            DecodeGroupInto(entry.Group, result);
            VerifyChunk(ordinal, result);
            return new ReadResult(result, g.Stored, g.Raw, g.Encoding != 0);
        }

        bool hit = useCache && _cachedGroup == entry.Group;
        Span<byte> groupBuf = _rawScratch.AsSpan(0, g.Raw);
        if (!hit)
        {
            _cachedGroup = -1;
            DecodeGroupInto(entry.Group, groupBuf);
            if (useCache)
            {
                _cachedGroup = entry.Group;
            }
        }

        VerifyChunk(ordinal, groupBuf);
        long copyStart = _profile is null ? 0 : Stopwatch.GetTimestamp();
        byte[] output = groupBuf.Slice(entry.Offset, entry.Length).ToArray();
        _profile?.Record(ReaderOperationProfile.Stage.OutputCopy, copyStart, entry.Length);
        return new ReadResult(output, hit ? 0 : g.Stored, hit ? 0 : g.Raw, !hit && g.Encoding != 0);
    }

    internal byte[] ReadEncodedGroup(int groupIndex)
    {
        Require(_verified && _source.Length == _physical, "Unverified or mutated source.");
        GroupInfo g = _groups[groupIndex];
        byte[] body = ReadAt(g.Offset, g.Stored);
        Require(~RawPackCrc32C.Append(uint.MaxValue, body, _acceleratedCrc) == g.Crc, "Encoded group CRC.");
        return body;
    }

    private void DecodeGroupInto(int index, Span<byte> destination)
    {
        Require(_source.Length == _physical, "Source extent changed.");
        GroupInfo g = _groups[index];
        Require(destination.Length == g.Raw, "Decoded buffer extent.");
        Span<byte> body = g.Encoding == 0 ? destination : _storedScratch.AsSpan(0, g.Stored);
        long started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        _source.Position = g.Offset;
        _source.ReadExactly(body);
        _profile?.Record(ReaderOperationProfile.Stage.PayloadRead, started, g.Stored);

        started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        Require(~RawPackCrc32C.Append(uint.MaxValue, body, _acceleratedCrc) == g.Crc, "Stored CRC.");
        _profile?.Record(ReaderOperationProfile.Stage.StoredCrc, started, g.Stored);

        if (g.Encoding == 0)
        {
            return;
        }

        started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        A24dZstdEnvelope.Validate(body, g.Raw, g.Encoding == 2, _maxWindowLog);
        _profile?.Record(ReaderOperationProfile.Stage.ZstdEnvelope, started, g.Stored);

        try
        {
            started = _profile is null ? 0 : Stopwatch.GetTimestamp();
            int decoded = _decoder.Unwrap(body, destination);
            Require(decoded == g.Raw, "Decoded extent mismatch.");
            _profile?.Record(ReaderOperationProfile.Stage.ZstdDecode, started, g.Raw);
        }
        catch (ZstdException ex)
        {
            throw new InvalidDataException("Zstd decode error.", ex);
        }
    }

    private void VerifyChunk(int ordinal, ReadOnlySpan<byte> decodedGroup)
    {
        long started = _profile is null ? 0 : Stopwatch.GetTimestamp();
        ChunkEntry e = _entries[ordinal];
        using (var digest = new ChunkDigest(_suite))
        {
            digest.Append(decodedGroup.Slice(e.Offset, e.Length));
            Require(digest.Finish().Value.ToHexLower() == _keys[ordinal], "Logical ChunkId mismatch.");
        }

        _profile?.Record(ReaderOperationProfile.Stage.LogicalHash, started, e.Length);
    }

    private byte[] ReadAt(long offset, int count)
    {
        Require(offset >= 0 && count >= 0 && offset <= _physical && count <= _physical - offset, "Read extent.");
        _source.Position = offset;
        byte[] buf = new byte[count];
        _source.ReadExactly(buf);
        return buf;
    }

    private static bool Zero(ReadOnlySpan<byte> bytes)
    {
        foreach (byte b in bytes)
        {
            if (b != 0)
            {
                return false;
            }
        }

        return true;
    }

    private static int I32(byte[] b, int offset) => BinaryPrimitives.ReadInt32LittleEndian(b.AsSpan(offset));
    private static long I64(byte[] b, int offset) => BinaryPrimitives.ReadInt64LittleEndian(b.AsSpan(offset));

    private static void Require(bool ok, string message)
    {
        if (!ok)
        {
            throw new InvalidDataException(message);
        }
    }

    public void Dispose() => _decoder.Dispose();
}

// Copy-through vs decode+re-encode repacker for CSCLAB03 (measures encoded-frame mobility & dictionary dependency).
internal static class A24dRepacker
{
    internal sealed record RepackResult(
        long PhysicalBytes,
        long PayloadBytes,
        int GroupsCopied,
        long CopiedBytes,
        int GroupsRewritten,
        long RewriteDecodedBytes,
        long RewriteEncodedBytes,
        int RetainedChunks,
        long RetainedRawBytes,
        double ElapsedMs,
        double CpuMs,
        long AllocatedBytes,
        string OutputSha256);

    private sealed record GroupMeta(long Offset, int Stored, int Raw, int First, int Count, int Encoding, uint Crc);
    private sealed record EntryMeta(string Key, int Group, int Offset, int Length);

    internal static RepackResult Repack(
        string destinationPath,
        A24dPackReader source,
        HashSuiteId suite,
        HashSet<string> liveKeys,
        bool allowCopyThrough,
        int targetCompressionLevel,
        byte[]? destinationDictionaryBytes = null,
        bool acceleratedCrc = true)
    {
        bool destHasDict = destinationDictionaryBytes is { Length: > 0 };
        string destDictIdHex = A24dPackWriter.ComputeDictionaryIdHex(destinationDictionaryBytes);
        bool dictMatches = source.HasDictionary == destHasDict &&
            string.Equals(source.DictionaryIdHex, destDictIdHex, StringComparison.Ordinal);

        int suiteId = suite == HashSuiteIds.Blake3256V1 ? 1 : 2;
        using var proc = Process.GetCurrentProcess();
        proc.Refresh();
        long wallStart = Stopwatch.GetTimestamp();
        long cpuStart = proc.TotalProcessorTime.Ticks;
        long allocStart = GC.GetTotalAllocatedBytes(precise: true);

        using var compressor = targetCompressionLevel > 0 ? new Compressor(targetCompressionLevel) : null;
        if (compressor is not null && destHasDict)
        {
            compressor.LoadDictionary(destinationDictionaryBytes!);
        }

        byte[] rawBuf = new byte[source.GroupBoundBytes];
        int maxEnc = compressor is null ? 0 : checked((int)Compressor.GetCompressBoundLong((ulong)source.GroupBoundBytes));
        byte[] encBuf = maxEnc > 0 ? new byte[maxEnc] : [];

        var groups = new List<GroupMeta>();
        var entries = new List<EntryMeta>();
        int groupsCopied = 0, groupsRewritten = 0;
        long copiedBytes = 0, rewriteDecoded = 0, rewriteEncoded = 0, retainedRaw = 0;

        using var stream = new FileStream(destinationPath, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
        using var output = new BinaryWriter(stream, System.Text.Encoding.UTF8, leaveOpen: true);
        output.Write(new byte[A24dPackWriter.HeaderBytes]);

        for (int gIdx = 0; gIdx < source.GroupCount; gIdx++)
        {
            var g = source.Groups[gIdx];
            var liveInGroup = new List<int>(g.Count);
            for (int cIdx = g.First; cIdx < g.First + g.Count; cIdx++)
            {
                if (liveKeys.Contains(source.Keys[cIdx]))
                {
                    liveInGroup.Add(cIdx);
                }
            }

            if (liveInGroup.Count == 0)
            {
                continue;
            }

            // Copy-through is valid ONLY if:
            // 1. Caller requested copy-through;
            // 2. ALL chunks in the group are live (no dead bytes retained);
            // 3. Encoding is raw (0) OR dictionary identity matches destination (1/2).
            bool canCopy = allowCopyThrough && liveInGroup.Count == g.Count && (g.Encoding == 0 || dictMatches);
            int firstEntry = entries.Count;
            long groupOffset = stream.Position;

            if (canCopy)
            {
                byte[] encoded = source.ReadEncodedGroup(gIdx);
                output.Write(encoded);
                foreach (int cIdx in liveInGroup)
                {
                    var e = source.Entries[cIdx];
                    entries.Add(new EntryMeta(source.Keys[cIdx], groups.Count, e.Offset, e.Length));
                }

                groups.Add(new GroupMeta(groupOffset, encoded.Length, g.Raw, firstEntry, liveInGroup.Count, g.Encoding, g.Crc));
                groupsCopied++;
                copiedBytes += encoded.Length;
                retainedRaw += g.Raw;
            }
            else
            {
                source.ClearCache();
                int within = 0;
                foreach (int cIdx in liveInGroup)
                {
                    var e = source.Entries[cIdx];
                    var read = source.Read(source.Keys[cIdx], e.Length, useCache: true);
                    read.Bytes.CopyTo(rawBuf, within);
                    entries.Add(new EntryMeta(source.Keys[cIdx], groups.Count, within, e.Length));
                    within += e.Length;
                    rewriteDecoded += read.DecodedBytes;
                }

                ReadOnlySpan<byte> rawSpan = rawBuf.AsSpan(0, within);
                int encoding = 0;
                ReadOnlySpan<byte> stored = rawSpan;
                if (compressor is not null)
                {
                    int compLen = compressor.Wrap(rawSpan, encBuf);
                    if (compLen > 0 && compLen < within)
                    {
                        encoding = destHasDict ? 2 : 1;
                        stored = encBuf.AsSpan(0, compLen);
                    }
                }

                uint crc = ~RawPackCrc32C.Append(uint.MaxValue, stored, acceleratedCrc);
                output.Write(stored);
                groups.Add(new GroupMeta(groupOffset, stored.Length, within, firstEntry, liveInGroup.Count, encoding, crc));
                groupsRewritten++;
                rewriteEncoded += stored.Length;
                retainedRaw += within;
            }
        }

        long groupStart = stream.Position;
        long payloadBytes = groupStart - A24dPackWriter.HeaderBytes;
        foreach (var g in groups)
        {
            output.Write(g.Offset);
            output.Write(g.Stored);
            output.Write(g.Raw);
            output.Write(g.First);
            output.Write(g.Count);
            output.Write(g.Encoding);
            output.Write(g.Crc);
        }

        long chunkStart = stream.Position;
        foreach (var e in entries)
        {
            output.Write(e.Group);
            output.Write(e.Offset);
            output.Write(e.Length);
            output.Write(new byte[20]);
        }

        long hashStart = stream.Position;
        foreach (var e in entries.Select((entry, ordinal) => (entry.Key, ordinal)).OrderBy(x => x.Key, StringComparer.Ordinal))
        {
            output.Write(Convert.FromHexString(e.Key));
            output.Write(e.ordinal);
        }

        long footer = stream.Position;
        long physical = checked(footer + A24dPackWriter.FooterAndSealBytes);
        output.Write("CSCLEND3"u8);
        output.Write(physical);
        output.Write(groupStart);
        output.Write(chunkStart);
        output.Write(hashStart);
        output.Write(groups.Count);
        output.Write(entries.Count);
        output.Write(checked((int)retainedRaw));
        output.Write(source.GroupBoundBytes);
        output.Write(new byte[16]);
        output.Flush();

        long sealAt = stream.Position;
        byte[] destDictIdBytes = destHasDict ? Convert.FromHexString(destDictIdHex) : new byte[32];
        stream.Position = 0;
        output.Write("CSCLAB03"u8);
        output.Write(suiteId);
        output.Write(source.GroupBoundBytes);
        output.Write(source.MaxChunksPerGroup);
        output.Write(targetCompressionLevel);
        output.Write(groups.Count);
        output.Write(entries.Count);
        output.Write(checked((int)retainedRaw));
        output.Write(destHasDict ? 1 : 0);
        output.Write(payloadBytes);
        output.Write(groupStart);
        output.Write(destDictIdBytes);
        output.Write(new byte[8]);
        output.Flush();

        stream.Position = 0;
        byte[] seal = SHA256.HashData(stream);
        stream.Position = sealAt;
        output.Write(seal);
        output.Flush();

        proc.Refresh();
        double elapsedMs = (Stopwatch.GetTimestamp() - wallStart) * 1000.0 / Stopwatch.Frequency;
        double cpuMs = (proc.TotalProcessorTime.Ticks - cpuStart) / 10000.0;
        long allocBytes = GC.GetTotalAllocatedBytes(precise: true) - allocStart;

        stream.Position = 0;
        string sha = Convert.ToHexStringLower(SHA256.HashData(stream));
        return new RepackResult(
            physical,
            payloadBytes,
            groupsCopied,
            copiedBytes,
            groupsRewritten,
            rewriteDecoded,
            rewriteEncoded,
            entries.Count,
            retainedRaw,
            elapsedMs,
            cpuMs,
            allocBytes,
            sha);
    }
}
