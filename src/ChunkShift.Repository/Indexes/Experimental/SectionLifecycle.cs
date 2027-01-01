namespace ChunkShift.Repository.Indexes.Experimental;

internal sealed partial class SectionFile
{
    // Private candidate staging only. No local head or repository ref can name
    // this envelope. Reopen with both pins and run full admission before use.
    internal static async Task<(IndexBuild Build, SectionId Pin)> RebuildAsync(IndexStore target,
        IEnumerable<IndexSource> sources, CatalogId? parent = null, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        using var spool = new Spool(target, ct);
        // Even a sparse alternate costs 34 bytes. Bound the retained set
        // before spilling it, then check exact extents during emission.
        var limits = target.Limits with
        {
            MaxLocations = Math.Min(target.Limits.MaxLocations, MaxBytes / 34),
            MaxSegments = Math.Min(target.Limits.MaxSegments, MaxSections),
            MaxSegmentBytes = Math.Min(target.Limits.MaxSegmentBytes, MaxImageBytes)
        };
        var build = await IndexRebuilder.BuildAsync(limits, sources, parent, spool.Append, ct)
            .ConfigureAwait(false);
        var pin = Create(build.Catalog, target.Limits, spool.Open, target.DirectoryPath, ct);
        return (build with { PeakTemporaryBytes = Math.Max(build.PeakTemporaryBytes, spool.PeakBytes) }, pin);
    }

    // Treat the additions as bounded L0 inputs without changing either
    // envelope. The parent of the result is the same logical overlay as A.
    // Return null for an entirely repeated addition. Never invent a new pin.
    internal (IndexCompaction Merge, SectionId Pin)? Compact(SectionFile additions, IndexStore target,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        var limits = target.Limits;
        if (Catalog.Entries[0].Segment.Suite != additions.Catalog.Entries[0].Segment.Suite)
            throw new InvalidDataException("E2 compaction requires one hash suite.");
        var overlay = IndexRebuilder.Overlay(Catalog, additions.Catalog, limits, ct);
        if (overlay.Id == Catalog.Id) return null;

        var inputs = new Dictionary<SegmentId, (SectionFile File, int Slot)>();
        Register(this);
        Register(additions);
        using var spool = new Spool(target, ct);
        var merge = IndexRebuilder.Merge(overlay, limits, OpenInput, s => spool.Append(s, 0), ct);
        // Retained ranges still occupy bytes in the new immutable envelope.
        // Recheck them against the pins, including ranges outside the merge.
        var pin = Create(merge.Catalog, limits, id => spool.Contains(id) ? spool.Open(id) : OpenInput(id),
            target.DirectoryPath, ct);
        return (merge, pin);

        void Register(SectionFile file)
        {
            for (int i = 0; i < file.Catalog.Entries.Length; ++i)
                inputs.TryAdd(file.Catalog.Entries[i].Segment.Id, (file, i));
        }

        Stream OpenInput(SegmentId id)
        {
            var (file, slot) = inputs[id];
            return file.OpenImage(slot);
        }
    }

    // The GIC precedes the bodies and depends on every output digest. Hold
    // only offsets in memory. Charge the anonymous scratch file alongside
    // live external-sort runs. No flush to durable storage before final seal.
    private sealed class Spool(IndexStore target, CancellationToken ct) : IDisposable
    {
        private readonly FileStream _file = new(Path.Combine(target.DirectoryPath, $"{Guid.NewGuid():N}.tmp"),
            FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None, 1, FileOptions.DeleteOnClose);
        private readonly Dictionary<SegmentId, (long Start, long Size)> _images = [];

        internal long PeakBytes { get; private set; }

        internal bool Append(IndexSegment image, long sortBytes)
        {
            ct.ThrowIfCancellationRequested();
            var d = image.Descriptor;
            long start = _file.Position;
            long framing = 2L * IndexWire.Header + IndexWire.Footer + (_images.Count + 1L) * IndexWire.SlotBytes;
            if (_images.Count >= MaxSections || d.Bytes > MaxImageBytes ||
                d.Bytes > MaxBytes - framing - start || d.Bytes > target.Limits.MaxTemporaryBytes - sortBytes - start)
                throw new IndexLimitException("E2 output or shared scratch limit exceeded.");
            PeakBytes = Math.Max(PeakBytes, sortBytes + start + d.Bytes);
            _images.Add(d.Id, (start, d.Bytes));
            image.WriteTo(_file);
            return true;
        }

        internal bool Contains(SegmentId id) => _images.ContainsKey(id);

        internal Slice Open(SegmentId id)
        {
            var (start, size) = _images[id];
            return new Slice(_file.SafeFileHandle, _file.Length, start, size);
        }

        public void Dispose() => _file.Dispose();
    }
}
