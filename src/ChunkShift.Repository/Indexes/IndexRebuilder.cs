using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Indexes;

internal sealed record IndexBuild(IndexCatalog Catalog, int Packs, long PhysicalBytes, long DecodedBytes,
    int Runs, long SpillBytesWritten, long PeakTemporaryBytes, int PeakRunReaders);

internal sealed record IndexCompaction(IndexCatalog Catalog, int Inputs, int Outputs, long BytesRead, long BytesWritten);

/// <summary>Stage immutable generations. Only an explicit conditional head update can select one.</summary>
internal static class IndexRebuilder
{
    internal static Task<IndexBuild> RebuildAsync(IndexStore store, IEnumerable<IndexSource> sources,
        CatalogId? parent = null, CancellationToken ct = default) =>
        RebuildAsync(store, sources, parent, null, ct);

    internal static async Task<IndexBuild> RebuildAsync(IndexStore store, IEnumerable<IndexSource> sources,
        CatalogId? parent, long? expectedLocations, CancellationToken ct)
    {
        ArgumentNullException.ThrowIfNull(store);
        // A repository already knows the exact frame count from its
        // descriptors. Size the run to it, but still verify every pack.
        var limits = expectedLocations is long rows ? store.Limits.ForSort(rows) : store.Limits;
        var build = await BuildAsync(limits, sources, parent, (s, _) => store.Put(s, ct), ct).ConfigureAwait(false);
        if (expectedLocations.HasValue && build.Catalog.Locations != expectedLocations.Value)
            throw new InvalidDataException("Verified location count differs from the requested projection.");
        store.Put(build.Catalog, ct);
        return build;
    }

    // One pack verifier, external sort and segment encoder for both physical layouts.
    internal static async Task<IndexBuild> BuildAsync(IndexLimits limits, IEnumerable<IndexSource> sources,
        CatalogId? parent, Func<IndexSegment, long, bool> install, CancellationToken ct)
    {
        ArgumentNullException.ThrowIfNull(sources);
        limits.Validate();
        ct.ThrowIfCancellationRequested();
        var packs = new Dictionary<PackId, PackDescriptor>();
        long physical = 0, decoded = 0, locations = 0;
        using var sort = new LocationSort(limits, ct);
        foreach (var source in sources)
        {
            ct.ThrowIfCancellationRequested();
            if (packs.Count >= limits.MaxPacks) throw new IndexLimitException("Too many retained packs.");
            if (!string.Equals(Path.GetExtension(source.Path), ".pack", StringComparison.Ordinal))
                throw new ArgumentException("Select only finalized .pack files.", nameof(sources));
            var remaining = limits.Pack with
            {
                MaxFrames = (int)Math.Min(limits.Pack.MaxFrames, limits.MaxLocations - locations),
                MaxPhysicalBytes = Math.Min(limits.Pack.MaxPhysicalBytes, limits.MaxPhysicalBytes - physical),
                MaxDecodedBytes = Math.Min(limits.Pack.MaxDecodedBytes, limits.MaxDecodedBytes - decoded)
            };
            // Full logical and physical verification, including the optional
            // trusted digest. Neither a filename nor an opened self-index suffices.
            using var file = new FileStream(source.Path, FileMode.Open, FileAccess.Read, FileShare.Read,
                1, FileOptions.Asynchronous | FileOptions.RandomAccess);
            var verified = await PackVerification.VerifyAsync(file, remaining, source.Expected,
                prepareCopy: false, ct, batchReads: true).ConfigureAwait(false);
            var descriptor = verified.Descriptor;
            if (!packs.TryAdd(descriptor.PackId, descriptor))
                throw new InvalidDataException("Repeated PackId in retained pack set.");
            physical += descriptor.PhysicalBytes;
            decoded += verified.Index.DecodedBytes;
            locations += descriptor.FrameCount;
            for (int i = 0; i < descriptor.FrameCount; ++i)
            {
                ct.ThrowIfCancellationRequested();
                sort.Add(new(descriptor.PackId, verified.Index.At(i)));
            }
        }

        var output = new SegmentOutput(limits, packs, s => install(s, sort.LiveBytes), ct);
        sort.Finish(output.Add);
        var catalog = IndexCatalog.Create(output.Complete().ToArray(), parent, limits);
        if (catalog.Locations != locations) throw new InvalidDataException("Lost locations during rebuild.");
        return new(catalog, packs.Count, physical, decoded, sort.RunsWritten, sort.BytesWritten,
            sort.PeakBytes, sort.PeakReaders);
    }

