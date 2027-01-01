using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// Single consumer, one verified immutable segment. Only the segment-local
// pack ordinal is used as a key. The cache cannot outlive this table.
internal sealed class BoundedIndexCache : IDisposable
{
    private sealed record Entry(int Pack, Stream Source, PackIndex Index);
    private readonly Dictionary<int, LinkedListNode<Entry>> _lookup = [];
    private readonly LinkedList<Entry> _lru = [];
    private readonly PackDescriptor[] _table;
    private readonly string[] _paths;
    private readonly long _limit;
    private long _resident, _peak, _livePeak, _readBytes;
    private int _hits, _opens, _evictions, _bypasses, _peakSources;
    private bool _disposed;

    internal BoundedIndexCache(PackDescriptor[] table, string[] paths, long limit)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(limit);
        _table = table;
        _paths = paths;
        _limit = limit;
    }

    internal bool Contains(int pack) => _lookup.ContainsKey(pack);

    internal static long Charge(PackDescriptor pack) =>
        checked(PackLayout.FixedBytes + (long)(PackLayout.IndexStride + sizeof(int)) * pack.FrameCount);

    // Every visit consumes one whole pack group synchronously. No PackIndex
    // escapes a visit. An uncacheable request owns a single temporary lease.
    internal async ValueTask VisitAsync(int pack, Action<PackIndex> consume)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        if (_lookup.TryGetValue(pack, out var node))
        {
            _lru.Remove(node);
            _lru.AddLast(node);
            ++_hits;
            consume(node.Value.Index);
            return;
        }

        var expected = _table[pack];
        long charge = Charge(expected);
        bool admit = charge <= _limit;
        if (admit)
        {
            // Reserve before allocating the new metadata, including the inverse.
            while (_resident > _limit - charge)
            {
                RemoveOldest();
                ++_evictions;
            }
        }

        var limits = new PackLimits { MaxMetadataBytes = checked((int)charge) };
        var file = new FileStream(_paths[pack], FileMode.Open, FileAccess.Read, FileShare.Read,
            bufferSize: 1, FileOptions.Asynchronous | FileOptions.RandomAccess);
        bool owned = false;
        try
        {
            var index = await PackReader.OpenAsync(file, limits, expected, false, default);
            if (index.MetadataBytes != charge) throw new InvalidDataException("PackIndex charge mismatch.");
            ++_opens;
            _readBytes += charge - sizeof(int) * (long)index.FrameCount;
            _livePeak = Math.Max(_livePeak, _resident + charge);
            _peakSources = Math.Max(_peakSources, _lookup.Count + 1);
            if (admit)
            {
                var added = _lru.AddLast(new Entry(pack, file, index));
                _lookup.Add(pack, added);
                _resident += charge;
                _peak = Math.Max(_peak, _resident);
                owned = true;
            }
            else ++_bypasses;
            consume(index);
        }
        finally
        {
            if (!owned) file.Dispose();
        }
    }

    private void RemoveOldest()
    {
        var entry = _lru.First!.Value;
        _lru.RemoveFirst();
        _lookup.Remove(entry.Pack);
        _resident -= entry.Index.MetadataBytes;
        entry.Source.Dispose();
    }

    internal readonly record struct State(int Hits, int Opens, int Evictions, int Bypasses, long IndexBytes,
        long Resident, long Peak, long LivePeak, int PeakSources, string OldestFirst);

    // Audit only outside the timer. Verify ownership and charge from live entries.
    internal State Snapshot()
    {
        if (_peak > _limit || _resident < 0 || _resident != _lru.Sum(e => e.Index.MetadataBytes) ||
            _lookup.Count != _lru.Count || _lru.Any(e => _lookup[e.Pack].Value != e || !e.Source.CanRead))
            throw new InvalidDataException("Cache accounting mismatch.");
        return new(_hits, _opens, _evictions, _bypasses, _readBytes, _resident, _peak, _livePeak,
            _peakSources, string.Join(',', _lru.Select(e => e.Pack)));
    }

    public void Dispose()
    {
        while (_lru.Count > 0) RemoveOldest();
        _disposed = true;
    }
}
