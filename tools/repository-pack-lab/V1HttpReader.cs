using System.Runtime.ExceptionServices;
using System.Runtime.InteropServices;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;

namespace ChunkShift.Repository.PackLab;

// One cold batch over a single sorted L1. Only HTTP and scheduling are lab-only.
// Both layouts still use the same pinned catalog, direct GIX images and BatchLocate.
internal sealed class V1HttpReader(V1HttpTransport client, int parallel, string mode)
{
    internal const int MaxRange = 16 << 20;
    internal const int MaxWave = 32 << 20;
    private static readonly IndexLimits Limits = new()
    {
        MaxSegments = SectionFile.MaxSections, MaxSegmentBytes = MaxRange, MaxViewBytes = 32 << 20
    };

    internal readonly record struct Wave(int FirstRequest, int Count, int Bytes);
    internal List<SectionRange> Ranges { get; } = [];
    internal List<Wave> Waves { get; } = [];
    internal long DirectoryBytes { get; private set; }
    internal int Staging { get; private set; }
    internal long Resident { get; private set; }
    internal long Verified { get; private set; }
    internal long Opens { get; private set; }

    private async Task<(IndexCatalog Catalog, V1HttpTransport.VersionPin? Version)> DirectoryAsync(
        CatalogId id, SectionId pin, CancellationToken ct)
    {
        Memory<byte> raw;
        V1HttpTransport.VersionPin? version = null;
        if (mode == "direct")
        {
            const int limit = IndexWire.Header + IndexWire.Footer + SectionFile.MaxSections * IndexWire.SlotBytes;
            (_, raw) = await client.ReadAsync(-1, id.Value.ToHexLower() + ".gic", null, default, null, ct, limit);
        }
        else
        {
            string name = pin.Value.ToHexLower() + ".e2";
            var header = new byte[IndexWire.Header];
            (version, _) = await client.ReadAsync(-2, name, 0, header, null, ct);
            int size = SectionFile.DirectorySize(header, version.Total, pin, id);
            raw = new byte[size];
            await client.ReadAsync(-1, name, header.Length, raw, version, ct);
        }
        if (!MemoryMarshal.TryGetArray((ReadOnlyMemory<byte>)raw, out var data))
            throw new InvalidOperationException("Expected an array-backed directory.");
        using var stream = new MemoryStream(data.Array!, data.Offset, data.Count, writable: false);
        var catalog = IndexCatalog.Open(stream, id, Limits, ct);
        DirectoryBytes = catalog.Bytes + (version == null ? 0 : IndexWire.Header);
        return (catalog, version);
    }

    private void Plan(GlobalIndex view, long[] starts, ReadOnlySpan<ChunkObjectKey> queries, CancellationToken ct)
    {
        int first = 0, bytes = 0;
        for (int i = 0; i < starts.Length;)
        {
            ct.ThrowIfCancellationRequested();
            if (!view.NeedsLaterImage(i, queries))
            {
                ++i;
                continue;
            }
            var part = SectionFile.Plan(view, starts, i, queries, MaxRange, mode == "joined" ? 8 : 1);
            if (Ranges.Count - first == parallel || part.Bytes > MaxWave - bytes)
            {
                Waves.Add(new(first, Ranges.Count - first, bytes));
                first = Ranges.Count;
                bytes = 0;
            }
            Ranges.Add(mode == "direct" ? part with { Offset = 0 } : part);
            bytes += checked((int)part.Bytes);
            Staging = Math.Max(Staging, bytes);
            i += part.Count;
        }
        if (bytes != 0) Waves.Add(new(first, Ranges.Count - first, bytes));
    }