    // The caller supplies the winning parent explicitly on every rebase.
    // Reusing the same segment is a no-op, not another active location.
    internal static IndexCatalog AddDelta(IndexStore store, CatalogId parent, CatalogId additions,
        CancellationToken ct = default)
    {
        var current = store.OpenCatalog(parent, ct);
        var delta = store.OpenCatalog(additions, ct);
        var result = Overlay(current, delta, store.Limits, ct);
        if (result.Id != parent) store.Put(result, ct);
        return result;
    }

    internal static IndexCatalog Overlay(IndexCatalog current, IndexCatalog delta, IndexLimits limits,
        CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var prior = new Dictionary<SegmentId, SegmentDescriptor>();
        foreach (var entry in current.Entries) prior.Add(entry.Segment.Id, entry.Segment);
        var combined = new List<SegmentSlot>();
        foreach (var entry in delta.Entries)
        {
            ct.ThrowIfCancellationRequested();
            if (AlreadyPresent(prior, entry.Segment)) continue;
            if (combined.Count >= limits.MaxDeltas || combined.Count >= limits.MaxSegments - current.Entries.Length)
                throw new IndexLimitException("Delta exceeds catalog limits.");
            combined.Add(new(0, entry.Segment));
        }
        if (combined.Count == 0) return current;
        combined.AddRange(current.Entries);
        return IndexCatalog.Create(combined.ToArray(), current.Id, limits);
    }

    private static bool AlreadyPresent(Dictionary<SegmentId, SegmentDescriptor> prior, SegmentDescriptor d)
    {
        if (!prior.TryGetValue(d.Id, out var existing)) return false;
        if (existing != d) throw new InvalidDataException("Conflicting segment descriptors.");
        return true;
    }

    // Refine stable ranges in place in the ordering, never in the store.
    // Leave L0 alone: each additional delta would consume a live reader.
    internal static IndexCompaction Partition(IndexStore store, CatalogId parent, CancellationToken ct = default)
    {
        var current = store.OpenCatalog(parent, ct);
        if (store.Limits.StableTargetBytes is not { } target) return new(current, 0, 0, 0, 0);
        var slots = new List<SegmentSlot>();
        var seen = new Dictionary<SegmentId, SegmentDescriptor>();
        long read = 0, written = 0;
        int inputs = 0, outputs = 0;
        foreach (var slot in current.Entries)
        {
            ct.ThrowIfCancellationRequested();
            var d = slot.Segment;
            if (slot.Level == 0 || d.Keys == 1 || d.Bytes <= target)
            {
                Add(slot);
                continue;
            }

            var source = store.OpenSegment(d, ct);
            read += d.Bytes;
            ++inputs;
            source.Partition(target, store.Limits, segment =>
            {
                if (!Add(new(slot.Level, segment.Descriptor))) return;
                ++outputs;
                if (store.Put(segment, ct)) written += segment.Descriptor.Bytes;
            }, ct);
        }
        if (inputs == 0) return new(current, 0, 0, 0, 0);
        var next = IndexCatalog.Create(slots.ToArray(), parent, store.Limits);
        store.Put(next, ct);
        return new(next, inputs, outputs, read, written);

        bool Add(SegmentSlot slot)
        {
            // An identical slice on an earlier level already has priority.
            var d = slot.Segment;
            if (AlreadyPresent(seen, d)) return false;
            seen.Add(d.Id, d);
            if (slots.Count == store.Limits.MaxSegments)
                throw new IndexLimitException("Partitioning exceeds the catalog slot budget.");
            slots.Add(slot);
            return true;
        }
    }

