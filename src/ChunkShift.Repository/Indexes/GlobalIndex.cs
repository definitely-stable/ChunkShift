using System.Diagnostics;
using System.Runtime.InteropServices;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Indexes;

internal readonly record struct IndexHit(PackDescriptor Pack, PackLocation Frame);

/// <summary>
/// A single-consumer cursor over a pinned generation. One active segment
/// per stable level, one per overlapping delta. No PackIndex cache or payload reads.
/// </summary>
internal sealed class GlobalIndex
{
    private readonly Layer[] _layers;
    private readonly IndexLimits _limits;
    private readonly ImageCache? _spares;
    private readonly List<IndexHit> _matches = [];
    private readonly Dictionary<PackId, int> _seen = [];
    private readonly IndexSegment.OrderScratch _order = new();
    private int _busy;

    internal IndexCatalog Catalog { get; }
    internal long MaximumResidentBytes { get; }
    internal long SegmentsOpened => _layers.Sum(layer => layer.Opens);
    internal long BytesOpened => _layers.Sum(layer => layer.Bytes);
    internal long ResidentImageBytes => _layers.Sum(layer => layer.ActiveBytes) + (_spares?.Bytes ?? 0);
    internal long SpareHits => _spares?.Hits ?? 0;

    // During a single-layer miss the previous active slot has already
    // left the layer. Only the LRU can satisfy a later slot without I/O.
    internal bool NeedsLaterImage(int slot, ReadOnlySpan<ChunkObjectKey> queries) =>
        _spares?.Contains(slot) != true && Intersects(Catalog.Entries[slot].Segment, queries);

    internal GlobalIndex(IndexStore store, IndexCatalog catalog, bool reuseImages = false)
        : this(store.Limits, catalog, slot => store.OpenImage(catalog.Entries[slot].Segment.Id), reuseImages)
    {
    }

    // A provider supplies only seekable bytes for a slot. Every provider
    // passes through the same complete, catalog-pinned window validation.
    internal GlobalIndex(IndexLimits limits, IndexCatalog catalog, Func<int, Stream> openImage,
        bool reuseImages = false)
    {
        ArgumentNullException.ThrowIfNull(openImage);
        limits.Validate();
        Catalog = catalog;
        _limits = limits;
        var entries = catalog.Entries;
        if (entries.Length > _limits.MaxSegments || catalog.Locations > _limits.MaxLocations)
            throw new IndexLimitException("Catalog exceeds reader limits.");
        var layers = new List<Layer>();
        long total = 0;
        int start = 0;
        while (start < entries.Length)
        {
            int level = entries[start].Level;
            if (level > _limits.MaxLevel || level == 0 && start >= _limits.MaxDeltas)
                throw new IndexLimitException("Index layer count exceeds limits.");
            long peak = 0;
            int end = start;
            do
            {
                var d = entries[end++].Segment;
                _limits.CheckSegment(d.Keys, d.Extras, d.Packs);
                peak = Math.Max(peak, d.Bytes);
                total += d.Bytes;
            }
            while (level > 0 && end < entries.Length && entries[end].Level == level);
            MaximumResidentBytes += peak;
            if (MaximumResidentBytes > _limits.MaxViewBytes)
                throw new IndexLimitException("Simultaneous segment images exceed the read-view budget.");
            layers.Add(new(limits, catalog, start, end, _order, openImage));
            start = end;
        }
        _layers = layers.ToArray();
        // Always reserve the largest possible live image in each layer.
        // Opt-in repeated readers can lend remaining space to inactive images.
        long spare = Math.Min(total, _limits.MaxViewBytes) - MaximumResidentBytes;
        if (reuseImages && spare > 0)
        {
            // Exact-sized cached windows move between active and spare,
            // never both. If every slot fits, their sum bounds residency
            // even when a short last slot displaces a larger predecessor.
            _spares = new ImageCache(total <= _limits.MaxViewBytes ? total : spare);
            MaximumResidentBytes += spare;
            foreach (var layer in _layers) layer.Spares = _spares;
        }
    }

