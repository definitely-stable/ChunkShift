using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using static ChunkShift.Repository.Packs.PackLayout;

namespace ChunkShift.Repository.Packs;

/// <summary>
/// Serial, private, forward-only build. The caller owns an empty exclusive sink,
/// discards it on error and performs a separate readback before publication.
/// </summary>
internal sealed class PackWriter : IDisposable
{
    private readonly Stream _destination;
    private readonly PackLimits _limits;
    private readonly long _target;
    private readonly IncrementalHash _digest;
    private readonly byte[] _batch;
    private PackRow[] _rows = [];
    private int _state;
    private long _written;
    private uint _metadata = uint.MaxValue;
    private bool _hasZstd;

    internal PackId PackId { get; }
    internal HashSuiteId HashSuite { get; }
    internal int FrameCount { get; private set; }
    internal long RawBytes { get; private set; }
    internal long WrittenEnd => _written;
    internal long PhysicalBytes { get; private set; }
    internal long PeakMetadataBytes { get; private set; }

    internal PackWriter(Stream destination, HashSuiteId suite, PackLimits limits, long targetBytes)
        : this(destination, suite, limits, targetBytes, new PackId(Hash256.FromBytes(RandomNumberGenerator.GetBytes(32))))
    {
    }

    internal static PackWriter ForFixture(Stream destination, HashSuiteId suite, PackLimits limits,
        long targetBytes, PackId id) => new(destination, suite, limits, targetBytes, id);

    private PackWriter(Stream destination, HashSuiteId suite, PackLimits limits, long targetBytes, PackId id)
    {
        ArgumentNullException.ThrowIfNull(destination);
        ArgumentNullException.ThrowIfNull(limits);
        _ = SuiteCode(suite);
        limits.Validate();
        ArgumentOutOfRangeException.ThrowIfLessThan(targetBytes, (long)MinimumPackBytes);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(targetBytes, limits.MaxPhysicalBytes);
        if (!destination.CanWrite || (destination.CanSeek && (destination.Position != 0 || destination.Length != 0)))
        {
            throw new ArgumentException("Expected an empty private stream at offset zero.", nameof(destination));
        }
        if (limits.WriterCapacity == 0 || Unsafe.SizeOf<PackRow>() > 64)
        {
            throw new PackLimitException("Writer metadata budget cannot accommodate a frame.");
        }
        _destination = destination;
        _limits = limits;
        _target = targetBytes;
        HashSuite = suite;
        PackId = id;
        _batch = new byte[BatchBytes];
        _digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
    }

    internal bool CanAppend(PackInput input)
    {
        if (Volatile.Read(ref _state) != Idle)
        {
            throw new InvalidOperationException("Writer is busy or sealed.");
        }
        return Fits(input.Key, input.RawLength, input.StoredLength);
    }

    private bool Fits(ChunkObjectKey key, long raw, long stored) =>
        _limits.CanAppend(_target, HashSuite, FrameCount, PhysicalBytes, RawBytes, key.HashSuite, raw, stored);

    internal async ValueTask<PackLocation> AppendAsync(PackInput input, CancellationToken ct = default)
    {
        Enter();
        try
        {
            await BeginFrameAsync(input.Key, input.RawLength, input.StoredLength, ct).ConfigureAwait(false);
            if (input.Encoding == PackEncoding.ZstdSingleChunk)
            {
                _ = PackDecoder.ReadHeader(input.Stored.Span, input.RawLength, _limits.MaxWindowBytes, out _);
            }
            uint crc = ~RawPackCrc32C.Append(uint.MaxValue, input.Stored.Span, _limits.AcceleratedCrc);
            await WriteAsync(input.Stored, ct).ConfigureAwait(false);
            return CommitFrame(input.Key, input.RawLength, input.StoredLength, crc, input.Encoding);
        }
        catch
        {
            Volatile.Write(ref _state, Terminal);
            throw;
        }
    }

    /// <summary>Raw-only source with an exact declared length, including an explicit EOF check.</summary>
    internal async ValueTask<PackLocation> AppendRawAsync(Stream source, ChunkObjectKey key,
        long length, CancellationToken ct = default)
    {
        Enter();
        try
        {
            ArgumentNullException.ThrowIfNull(source);
            if (!source.CanRead || ReferenceEquals(source, _destination))
            {
                throw new ArgumentException("Expected an independent readable source.", nameof(source));
            }
            await BeginFrameAsync(key, length, length, ct).ConfigureAwait(false);
            using var digest = new ChunkDigest(HashSuite);
            uint crc = uint.MaxValue;
            int remaining = checked((int)length);
            while (remaining > 0)
            {
                ct.ThrowIfCancellationRequested();
                int requested = Math.Min(remaining, _batch.Length);
                int read = await source.ReadAsync(_batch.AsMemory(0, requested), ct).ConfigureAwait(false);
                if (read <= 0 || read > requested)
                {
                    throw new InvalidDataException("Truncated or invalid Raw input.");
                }
                digest.Append(_batch.AsSpan(0, read));
                crc = RawPackCrc32C.Append(crc, _batch.AsSpan(0, read), _limits.AcceleratedCrc);
                await WriteAsync(_batch.AsMemory(0, read), ct).ConfigureAwait(false);
                remaining -= read;
            }
            if (await source.ReadAsync(_batch.AsMemory(0, 1), ct).ConfigureAwait(false) != 0 ||
                !key.ChunkId.Value.FixedTimeEquals(digest.Finish().Value))
            {
                throw new InvalidDataException("Raw input differs from declared logical object.");
            }
            ct.ThrowIfCancellationRequested();
            return CommitFrame(key, (int)length, (int)length, ~crc, PackEncoding.Raw);
        }
        catch
        {
            Volatile.Write(ref _state, Terminal);
            throw;
        }
    }

