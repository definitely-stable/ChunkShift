using ChunkShift.Primitives;

namespace ChunkShift.Repository.Packs;

internal sealed record PackIngestOptions
{
    internal int CompressionLevel { get; init; }
    internal int MinimumSavingsBps { get; init; } = 500;
    internal PackLimits Pack { get; init; } = new();
    internal PackSetLimits Budget { get; init; } = new();
    internal long TargetBytes { get; init; } = 32L << 20;
    internal int MaxOccurrences { get; init; } = 1_000_000;
    internal long MaxLogicalBytes { get; init; } = 32L << 30;
}

internal sealed record PackIngestResult(DirectLogicalSequence Sequence, IReadOnlyList<PackDescriptor> Packs,
    IReadOnlyList<RebuiltLocation> Locations, IReadOnlyList<string> Paths, long UniqueRawBytes,
    long StoredBytes, long PhysicalBytes);

/// <summary>
/// StrictDedupA within one finite operation. The writer is always serial.
/// The caller controls the local directory and owns all input streams. A
/// complete pack may become an orphan if a later installation fails.
/// </summary>
internal sealed class PackIngest : IDisposable
{
    private readonly string _directory;
    private readonly PackIngestOptions _options;
    private readonly Action<PackBoundary, string>? _checkpoint;
    private readonly List<PackFile> _files = [];
    private readonly List<PackDescriptor> _sealed = [];
    private readonly HashSet<PackId> _ids = [];
    private readonly Dictionary<ChunkObjectKey, (int File, PackLocation Frame)> _committed = [];
    private readonly List<LogicalOccurrence> _sequence = [];
    private readonly PackEncoder _encoder;
    private readonly PackDecoder _decoder;
    private byte[] _storedScratch = [], _rawScratch = [];
    private PackWriter? _writer;
    private long _logical, _uniqueRaw, _stored, _physical;
    private int _state;
    private const int Idle = 0, Busy = 1, Terminal = 2;
    internal bool IsTerminal => Volatile.Read(ref _state) == Terminal;

    internal PackIngest(string directory, PackIngestOptions options, Action<PackBoundary, string>? checkpoint = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(directory);
        ArgumentNullException.ThrowIfNull(options);
        options.Pack.Validate();
        options.Budget.Validate();
        if (options.TargetBytes < PackLayout.MinimumPackBytes || options.TargetBytes > options.Pack.MaxPhysicalBytes ||
            options.MaxOccurrences < 0 || options.MaxOccurrences > Array.MaxLength || options.MaxLogicalBytes < 0)
        {
            throw new ArgumentException("Invalid ingest limits.", nameof(options));
        }
        _directory = Path.GetFullPath(directory);
        _options = options;
        _encoder = new PackEncoder(options.Pack, options.CompressionLevel, options.MinimumSavingsBps);
        _decoder = new PackDecoder(options.Pack);
        _checkpoint = checkpoint;
    }

    internal int CompressionAttempts => _encoder.Attempts;
    internal long ReservedBytes => _files.Sum(f => f.ReservedBytes);
    internal int UncertainFiles => _files.Count(f => f.Uncertain);

    /// <summary>Append a complete scanner stream in callback order, with no borrowed memory escaping.</summary>
    internal async Task ScanAsync(Stream source, HashSuiteId suite, CancellationToken ct = default)
    {
        Enter();
        try
        {
            int start = _sequence.Count;
            long offset = _logical;
            await ChunkScanner.ScanAsync(source, ConsumeAsync, new ChunkScanOptions { HashSuite = suite }, ct)
                .ConfigureAwait(false);
            ct.ThrowIfCancellationRequested();
            Volatile.Write(ref _state, Idle);

            ValueTask ConsumeAsync(ChunkInfo chunk, ReadOnlyMemory<byte> bytes, CancellationToken token)
            {
                if (chunk.Index != _sequence.Count - start || chunk.Offset != _logical - offset ||
                    chunk.Length != bytes.Length || bytes.IsEmpty)
                {
                    throw new InvalidDataException("Invalid scanner occurrence.");
                }
                return AppendCoreAsync(bytes, new ChunkObjectKey(suite, chunk.Id), token);
            }
        }
        catch (Exception failure)
        {
            Abort(failure);
            throw;
        }
    }