    // Only the writer can supply a bound receipt. A bare descriptor or a
    // freshly parsed catalog cannot authorize skipping structural checks.
    internal readonly struct VerifiedSuffix
    {
        private readonly IndexCatalog? _admitted;
        private readonly IndexLimits? _policy;
        private readonly int _count;

        internal VerifiedSuffix(Catalogs.RepositoryStore.AdmittedParent parent, IndexCatalog target, int count)
        {
            _admitted = parent.Catalog;
            _policy = parent.Limits.Index;
            _count = count;
            if (count < 0 || count > target.Entries.Length || count > _admitted.Entries.Length ||
                !target.Entries[^count..].SequenceEqual(_admitted.Entries[^count..]))
                throw new InvalidDataException("Unproven index suffix.");
        }

        internal SegmentDescriptor? At(int fromEnd, IndexLimits limits) =>
            _admitted != null && ReferenceEquals(limits, _policy) && fromEnd > 0 && fromEnd <= _count
                ? _admitted.Entries[^fromEnd].Segment : null;
    }

    internal void RecheckSuffix(Catalogs.RepositoryStore.AdmittedParent parent, int count)
    {
        if (SegmentsOpened != 0) throw new InvalidOperationException("Admission requires a fresh view.");
        var proof = new VerifiedSuffix(parent, Catalog, count);
        foreach (var layer in _layers) layer.Prior = proof;
    }

    internal IndexHit[] Locate(ChunkObjectKey key, CancellationToken ct = default)
    {
        var result = new List<IndexHit>();
        BatchLocate([key], (_, hit) => result.Add(hit), ct);
        return result.ToArray();
    }

    /// <summary>
    /// Validate the query contract before output. Stream all physical matches
    /// in query order. A caller must discard partial output on any failure.
    /// </summary>
    internal void BatchLocate(ReadOnlySpan<ChunkObjectKey> queries, Action<int, IndexHit> emit,
        CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(emit);
        Enter(ct);
        try
        {
            for (int i = 0; i < queries.Length; ++i)
            {
                if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
                _ = PackLayout.SuiteCode(queries[i].HashSuite);
                if (i > 0 && IndexOrder.Compare(queries[i - 1], queries[i]) >= 0)
                    throw new ArgumentException("Expected sorted, distinct suite and ChunkId keys.", nameof(queries));
            }
            if (_layers.Length == 1)
            {
                _layers[0].Batch(queries, emit, ct);
            }
            else
            {
                for (int i = 0; i < queries.Length; ++i)
                {
                    ct.ThrowIfCancellationRequested();
                    Resolve(queries[i], i, emit, queries[(i + 1)..], ct);
                }
            }
            ct.ThrowIfCancellationRequested();
        }
        finally
        {
            _order.Release();
            Volatile.Write(ref _busy, 0);
        }
    }

    // Merge fronts by logical key. Repeated physical locations from a
    // rebase collapse. Different representations remain independently addressable.
    internal void VisitAll(Action<IndexHit> emit, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(emit);
        Enter(ct);
        try
        {
            Action<int, IndexHit> accept = (_, hit) => emit(hit);
            while (true)
            {
                ct.ThrowIfCancellationRequested();
                Layer? owner = null;
                ChunkObjectKey key = default;
                ChunkObjectKey? second = null;
                foreach (var layer in _layers)
                {
                    if (!layer.TryFront(out var first, ct)) continue;
                    if (owner == null || IndexOrder.Compare(first, key) < 0)
                    {
                        if (owner != null) second = key;
                        key = first;
                        owner = layer;
                    }
                    else if (!second.HasValue || IndexOrder.Compare(first, second.Value) < 0)
                        second = first;
                }
                if (owner == null) break;
                // A strictly smaller front has no copies in other layers
                // until the next front. Equal keys still need the full merge.
                if (second.HasValue && key == second.Value)
                    Resolve(key, -1, accept, default, ct);
                else
                    owner.EmitBefore(second, emit, ct);
            }
        }
        finally
        {
            _order.Release();
            Volatile.Write(ref _busy, 0);
        }
    }

    private void Enter(CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (Interlocked.Exchange(ref _busy, 1) != 0)
            throw new InvalidOperationException("Use an independent view for concurrent readers.");
        foreach (var layer in _layers) layer.Reset();
    }

