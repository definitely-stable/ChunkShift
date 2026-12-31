namespace ChunkShift.Repository.Indexes.Experimental;

internal readonly record struct SectionRange(int First, int Count, long Offset, long Bytes);

internal sealed partial class SectionFile
{
    // Called on a known miss. L1 is monotone. A gap or a later hit in the LRU ends the request.
    internal static SectionRange Plan(GlobalIndex view, ReadOnlySpan<long> starts, int slot,
        ReadOnlySpan<ChunkObjectKey> queries, int maxBytes, int maxSections)
    {
        var entries = view.Catalog.Entries;
        long total = entries[slot].Segment.Bytes;
        if (total > maxBytes) throw new IndexLimitException("Section exceeds the range budget.");
        int end = slot + 1;
        while (end < entries.Length && end - slot < maxSections)
        {
            long next = entries[end].Segment.Bytes;
            if (next > maxBytes - total || !view.NeedsLaterImage(end, queries)) break;
            total += next;
            ++end;
        }
        return new(slot, end - slot, starts[slot], total);
    }

    // One sequential response per requested span. The existing GIX verifier
    // sees one bounded child at a time and still owns the only active image.
    internal sealed class RangeReader
    {
        private readonly SectionFile _file;
        private readonly GlobalIndex _view;
        private readonly int _maxBytes, _maxSections;
        private readonly Action<SectionRange>? _trace;
        private Batch? _current;

        internal long SegmentsOpened => _view.SegmentsOpened;
        internal long BytesOpened => _view.BytesOpened;
        internal long ResidentImageBytes => _view.ResidentImageBytes;
        internal long MaximumResidentBytes => _view.MaximumResidentBytes;
        internal long SpareHits => _view.SpareHits;

        internal RangeReader(SectionFile file, int maxBytes, int maxSections, bool reuseImages = false,
            Action<SectionRange>? trace = null)
        {
            ArgumentNullException.ThrowIfNull(file);
            if (maxBytes is <= 0 or > 64 * 1024 * 1024) throw new ArgumentOutOfRangeException(nameof(maxBytes));
            if (maxSections is <= 0 or > 64) throw new ArgumentOutOfRangeException(nameof(maxSections));
            _file = file;
            _maxBytes = maxBytes;
            _maxSections = maxSections;
            _trace = trace;
            _view = new GlobalIndex(file._store.Limits, file.Catalog, slot => _current!.OpenImage(slot), reuseImages);
        }

        internal void BatchLocate(ReadOnlyMemory<ChunkObjectKey> queries, Action<int, IndexHit> emit,
            CancellationToken ct = default)
        {
            using var batch = new Batch(this, queries);
            if (Interlocked.CompareExchange(ref _current, batch, null) != null)
                throw new InvalidOperationException("Use an independent range reader for concurrent calls.");
            try
            {
                _view.BatchLocate(queries.Span, emit, ct);
                batch.CheckComplete();
            }
            finally
            {
                Volatile.Write(ref _current, null);
            }
        }

        // This scope owns the current response. Neither a partial response
        // nor a reference to the query memory survives return or failure.
        private sealed class Batch(RangeReader owner, ReadOnlyMemory<ChunkObjectKey> queries) : IDisposable
        {
            private Slice? _response;
            private int _next, _end;

            internal void CheckComplete()
            {
                if (_response != null && (_next != _end || _response.Position != _response.Length))
                    throw new InvalidDataException("Incomplete E2 range.");
            }

            internal Part OpenImage(int slot)
            {
                var file = owner._file;
                if (_response == null || _next == _end)
                {
                    CheckComplete();
                    _response?.Dispose();
                    _response = null;
                    var request = Plan(owner._view, file._starts, slot, queries.Span,
                        owner._maxBytes, owner._maxSections);
                    owner._trace?.Invoke(request);
                    _next = slot;
                    _end = slot + request.Count;
                    _response = new Slice(file._file, file.Bytes, request.Offset, request.Bytes);
                }

                long bytes = file.Catalog.Entries[slot].Segment.Bytes;
                if (_next != slot || _response.Position != file._starts[slot] - _response.Start ||
                    bytes > _response.Length - _response.Position)
                    throw new InvalidDataException("E2 response does not match the requested section.");
                ++_next;
                return new Part(_response, _response.Position, bytes);
            }

            public void Dispose()
            {
                _response?.Dispose();
                _response = null;
            }
        }
    }

    // A logical child never owns or reads past its response. The underlying
    // position advances only by the actual bytes read, including short reads.
    private sealed class Part(Slice response, long start, long size) : ReadWindow(size)
    {
        protected override void CheckLength()
        {
            _ = response.Length;
        }

        protected override int ReadAt(long position, Span<byte> buffer)
        {
            if (response.Position != start + position)
                throw new InvalidDataException("A streamed E2 response cannot be repositioned.");
            return response.Read(buffer);
        }
    }
}