    // If tiny overlapping deltas fill L0, first try a single replacement
    // slot. All incoming slots must fit at once. Explicit compaction always
    // follows the usual L0 + L1 policy.
    internal const int SmallAppendRows = 4096;

    internal static IndexCatalog? TryFold(IndexStore store, IndexCatalog basis, int active,
        IndexCatalog incoming, long free, CancellationToken ct)
    {
        var limits = store.Limits;
        var entries = basis.Entries;
        var added = incoming.Entries;
        if (active < 2 || active == entries.Length || entries[active].Level != 1 ||
            incoming.Locations > SmallAppendRows || added.Length >= limits.MaxDeltas ||
            added.Length >= limits.MaxSegments - (entries.Length - active))
            return null;

        var suite = entries[0].Segment.Suite;
        int count = 0;
        bool overlap = false;
        foreach (var slot in entries[..active])
        {
            var d = slot.Segment;
            if (d.Suite != suite || d.Keys + d.Extras > SmallAppendRows - count) return null;
            count += d.Keys + d.Extras;
            free += d.Bytes;
            if (!overlap) overlap = IntersectsStable(entries[active..], d);
        }
        if (!overlap || count > limits.MaxSegmentLocations) return null;
        foreach (var slot in added)
        {
            if (slot.Segment.Bytes > free) return null;
            free -= slot.Segment.Bytes;
        }

        var rows = new RebuiltLocation[count];
        var packs = new Dictionary<PackId, PackDescriptor>();
        int next = 0;
        foreach (var slot in entries[..active])
        {
            var image = store.OpenSegment(slot.Segment, ct);
            for (int i = 0; i < slot.Segment.Keys + slot.Segment.Extras; ++i)
            {
                var pack = image.PackForRow(i);
                if (!packs.TryAdd(pack.PackId, pack) && packs[pack.PackId] != pack)
                    throw new InvalidDataException("Conflicting pack in L0.");
                rows[next++] = new(pack.PackId, image.Frame(i));
            }
        }
        if (packs.Count > limits.MaxSegmentPacks) return null;
        Array.Sort(rows, IndexOrder.Compare);
        int keys = 1;
        for (int i = 1; i < rows.Length; ++i)
            if (rows[i].Frame.Key != rows[i - 1].Frame.Key) ++keys;
        if (IndexWire.SegmentBytes(keys, count - keys, packs.Count) > Math.Min(free, limits.MaxSegmentBytes))
            return null;
        var folded = IndexSegment.Create(rows, packs, limits, ct);
        var nextCatalog = IndexCatalog.Create([new(0, folded.Descriptor), .. entries[active..]], basis.Id, limits);
        store.Put(folded, ct);
        store.Put(nextCatalog, ct);
        return nextCatalog;
    }

    private static bool IntersectsStable(ReadOnlySpan<SegmentSlot> stable, SegmentDescriptor delta)
    {
        // Stable slots are ordered by suite and disjoint within L1.
        int lo = 0, hi = stable.Length;
        var first = new ChunkObjectKey(delta.Suite, new(delta.First));
        while (lo < hi)
        {
            int mid = lo + (hi - lo) / 2;
            var slot = stable[mid];
            if (slot.Level == 1 && IndexOrder.Compare(new(slot.Segment.Suite, new(slot.Segment.Last)), first) < 0)
                lo = mid + 1;
            else hi = mid;
        }
        return lo < stable.Length && stable[lo].Level == 1 && stable[lo].Segment.Suite == delta.Suite &&
            IndexOrder.Compare(stable[lo].Segment.First, delta.Last) <= 0;
    }