    private void Resolve(ChunkObjectKey key, int query, Action<int, IndexHit> emit,
        ReadOnlySpan<ChunkObjectKey> remaining, CancellationToken ct)
    {
        // A layer owns its window until the next query. Hold only the first
        // row group and pay for a dictionary merge only on a cross-layer tie.
        Layer? first = null;
        IndexSegment.Matches group = default;
        bool merged = false;
        foreach (var layer in _layers)
        {
            var matches = layer.Locate(key, query, remaining, ct);
            if (matches.Count == 0) continue;
            if (first == null)
            {
                first = layer;
                group = matches;
                continue;
            }
            if (!merged)
            {
                _matches.Clear();
                _seen.Clear();
                Merge(first, group, ct);
                merged = true;
            }
            Merge(layer, matches, ct);
        }
        if (!merged)
        {
            if (first == null) return;
            for (int i = 0; i < group.Count; ++i)
            {
                ct.ThrowIfCancellationRequested();
                emit(query, first.Hit(group.Row(i)));
            }
            return;
        }
        // A complete key must fit in one segment after compaction or
        // a full rebuild, including copies found on different levels.
        if (_matches.Count > 1) _limits.CheckSegment(1, _matches.Count - 1, _matches.Count);
        foreach (var hit in _matches)
        {
            ct.ThrowIfCancellationRequested();
            emit(query, hit);
        }
    }

    private void Merge(Layer layer, IndexSegment.Matches matches, CancellationToken ct)
    {
        for (int i = 0; i < matches.Count; ++i)
        {
            ct.ThrowIfCancellationRequested();
            var hit = layer.Hit(matches.Row(i));
            var prior = CollectionsMarshal.AsSpan(_matches);
            int index = FindCopy(prior, hit.Pack.PackId);
            if (index >= 0)
            {
                if (prior[index] != hit) throw new InvalidDataException("Conflicting physical copies.");
                continue;
            }
            if (!prior.IsEmpty && prior[0].Frame.RawLength != hit.Frame.RawLength)
                throw new InvalidDataException("Conflicting logical lengths across segments.");
            if (_matches.Count >= _limits.MaxCopiesPerKey)
                throw new IndexLimitException("Too many active copies of one key.");
            if (prior.Length == SmallGroup)
                for (int j = 0; j < prior.Length; ++j) _seen.Add(prior[j].Pack.PackId, j);
            if (prior.Length >= SmallGroup) _seen.Add(hit.Pack.PackId, prior.Length);
            _matches.Add(hit);
        }
    }

    // A handful of copies fit a short exact scan. Build the map once
    // when a fifth distinct pack arrives, bounding work for large groups.
    private const int SmallGroup = 4;

    private int FindCopy(ReadOnlySpan<IndexHit> prior, PackId id)
    {
        if (prior.Length > SmallGroup)
            return _seen.TryGetValue(id, out int index) ? index : -1;
        for (int i = 0; i < prior.Length; ++i)
            if (prior[i].Pack.PackId == id) return i;
        return -1;
    }

    private static int Before(ReadOnlySpan<ChunkObjectKey> queries, ChunkObjectKey lower)
    {
        int lo = 0, hi = queries.Length;
        while (lo < hi)
        {
            int mid = lo + (hi - lo) / 2;
            if (IndexOrder.Compare(queries[mid], lower) < 0) lo = mid + 1;
            else hi = mid;
        }
        return lo;
    }

    // The same inclusive interval is used for admission and image reuse.
    // Queries must be sorted by IndexOrder.
    internal static bool Intersects(SegmentDescriptor d, ReadOnlySpan<ChunkObjectKey> queries)
    {
        var first = new ChunkObjectKey(d.Suite, new(d.First));
        int lo = Before(queries, first);
        return lo < queries.Length && queries[lo].HashSuite == d.Suite &&
            IndexOrder.Compare(queries[lo].ChunkId.Value, d.Last) <= 0;
    }

    // A view pins exactly one immutable catalog, so a slot identifies a
    // previously validated image. No sharing across generations or readers.
    private sealed class ImageCache(long capacity)
    {
        private readonly LinkedList<(int Slot, IndexSegment.Window Image)> _lru = [];
        private readonly Dictionary<int, LinkedListNode<(int Slot, IndexSegment.Window Image)>> _nodes = [];
        internal long Bytes { get; private set; }
        internal long Hits { get; private set; }