    /// <summary>Standalone logical object, including an explicit empty object.</summary>
    internal async ValueTask AppendAsync(ReadOnlyMemory<byte> bytes, ChunkObjectKey key, CancellationToken ct = default)
    {
        Enter();
        try
        {
            await AppendCoreAsync(bytes, key, ct).ConfigureAwait(false);
            Volatile.Write(ref _state, Idle);
        }
        catch (Exception failure)
        {
            Abort(failure);
            throw;
        }
    }

    private async ValueTask AppendCoreAsync(ReadOnlyMemory<byte> bytes, ChunkObjectKey key, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        PackLimits.CheckLength(bytes.Length, _options.Pack.MaxRawBytes);
        if (_sequence.Count == _options.MaxOccurrences || bytes.Length > _options.MaxLogicalBytes - _logical)
        {
            throw new PackLimitException("Logical occurrence budget exhausted.");
        }
        if (_committed.TryGetValue(key, out var existing))
        {
            await CompareAsync(existing.File, existing.Frame, bytes, ct).ConfigureAwait(false);
        }
        else
        {
            var budget = _options.Budget;
            if (_committed.Count == budget.MaxLocations || bytes.Length > budget.MaxDecodedBytes - _uniqueRaw ||
                (1L + _committed.Count) * PackLayout.IndexStride > budget.MaxIndexBytes)
            {
                throw new PackLimitException("Unique frame budget exhausted.");
            }
            var input = _encoder.Prepare(bytes, key);
            bool start = _writer == null || !_writer.CanAppend(input);
            long charge = (long)input.StoredLength + PackLayout.IndexStride + (start ? PackLayout.FixedBytes : 0);
            if (charge > budget.MaxPhysicalBytes - _physical || (start && _files.Count == budget.MaxPacks))
            {
                throw new PackLimitException("Private pack storage budget exhausted.");
            }

            if (start)
            {
                // Check empty admission before touching the current pack. Preserve
                // the same representation while sealing and rotating once.
                _options.Pack.CanAppend(_options.TargetBytes, key.HashSuite, 0, 0, 0, key.HashSuite,
                    bytes.Length, input.StoredLength);
                await SealCurrentAsync(ct).ConfigureAwait(false);
                ct.ThrowIfCancellationRequested();
                Directory.CreateDirectory(_directory);
                var file = new PackFile(_directory, _checkpoint) { ReservedBytes = charge };
                _files.Add(file);
                file.Create();
                _writer = new PackWriter(file.Output, key.HashSuite, _options.Pack, _options.TargetBytes);
                if (!_ids.Add(_writer.PackId))
                {
                    throw new InvalidDataException("Repeated private PackId.");
                }
            }
            else
            {
                _files[^1].ReservedBytes += charge;
            }

            var location = await _writer!.AppendAsync(input, ct).ConfigureAwait(false);
            _committed.Add(key, (_files.Count - 1, location));
            _physical += charge;
            _uniqueRaw += bytes.Length;
            _stored += location.StoredLength;
        }
        ct.ThrowIfCancellationRequested();
        _sequence.Add(new LogicalOccurrence(_sequence.Count, _logical, key, bytes.Length));
        _logical += bytes.Length;
    }

    private async ValueTask CompareAsync(int fileNumber, PackLocation frame, ReadOnlyMemory<byte> bytes, CancellationToken ct)
    {
        var owner = _files[fileNumber];
        bool active = fileNumber == _sealed.Count;
        long end = active ? _writer!.WrittenEnd : owner.PayloadEnd;
        if (frame.RawLength != bytes.Length || frame.Offset < PackLayout.HeaderBytes ||
            frame.Offset > end || frame.StoredLength > end - frame.Offset)
        {
            throw new InvalidDataException("Conflicting length or invalid duplicate range.");
        }
        using FileStream? closed = active ? null : owner.OpenDuplicateSource();
        var source = closed ?? owner.Output;
        if (active)
        {
            await source.FlushAsync(ct).ConfigureAwait(false);
            PackIO.Require(source.Position == end && source.Length == end, "Active pack cursor changed.");
        }
        long position = source.Position;
        long length = source.Length;
        PackLimits.Grow(ref _storedScratch, frame.StoredLength, _options.Pack.MaxStoredBytes);
        var stored = _storedScratch.AsMemory(0, frame.StoredLength);
        await PackIO.ReadAsync(source, frame.Offset, stored, ct).ConfigureAwait(false);
        PackIO.Require(source.Position == position && source.Length == length, "Duplicate source changed.");
        PackIO.Require(~RawPackCrc32C.Append(uint.MaxValue, stored.Span, _options.Pack.AcceleratedCrc) == frame.Crc32C,
            "Duplicate frame checksum mismatch.");
        if (frame.Encoding != PackEncoding.Raw)
        {
            PackLimits.Grow(ref _rawScratch, frame.RawLength, _options.Pack.MaxRawBytes);
        }
        var raw = frame.Encoding == PackEncoding.Raw ? stored : _rawScratch.AsMemory(0, frame.RawLength);
        _decoder.Verify(frame, stored.Span, raw.Span);
        PackIO.Require(raw.Span.SequenceEqual(bytes.Span), "Conflicting logical bytes.");
    }

