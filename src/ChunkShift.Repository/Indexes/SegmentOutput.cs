using System.Runtime.InteropServices;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Indexes;

/// <summary>Cut at complete logical-key boundaries. One pending key and one output segment.</summary>
internal sealed class SegmentOutput(IndexStore store, IReadOnlyDictionary<PackId, PackDescriptor> descriptors,
    CancellationToken ct, long reservedViewBytes = 0)
{
    private readonly long _imageBudget = Math.Min(store.Limits.MaxSegmentBytes,
        store.Limits.MaxViewBytes - reservedViewBytes);
    private readonly List<SegmentSlot> _segments = [];
    private readonly List<RebuiltLocation> _rows = [];
    private readonly List<RebuiltLocation> _group = [];
    private readonly HashSet<PackId> _packs = [];
    private int _keys;

    internal long InstalledBytes { get; private set; }

    internal void Add(RebuiltLocation row)
    {
        if (_group.Count != 0 && _group[0].Frame.Key != row.Frame.Key)
        {
            if (IndexOrder.Compare(_group[0].Frame.Key, row.Frame.Key) >= 0)
                throw new InvalidDataException("Rebuild stream is not sorted.");
            FinishKey();
        }
        if (_group.Count >= Math.Min(store.Limits.MaxCopiesPerKey, store.Limits.MaxSegmentLocations))
            throw new IndexLimitException("A single key exceeds the location or alternate limit.");
        _group.Add(row);
    }

    private void FinishKey()
    {
        ct.ThrowIfCancellationRequested();
        if (_group.Count > 1)
        {
            _group.Sort(IndexOrder.Compare);
            for (int i = 1; i < _group.Count; ++i)
            {
                if (_group[i - 1].PackId == _group[i].PackId ||
                    _group[i - 1].Frame.RawLength != _group[i].Frame.RawLength)
                    throw new InvalidDataException("Repeated physical location or conflicting logical length.");
            }
        }

        int packs = _packs.Count;
        foreach (var row in _group) if (!_packs.Contains(row.PackId)) ++packs;
        var limits = store.Limits;
        long target = Math.Min(_imageBudget, limits.StableTargetBytes ?? int.MaxValue);
        int locations = _rows.Count + _group.Count;
        if (_rows.Count > 0 && (_rows[0].Frame.Key.HashSuite != _group[0].Frame.Key.HashSuite ||
            locations > limits.MaxSegmentLocations || packs > limits.MaxSegmentPacks ||
            IndexWire.SegmentBytes(_keys + 1, locations - _keys - 1, packs) > target))
        {
            Flush();
        }
        if (_rows.Count == 0)
        {
            limits.CheckSegment(1, _group.Count - 1, _group.Count);
            if (IndexWire.SegmentBytes(1, _group.Count - 1, _group.Count) > _imageBudget)
                throw new IndexLimitException("A single key cannot fit in the active view.");
        }
        foreach (var row in _group) _packs.Add(row.PackId);
        _rows.AddRange(_group);
        ++_keys;
        _group.Clear();
    }

    private void Flush()
    {
        if (_segments.Count >= store.Limits.MaxSegments)
            throw new IndexLimitException("Index requires more segments than allowed.");
        var segment = IndexSegment.Create(CollectionsMarshal.AsSpan(_rows), descriptors, store.Limits, ct);
        if (store.Put(segment, ct)) InstalledBytes += segment.Descriptor.Bytes;
        _segments.Add(new(1, segment.Descriptor));
        _rows.Clear();
        _packs.Clear();
        _keys = 0;
    }

    internal void Cut()
    {
        ct.ThrowIfCancellationRequested();
        if (_group.Count != 0) FinishKey();
        if (_rows.Count != 0) Flush();
    }

    internal List<SegmentSlot> Complete()
    {
        Cut();
        return _segments;
    }
}