    // Merge the deltas and only the L1 ranges that intersect them. Unrelated
    // stable segments and every sealed payload pack retain their identity.
    internal static IndexCompaction Compact(IndexStore store, CatalogId parent, CancellationToken ct = default)
    {
        var current = store.OpenCatalog(parent, ct);
        var result = Merge(current, store.Limits, store.OpenImage, s => store.Put(s, ct), ct);
        if (result.Inputs != 0) store.Put(result.Catalog, ct);
        return result;
    }

    internal static IndexCompaction Merge(IndexCatalog current, IndexLimits limits, Func<SegmentId, Stream> open,
        Func<IndexSegment, bool> install, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        int deltas = 0;
        while (deltas < current.Entries.Length && current.Entries[deltas].Level == 0) ++deltas;
        if (deltas == 0) return new(current, 0, 0, 0, 0);

        var merge = new List<SegmentSlot>();
        var keep = new List<SegmentSlot>();
        foreach (var entry in current.Entries)
        {
            ct.ThrowIfCancellationRequested();
            bool selected = entry.Level == 0;
            if (entry.Level == 1)
            {
                foreach (var delta in current.Entries[..deltas])
                {
                    if (entry.Segment.Suite == delta.Segment.Suite &&
                        IndexOrder.Compare(entry.Segment.First, delta.Segment.Last) <= 0 &&
                        IndexOrder.Compare(entry.Segment.Last, delta.Segment.First) >= 0)
                    {
                        selected = true;
                        break;
                    }
                }
            }
            (selected ? merge : keep).Add(entry);
        }

        var mergedInputs = IndexCatalog.Create(merge.ToArray(), null, limits);
        var input = new GlobalIndex(limits, mergedInputs, i => open(mergedInputs.Entries[i].Segment.Id));
        var packs = new Dictionary<PackId, PackDescriptor>();
        long reserved = keep.Where(entry => entry.Level > 1).GroupBy(entry => entry.Level)
            .Sum(level => level.Max(entry => entry.Segment.Bytes));
        if (reserved > limits.MaxViewBytes ||
            keep.Any(slot => slot.Level == 1 && slot.Segment.Bytes > limits.MaxViewBytes - reserved))
            throw new IndexLimitException("Retained ranges exceed the read-view budget.");
        var output = new SegmentOutput(limits, packs, install, ct, reserved);
        int fence = 0;
        input.VisitAll(hit =>
        {
            // Do not form an output interval spanning an untouched L1
            // segment between two independent compaction windows.
            while (fence < keep.Count && keep[fence].Level == 1)
            {
                var untouched = keep[fence].Segment;
                if (IndexOrder.Compare(hit.Frame.Key, new(untouched.Suite, new(untouched.Last))) <= 0) break;
                output.Cut();
                ++fence;
            }
            if (packs.TryGetValue(hit.Pack.PackId, out var pack))
            {
                if (pack != hit.Pack) throw new InvalidDataException("Inconsistent PackId during compaction.");
            }
            else
            {
                if (packs.Count == limits.MaxPacks) throw new IndexLimitException("Too many compacted packs.");
                packs.Add(hit.Pack.PackId, hit.Pack);
            }
            output.Add(new(hit.Pack.PackId, hit.Frame));
        }, ct);
        var written = output.Complete();
        // Identical physical rows may already form this exact partition
        // in a deeper level. Never list that immutable object twice.
        var retained = keep.ToDictionary(slot => slot.Segment.Id, slot => slot.Segment);
        keep.AddRange(written.Where(slot => !AlreadyPresent(retained, slot.Segment)));
        keep.Sort(IndexOrder.ByRange);
        var next = IndexCatalog.Create(keep.ToArray(), current.Id, limits);
        return new(next, merge.Count, written.Count, input.BytesOpened, output.InstalledBytes);
    }
}
