using System.Buffers.Binary;
using ChunkShift.Hashing;
using ChunkShift.Primitives;

namespace ChunkShift.Manifest;

/// <summary>
/// A single-consumer session on a caller-owned seekable CSM. The validated
/// BIDX and per-block digests belong only to this particular verification.
/// </summary>
internal sealed class CsmRangeIndex
{
    private const int MaximumRecordSize = CsmFormat.SectionHeaderSize + CsmFormat.CblkPrefixSize +
        (int)CsmFormat.MaximumChunksPerBlock * (CsmFormat.HashSize + sizeof(uint)) + sizeof(uint);

    private readonly RangeSource _source;
    private readonly long _origin;
    private readonly IReadOnlyList<CsmStreamReaderCore.BlockIndexEntry> _entries;
    private readonly ulong _cend;
    private readonly IReadOnlyList<Hash256> _digests;
    private byte[] _block = [];
    private int _busy;

    private CsmRangeIndex(RangeSource source, long origin, ManifestInfo manifest,
        CsmStreamReaderCore reader)
    {
        _source = source;
        _origin = origin;
        Manifest = manifest;
        (_entries, _cend, _digests) = reader.VerifiedIndex;
        CheckExtent();
    }

    internal ManifestInfo Manifest { get; }

    // One verification, amortized across requests. No successful receipt can
    // be constructed from a caller's assertion, a trailer or a bare ManifestId.
    // A valid non-indexed CSM is rewound for ReadForwardAsync.
    internal static async Task<(ManifestVerificationResult Verification, CsmRangeIndex? Index)>
        PrepareAsync(Stream manifest, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(manifest);
        cancellationToken.ThrowIfCancellationRequested();
        if (!manifest.CanSeek)
            throw new ArgumentException("Use forward planning for a nonseekable CSM.", nameof(manifest));

        long origin = manifest.Position;
        if (origin < 0 || origin > manifest.Length)
            throw new InvalidDataException("Invalid CSM stream position.");

        var source = new RangeSource(manifest);
        using var reader = await CsmStreamReaderCore.OpenAsync(source, cancellationToken)
            .ConfigureAwait(false);
        reader.CaptureRangeDigests();
        var batch = new CsmChunkEntry[256];
        while (await reader.ReadAsync(batch, cancellationToken).ConfigureAwait(false) != 0)
            cancellationToken.ThrowIfCancellationRequested();

        cancellationToken.ThrowIfCancellationRequested();
        var result = ManifestResultMapper.ToVerificationResult(reader.Result);
        if (!result.IsValid) return (result, null);
        if (!result.Manifest.HasBlockIndex)
        {
            manifest.Position = origin;
            return (result, null);
        }

        return (result, new CsmRangeIndex(source, origin, result.Manifest, reader));
    }

    // A successful return reports only the CBLKs decoded for this request.
    // It does not reverify untouched bytes. Discard partial output on failure.
    internal async Task<int> ReadAsync(long start, long length, CsmSliceHandler accept,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(accept);
        var range = new CsmRanges.Window(start, length);
        range.CheckBounds(Manifest.ContentLength);
        cancellationToken.ThrowIfCancellationRequested();
        if (Interlocked.Exchange(ref _busy, 1) != 0)
            throw new InvalidOperationException("Concurrent range requests require separate sessions.");
        try
        {
            CheckExtent();
            if (range.Covered) return 0;
            int first = FindBlock((ulong)start);
            int next = first;
            while (!range.Covered && next < _entries.Count)
            {
                cancellationToken.ThrowIfCancellationRequested();
                await ReadBlockAsync(next, cancellationToken).ConfigureAwait(false);
                await EmitAsync(next, range, accept, cancellationToken).ConfigureAwait(false);
                next++;
            }

            cancellationToken.ThrowIfCancellationRequested();
            CheckExtent();
            range.CheckCoverage();
            return next - first;
        }
        finally
        {
            Volatile.Write(ref _busy, 0);
        }
    }

    private void CheckExtent()
    {
        if (_source.Length != checked(_origin + Manifest.PhysicalLength))
            throw new InvalidDataException("The CSM extent changed after verification.");
    }

    private int FindBlock(ulong position)
    {
        int lo = 0, hi = _entries.Count;
        while (lo < hi)
        {
            int mid = lo + ((hi - lo) >> 1);
            if (_entries[mid].FirstContentOffset <= position) lo = mid + 1;
            else hi = mid;
        }

        if (lo == 0) throw new InvalidDataException("BIDX does not cover the requested byte.");
        return lo - 1;
    }