        internal IndexSegment.Window? Exchange(int target, int end, int previous, IndexSegment.Window? image,
            ReadOnlySpan<ChunkObjectKey> remaining)
        {
            IndexSegment.Window? result = null;
            if (_nodes.Remove(target, out var node))
            {
                _lru.Remove(node);
                result = node.Value.Image;
                Bytes -= result.Descriptor.Bytes;
                ++Hits;
            }
            if (image == null || image.Descriptor.Bytes > capacity) return result;
            while (image.Descriptor.Bytes > capacity - Bytes)
            {
                var old = _lru.First!.Value;
                // Do not evict a verified range needed later in this
                // sorted batch just to retain a range we are leaving.
                if (old.Slot > target && old.Slot < end && Intersects(old.Image.Descriptor, remaining))
                    return result;
                _lru.RemoveFirst();
                _nodes.Remove(old.Slot);
                Bytes -= old.Image.Descriptor.Bytes;
            }
            _nodes.Add(previous, _lru.AddLast((previous, image)));
            Bytes += image.Descriptor.Bytes;
            return result;
        }

        internal bool Contains(int slot) => _nodes.ContainsKey(slot);
    }

    private sealed class Layer(IndexLimits limits, IndexCatalog catalog, int start, int end,
        IndexSegment.OrderScratch order, Func<int, Stream> openImage)
    {
        private int _slot, _next, _extra;
        private int _resume, _stop;
        private bool _sparseRun;
        private int _loaded = -1;
        private IndexSegment.Window? _segment;
        private bool _consecutive;
        internal ImageCache? Spares { private get; set; }
        internal long ActiveBytes => _segment?.Capacity ?? 0;
        internal long Opens { get; private set; }
        internal long Bytes { get; private set; }

        internal VerifiedSuffix Prior { private get; set; }

        internal void Reset()
        {
            _resume = _stop = 0;
            Move(start);
        }

        private void Move(int slot)
        {
            _slot = slot;
            _next = _extra = 0;
            _consecutive = false;
        }

        private IndexSegment.Window Load(ReadOnlySpan<ChunkObjectKey> remaining, CancellationToken ct)
        {
            if (_loaded == _slot) return _segment!;
            // Cached windows may be retained by the LRU. Only an uncached
            // predecessor is exclusively owned by this layer.
            var reusable = Spares == null ? _segment : null;
            _segment = Spares?.Exchange(_slot, end, _loaded, _segment, remaining);
            _loaded = -1;
            if (_segment == null)
            {
                var expected = catalog.Entries[_slot].Segment;
                reusable ??= new(order);
                ct.ThrowIfCancellationRequested();
                var metrics = limits.ReadMetrics;
                long start = metrics == null ? 0 : Stopwatch.GetTimestamp();
                using (var file = openImage(_slot))
                {
                    if (metrics != null) metrics.OpenTicks += Stopwatch.GetTimestamp() - start;
                    reusable.Load(file, expected, limits, ct, Prior, catalog.Entries.Length - _slot);
                }
                _segment = reusable;
                ++Opens;
                Bytes += expected.Bytes;
            }
            _loaded = _slot;
            return _segment;
        }

        internal bool TryFront(out ChunkObjectKey key, CancellationToken ct)
        {
            while (_slot < end)
            {
                var segment = Load(default, ct);
                if (_next < segment.Descriptor.Keys)
                {
                    key = segment.Key(_next);
                    return true;
                }
                Move(_slot + 1);
            }
            key = default;
            return false;
        }

        internal void EmitBefore(ChunkObjectKey? stop, Action<IndexHit> emit, CancellationToken ct)
        {
            // TryFront has loaded this slot. Stop at the slot boundary so
            // that a new range is always considered against every layer.
            _segment!.VisitBefore(stop, ref _next, ref _extra, emit, ct);
            _consecutive = true;
        }

        // With one layer a complete range can be consumed without the
        // cross-layer merge. The next key tests the sparse case in O(1).
        internal void Batch(ReadOnlySpan<ChunkObjectKey> queries, Action<int, IndexHit> emit, CancellationToken ct)
        {
            int i = 0;
            while (i < queries.Length)
            {
                ct.ThrowIfCancellationRequested();
                if (!Select(queries[i]))
                {
                    if (_slot == end) break;
                    ++i;
                    continue;
                }
                var image = Load(queries[(i + 1)..], ct);
                var d = image.Descriptor;
                int stop = i + 1 + Covered(d, queries[(i + 1)..]);
                for (; i < stop; ++i)
                {
                    ct.ThrowIfCancellationRequested();
                    var matches = image.Find(queries[i].ChunkId.Value, ref _next, ref _extra, _consecutive);
                    _consecutive = true;
                    for (int j = 0; j < matches.Count; ++j)
                    {
                        ct.ThrowIfCancellationRequested();
                        emit(i, image.Hit(matches.Row(j)));
                    }
                }
            }
        }

        private bool Select(ChunkObjectKey key)
        {
            if (_slot == end) return false;
            var entries = catalog.Entries;
            if (After(entries[_slot].Segment, key))
            {
                int lo = _slot + 1, hi = end;
                while (lo < hi)
                {
                    int mid = lo + (hi - lo) / 2;
                    if (After(entries[mid].Segment, key)) lo = mid + 1;
                    else hi = mid;
                }
                Move(lo);
                if (_slot == end) return false;
            }
            var d = entries[_slot].Segment;
            return key.HashSuite == d.Suite && IndexOrder.Compare(key.ChunkId.Value, d.First) >= 0;
        }

        // The current query is in d. Find the end of its run without
        // reading a later slot or discarding lookahead used by the image LRU.
        private static int Covered(SegmentDescriptor d, ReadOnlySpan<ChunkObjectKey> rest)
        {
            if (rest.IsEmpty || After(d, rest[0])) return 0;
            int lo = 1, hi = rest.Length;
            while (lo < hi)
            {
                int mid = lo + (hi - lo) / 2;
                if (After(d, rest[mid])) hi = mid;
                else lo = mid + 1;
            }
            return lo;
        }

        internal IndexSegment.Matches Locate(ChunkObjectKey key, int query,
            ReadOnlySpan<ChunkObjectKey> remaining, CancellationToken ct)
        {
            // VisitAll uses -1 and advances the same cursors independently.
            if (query >= 0 && query < _resume) return default;
            if (query < 0 || query >= _stop)
            {
                if (!Select(key))
                {
                    if (query >= 0)
                    {
                        if (_slot == end) _resume = int.MaxValue;
                        else
                        {
                            var d = catalog.Entries[_slot].Segment;
                            _resume = query + 1 + Before(remaining, new(d.Suite, new(d.First)));
                        }
                    }
                    return default;
                }
                var image = Load(remaining, ct);
                if (query >= 0)
                {
                    int count = 1 + Covered(image.Descriptor, remaining);
                    _stop = query + count;
                    // Large batches amortize the scan and benefit from its
                    // sequential access. Only short, widely spaced runs skip
                    // the 32-row probe in favor of a suffix lower bound.
                    _sparseRun = count <= 128 && image.Descriptor.Keys >= 8 * count;
                }
            }
            var segment = _segment!;
            var result = segment.Find(key.ChunkId.Value, ref _next, ref _extra, _consecutive);
            _consecutive = query < 0 || !_sparseRun;
            // Small deltas can span a large stable range. After a miss,
            // skip only queries strictly below this verified lower bound.
            if (query >= 0 && result.Count == 0 && _stop - query > 2)
            {
                int ahead = _stop - query - 1;
                if (_next == segment.Descriptor.Keys) _resume = _stop;
                else if (segment.Descriptor.Keys - _next < ahead / 4)
                    _resume = query + 1 + Before(remaining[..ahead], segment.Key(_next));
            }
            return result;
        }

        private static bool After(SegmentDescriptor segment, ChunkObjectKey key) =>
            segment.Suite == key.HashSuite
                ? IndexOrder.Compare(key.ChunkId.Value, segment.Last) > 0
                : PackLayout.SuiteCode(key.HashSuite) > PackLayout.SuiteCode(segment.Suite);

        internal IndexHit Hit(int row) => _segment!.Hit(row);
    }
}