    private async Task FetchAsync(Wave wave, byte[] arena, IndexCatalog catalog, string name,
        V1HttpTransport.VersionPin? version, CancellationToken ct)
    {
        using var peers = CancellationTokenSource.CreateLinkedTokenSource(ct);
        ExceptionDispatchInfo? error = null;
        var tasks = new Task[wave.Count];
        int cursor = 0;
        for (int i = 0; i < tasks.Length; ++i)
        {
            var r = Ranges[wave.FirstRequest + i];
            int bytes = checked((int)r.Bytes);
            tasks[i] = TransferAsync(r, arena.AsMemory(cursor, bytes));
            cursor += bytes;
        }
        // Every writer must stop before any bytes are consumed, released or reused.
        await Task.WhenAll(tasks);
        ct.ThrowIfCancellationRequested();
        error?.Throw();

        async Task TransferAsync(SectionRange r, Memory<byte> destination)
        {
            try
            {
                if (version == null)
                {
                    var path = catalog.Entries[r.First].Segment.Id.Value.ToHexLower() + ".gix";
                    await client.ReadAsync(r.First, path, null, destination, null, peers.Token);
                }
                else await client.ReadAsync(r.First, name, r.Offset, destination, version, peers.Token);
            }
            catch (Exception ex)
            {
                if (Interlocked.CompareExchange(ref error, ExceptionDispatchInfo.Capture(ex), null) == null)
                    peers.Cancel();
            }
        }
    }

    internal async Task BatchLocateAsync(CatalogId id, SectionId pin, ChunkObjectKey[] queries,
        Action<int, IndexHit> emit, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (parallel is < 1 or > 4 || mode is not ("direct" or "e2" or "joined") || DirectoryBytes != 0)
            throw new InvalidOperationException("Expected a fresh HTTP reader with a bounded policy.");
        for (int i = 1; i < queries.Length; ++i)
            if (IndexOrder.Compare(queries[i - 1], queries[i]) >= 0)
                throw new ArgumentException("Expected sorted, distinct keys.", nameof(queries));

        var (catalog, version) = await DirectoryAsync(id, pin, ct);
        var starts = new long[catalog.Entries.Length];
        long length = SectionFile.Layout(catalog, starts);
        if (version != null && length != version.Total) throw new InvalidDataException("Incorrect E2 extent.");
        int cursor = 0, request = 0, child = 0, stop = 0, available = 0;
        byte[] arena = [];
        var view = new GlobalIndex(Limits, catalog, Open);
        Plan(view, starts, queries, ct);
        ct.ThrowIfCancellationRequested();
        arena = GC.AllocateUninitializedArray<byte>(Staging);
        string name = pin.Value.ToHexLower() + ".e2";
        int begin = 0;
        foreach (var wave in Waves)
        {
            ct.ThrowIfCancellationRequested();
            await FetchAsync(wave, arena, catalog, name, version, ct);
            cursor = 0;
            available = wave.Bytes;
            stop = wave.FirstRequest + wave.Count;
            var tail = Ranges[stop - 1];
            var last = catalog.Entries[tail.First + tail.Count - 1].Segment;
            var bound = new ChunkObjectKey(last.Suite, new(last.Last));
            int end = begin;
            while (end < queries.Length && (stop == Ranges.Count || IndexOrder.Compare(queries[end], bound) <= 0))
                ++end;
            try
            {
                view.BatchLocate(queries.AsSpan(begin, end - begin), (i, hit) => emit(begin + i, hit), ct);
            }
            finally
            {
                Resident = view.ResidentImageBytes;
                Verified = view.BytesOpened;
                Opens = view.SegmentsOpened;
            }
            if (cursor != wave.Bytes || request != stop || child != 0)
                throw new InvalidDataException("HTTP wave and verified images differ.");
            begin = end;
        }
        ct.ThrowIfCancellationRequested();

        Stream Open(int slot)
        {
            if (request >= stop || Ranges[request].First + child != slot)
                throw new InvalidDataException("Unexpected HTTP section.");
            int bytes = checked((int)catalog.Entries[slot].Segment.Bytes);
            if (bytes > available - cursor) throw new InvalidDataException("GIX exceeds the current wave.");
            var stream = new MemoryStream(arena, cursor, bytes, writable: false);
            cursor += bytes;
            if (++child == Ranges[request].Count)
            {
                ++request;
                child = 0;
            }
            return stream;
        }
    }
}