    private async Task ReadBlockAsync(int index, CancellationToken cancellationToken)
    {
        ulong offset = _entries[index].CblkSectionFileOffset;
        ulong end = index + 1 < _entries.Count ? _entries[index + 1].CblkSectionFileOffset : _cend;
        int size = checked((int)(end - offset));
        if (size > MaximumRecordSize) throw new InvalidDataException("Oversized CBLK.");
        if (_block.Length < size)
            _block = new byte[size <= CsmInput.ReadAheadSize ? CsmInput.ReadAheadSize : MaximumRecordSize];

        _source.Position = checked(_origin + (long)offset);
        int filled = 0;
        while (filled < size)
        {
            cancellationToken.ThrowIfCancellationRequested();
            int count = await _source.ReadAsync(_block.AsMemory(filled, size - filled), cancellationToken)
                .ConfigureAwait(false);
            if (count == 0) throw new InvalidDataException("Truncated CBLK.");
            filled += count;
        }

        // Hash the same private snapshot we decode. The underlying stream may
        // retain its scratch buffer. A recomputed CRC is insufficient here.
        Hash256 actual = HashSuiteHasher.Hash(Manifest.HashSuite, _block.AsSpan(0, size));
        if (!_digests[index].FixedTimeEquals(actual))
            throw new InvalidDataException("CBLK differs from the verified CSM.");
    }

    // The full record (including header, first ordinal, lengths and CRC) is
    // byte-for-byte bound to the CSM reader's accepted block before decoding.
    private async Task EmitAsync(int index, CsmRanges.Window range, CsmSliceHandler accept,
        CancellationToken cancellationToken)
    {
        const int prefix = CsmFormat.SectionHeaderSize;
        const int ids = prefix + CsmFormat.CblkPrefixSize;
        int count = checked((int)BinaryPrimitives.ReadUInt32LittleEndian(_block.AsSpan(prefix)));
        long first = checked((long)BinaryPrimitives.ReadUInt64LittleEndian(_block.AsSpan(prefix + 8)));
        long offset = checked((long)_entries[index].FirstContentOffset);
        int lengths = checked(ids + count * CsmFormat.HashSize);
        for (int i = 0; i < count && !range.Covered; i++)
        {
            int length = checked((int)BinaryPrimitives.ReadUInt32LittleEndian(
                _block.AsSpan(lengths + i * sizeof(uint))));
            var id = new ChunkId(Hash256.FromBytes(
                _block.AsSpan(ids + i * CsmFormat.HashSize, CsmFormat.HashSize)));
            var chunk = new ChunkInfo(checked(first + i), offset, length, id);
            if (range.TryTake(Manifest.HashSuite, chunk, out var slice))
            {
                cancellationToken.ThrowIfCancellationRequested();
                await accept(slice, cancellationToken).ConfigureAwait(false);
            }
            offset = checked(offset + length);
        }
    }

    // Keep the buffers that establish and check proofs private, even if a
    // stream retains its read destination. Neither this adapter nor the
    // reader owns the caller's stream.
    private sealed class RangeSource(Stream source) : Stream
    {
        private byte[] _scratch = new byte[CsmInput.ReadAheadSize];

        public override bool CanRead => source.CanRead;
        public override bool CanSeek => source.CanSeek;
        public override bool CanWrite => false;
        public override long Length => source.Length;
        public override long Position { get => source.Position; set => source.Position = value; }
        public override long Seek(long offset, SeekOrigin origin) => source.Seek(offset, origin);
        public override void Flush() { }
        public override void SetLength(long value) => throw new NotSupportedException();
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            // One full-size block can be one request. Keep small manifests
            // below the LOH threshold and grow the scratch area at most once.
            if (buffer.Length > _scratch.Length && _scratch.Length < MaximumRecordSize)
                _scratch = new byte[MaximumRecordSize];
            int request = Math.Min(buffer.Length, _scratch.Length);
            int count = await source.ReadAsync(_scratch.AsMemory(0, request), cancellationToken)
                .ConfigureAwait(false);
            if ((uint)count > (uint)request)
                throw new InvalidOperationException("Stream.ReadAsync returned an invalid byte count.");
            _scratch.AsSpan(0, count).CopyTo(buffer.Span);
            return count;
        }
    }
}