    private async Task SealCurrentAsync(CancellationToken ct)
    {
        if (_writer == null)
        {
            return;
        }
        var file = _files[^1];
        var descriptor = await _writer.CompleteAsync(ct).ConfigureAwait(false);
        _writer.Dispose();
        _writer = null;
        PackIO.Require(file.ReservedBytes == descriptor.PhysicalBytes, "Private storage reservation mismatch.");
        await file.SealAsync(descriptor, _options.Pack, ct, index =>
        {
            for (int i = 0; i < index.FrameCount; ++i)
            {
                ct.ThrowIfCancellationRequested();
                var frame = index.At(i);
                PackIO.Require(_committed.TryGetValue(frame.Key, out var entry) &&
                    entry.File == _sealed.Count && entry.Frame == frame, "Private readback location mismatch.");
            }
        }).ConfigureAwait(false);
        _sealed.Add(descriptor);
    }

    /// <summary>Finish and verify every private pack before the first installation. No catalog commit.</summary>
    internal async Task<PackIngestResult> CompleteAsync(CancellationToken ct = default)
    {
        Enter();
        try
        {
            ct.ThrowIfCancellationRequested();
            await SealCurrentAsync(ct).ConfigureAwait(false);
            var locations = new List<RebuiltLocation>(_committed.Count);
            long uniqueRaw = 0, stored = 0;
            foreach (var (file, frame) in _committed.Values)
            {
                ct.ThrowIfCancellationRequested();
                locations.Add(new(_sealed[file].PackId, frame));
                uniqueRaw = checked(uniqueRaw + frame.RawLength);
                stored = checked(stored + frame.StoredLength);
            }

            PackIO.Require(_sealed.Sum(p => (long)p.FrameCount) == _committed.Count &&
                _sealed.Sum(p => p.PhysicalBytes) == _physical && _physical == ReservedBytes &&
                uniqueRaw == _uniqueRaw && stored == _stored &&
                _physical == checked(stored + (long)_files.Count * PackLayout.FixedBytes +
                    (long)_committed.Count * PackLayout.IndexStride), "Private pack ledger mismatch.");
            var sequence = new DirectLogicalSequence(_sequence.ToArray(), _logical, _committed.Count);
            var paths = new List<string>(_files.Count);
            foreach (var file in _files)
            {
                paths.Add(await file.PromoteAsync(_options.Pack, ct).ConfigureAwait(false));
            }
            Volatile.Write(ref _state, Terminal);
            return new(sequence, _sealed.AsReadOnly(), locations.AsReadOnly(), paths.AsReadOnly(), uniqueRaw, stored, _physical);
        }
        catch (Exception failure)
        {
            Abort(failure);
            throw;
        }
    }

    private void Enter()
    {
        if (Interlocked.CompareExchange(ref _state, Busy, Idle) != Idle)
        {
            throw new InvalidOperationException("Ingest is busy or sealed.");
        }
    }

    private void Abort(Exception? failure)
    {
        List<Exception>? cleanup = null;
        Close(_encoder);
        Close(_decoder);
        if (_writer != null)
        {
            Close(_writer);
            _writer = null;
        }
        _storedScratch = [];
        _rawScratch = [];
        foreach (var file in _files)
        {
            Close(file);
        }

        void Close(IDisposable item)
        {
            try
            {
                item.Dispose();
            }
            catch (Exception error)
            {
                (cleanup ??= []).Add(error);
            }
        }
        Volatile.Write(ref _state, Terminal);
        if (cleanup != null)
        {
            if (failure != null)
            {
                cleanup.Insert(0, failure);
            }
            throw new AggregateException("Private pack cleanup failed. Retry disposal.", cleanup);
        }
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref _state, Busy) == Busy)
        {
            throw new InvalidOperationException("Await active ingest before disposal.");
        }
        Abort(null);
    }
}