    private async ValueTask BeginFrameAsync(ChunkObjectKey key, long raw, long stored, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (!Fits(key, raw, stored))
        {
            throw new InvalidOperationException("Rotate pack before appending.");
        }
        if (FrameCount == _rows.Length)
        {
            int capacity = Math.Min(_limits.WriterCapacity, Math.Max(8, FrameCount * 2));
            long peak = _batch.Length + (long)(_rows.Length + capacity) * Unsafe.SizeOf<PackRow>();
            PeakMetadataBytes = Math.Max(PeakMetadataBytes, peak);
            Array.Resize(ref _rows, capacity);
        }
        if (FrameCount == 0)
        {
            PackWire.Header(_batch.AsSpan(0, HeaderBytes), HashSuite, PackId);
            await WriteMetadataAsync(HeaderBytes, ct).ConfigureAwait(false);
        }
    }

    private PackLocation CommitFrame(ChunkObjectKey key, int raw, int stored, uint crc, PackEncoding encoding)
    {
        var row = new PackRow(key.ChunkId, _written - stored, FrameCount, raw, stored, crc, encoding);
        _rows[FrameCount++] = row;
        RawBytes += raw;
        PhysicalBytes = _written + (long)FrameCount * IndexStride + TailBytes;
        _hasZstd |= encoding == PackEncoding.ZstdSingleChunk;
        Volatile.Write(ref _state, Idle);
        return row.Location(HashSuite);
    }

    internal async Task<PackDescriptor> CompleteAsync(CancellationToken ct = default)
    {
        Enter();
        try
        {
            ct.ThrowIfCancellationRequested();
            if (FrameCount == 0)
            {
                throw new InvalidOperationException("An empty pack cannot be sealed.");
            }

            var size = Measure(_written - HeaderBytes, FrameCount);
            await WriteTableAsync(directory: true, ct).ConfigureAwait(false);
            // Once emitted, physical order lives in the directory and ordinal.
            // Sorting the same row array bounds scratch and allows adjacent duplicate checks.
            _rows.AsSpan(0, FrameCount).Sort(PackRow.Compare);
            await WriteTableAsync(directory: false, ct).ConfigureAwait(false);
            PackWire.Tail(_batch.AsSpan(0, TailBytes), size, FrameCount, ~_metadata, _hasZstd, _limits.AcceleratedCrc);
            await WriteAsync(_batch.AsMemory(0, TailBytes), ct).ConfigureAwait(false);
            await _destination.FlushAsync(ct).ConfigureAwait(false);
            ct.ThrowIfCancellationRequested();
            if (_written != size.PhysicalBytes || _written != PhysicalBytes || (_destination.CanSeek &&
                (_destination.Position != _written || _destination.Length != _written)))
            {
                throw new IOException("Pack output extent differs from admission.");
            }
            var hash = new PackDigest(Hash256.FromBytes(_digest.GetHashAndReset()));
            return new(PackId, hash, HashSuite, _written, FrameCount);
        }
        finally
        {
            Volatile.Write(ref _state, Terminal);
        }
    }

    private async Task WriteTableAsync(bool directory, CancellationToken ct)
    {
        int stride = directory ? DirectoryStride : HashStride;
        for (int first = 0; first < FrameCount;)
        {
            ct.ThrowIfCancellationRequested();
            int count = Math.Min(FrameCount - first, _batch.Length / stride);
            for (int i = first; i < first + count; ++i)
            {
                var bytes = _batch.AsSpan((i - first) * stride, stride);
                if (directory)
                {
                    PackWire.Directory(bytes, _rows[i]);
                }
                else
                {
                    if (i > 0 && _rows[i - 1].Id == _rows[i].Id)
                    {
                        throw new InvalidDataException("Repeated ChunkId within a pack.");
                    }
                    PackWire.HashEntry(bytes, _rows[i]);
                }
            }
            await WriteMetadataAsync(count * stride, ct).ConfigureAwait(false);
            first += count;
        }
    }

    private ValueTask WriteMetadataAsync(int length, CancellationToken ct)
    {
        _metadata = RawPackCrc32C.Append(_metadata, _batch.AsSpan(0, length), _limits.AcceleratedCrc);
        return WriteAsync(_batch.AsMemory(0, length), ct);
    }

    private async ValueTask WriteAsync(ReadOnlyMemory<byte> bytes, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        _digest.AppendData(bytes.Span);
        await _destination.WriteAsync(bytes, ct).ConfigureAwait(false);
        ct.ThrowIfCancellationRequested();
        _written = checked(_written + bytes.Length);
    }

    private const int Idle = 0, Busy = 1, Terminal = 2, Disposed = 3;

    private void Enter()
    {
        if (Interlocked.CompareExchange(ref _state, Busy, Idle) != Idle)
        {
            throw new InvalidOperationException("Writer is busy or sealed.");
        }
    }

    public void Dispose()
    {
        int previous = Interlocked.CompareExchange(ref _state, Disposed, Idle);
        if (previous == Busy)
        {
            throw new InvalidOperationException("Await the active writer operation before disposal.");
        }
        if (previous == Terminal)
        {
            previous = Interlocked.CompareExchange(ref _state, Disposed, Terminal);
        }
        if (previous != Disposed)
        {
            _digest.Dispose();
        }
    }
}
