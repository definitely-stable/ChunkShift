using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Placement;

// The caller accounts for the repository's already committed and reserved
// duplication. All zeroes means strict physical deduplication.
internal readonly record struct LocalityBudget(long MaxExtraPhysicalBytes, long ExtraBytesInUse,
    int MaxAlternateCopiesPerChunk, int RequestCostBytes);

internal readonly record struct LocalityScore(int UniqueChunks, int PhysicalCopies, int Packs,
    int PhysicalRanges, int CoalescedRanges, int Requests, int LogicalBytes, long FetchedBytes, long GapBytes);

internal sealed record LocalityTrial(RepositoryHead Basis, PackDescriptor Candidate, LocalityScore Before,
    LocalityScore After, long SavedTransferCostBytes, bool WithinBudget)
{
    internal bool Recommend => WithinBudget && SavedTransferCostBytes > Candidate.PhysicalBytes;
}

/// <summary>Advisory repack analysis. Never publishes, retires, or authorizes deletion.</summary>
internal static class Locality
{
    // One observed restore window, including repeated occurrences. Compare the
    // normal greedy reader plan with a verified, not-yet-active alternate pack.
    // Every proposed row must be charged and already have a live copy.
    internal static LocalityTrial Compare(RepositoryReadView view, ReadOnlySpan<ChunkSlice> slices,
        PackVerification candidate, LocalityBudget budget = default, int gapBytes = 0,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        if (budget.MaxExtraPhysicalBytes < 0 || budget.ExtraBytesInUse < 0 ||
            budget.MaxAlternateCopiesPerChunk < 0 || budget.RequestCostBytes < 0)
            throw new ArgumentOutOfRangeException(nameof(budget));

        var descriptor = candidate.Descriptor;
        var policy = new FetchPolicy(GapBytes: gapBytes);
        policy.Validate();
        var window = new FetchWindow(slices);
        var keys = window.Occurrences.Keys.ToArray();
        if (!candidate.MatchedExpected || descriptor.FrameCount <= 0 || descriptor.FrameCount > keys.Length ||
            view.Root.Find(descriptor.PackId) != null)
            throw new InvalidDataException("Expected a distinct pinned alternate pack for this window.");

        var limits = view.Limits;
        limits.Index.CheckPack(descriptor);
        limits.CheckTotals(view.Root.PhysicalBytes, view.Root.Locations, descriptor);
        limits.Size(view.Root.Packs.Count + 1, view.Root.Manifests.Count);
        var decoded = new Dictionary<PackId, long>();
        var order = Comparer<ChunkObjectKey>.Create(IndexOrder.Compare);
        Array.Sort(keys, order);
        var packs = new Dictionary<PackId, FetchCandidate>();
        var copies = new int[keys.Length];
        int total = 0;

        void Add(PackDescriptor pack, PackLocation frame)
        {
            if (++total > FetchPolicy.MaximumCandidates || frame.StoredLength is <= 0 or > VerifiedPackSession.WindowBytes ||
                !window.Occurrences.TryGetValue(frame.Key, out var uses) || uses[0].RawLength != frame.RawLength)
                throw new InvalidDataException("Unexpected location or oversized locality window.");
            VerifiedRangeReader.ChargeRangeFrame(limits.Index.Pack, decoded, pack.PackId, frame);
            if (!packs.TryGetValue(pack.PackId, out var source))
            {
                if (packs.Count == FetchPolicy.MaximumSources)
                    throw new InvalidDataException("Split the locality window into fewer source packs.");
                var identity = new RangePack(view.Generation.Head.Id.Value, pack.PackId.Value,
                    pack.PackDigest.Value, pack.HashSuite, pack.PhysicalBytes, pack.FrameCount);
                packs.Add(pack.PackId, source = new(identity, null, []));
            }
            source.Frames.Add(new(frame.Key, frame.Ordinal, frame.Offset, frame.RawLength, frame.StoredLength,
                frame.Crc32C, (ushort)frame.Encoding));
        }

        view.BatchLocate(keys, (i, hit) =>
        {
            if (hit.Frame.Key != keys[i]) throw new InvalidDataException("Unexpected locality key.");
            ++copies[i];
            Add(hit.Pack, hit.Frame);
        }, ct);
        if (copies.Contains(0)) throw new KeyNotFoundException("Missing reachable key before repack.");
        foreach (var source in packs.Values)
            source.Frames.Sort(static (a, b) => a.Offset.CompareTo(b.Offset));

        var before = Measure();
        bool fits = descriptor.PhysicalBytes <= budget.MaxExtraPhysicalBytes - budget.ExtraBytesInUse;
        for (int ordinal = 0; ordinal < descriptor.FrameCount; ++ordinal)
        {
            var frame = candidate.Index.At(ordinal);
            Add(descriptor, frame);
            int i = Array.BinarySearch(keys, frame.Key, order);
            // New alternate count = existing total count, including its primary.
            limits.Index.CheckSegment(1, copies[i], copies[i] + 1);
            fits &= copies[i] <= budget.MaxAlternateCopiesPerChunk;
        }
        var after = Measure();
        ct.ThrowIfCancellationRequested();
        long saved = (before.Requests - after.Requests) * (long)budget.RequestCostBytes
            + before.FetchedBytes - after.FetchedBytes;
        return new(view.Generation.Head, descriptor, before, after, saved, fits);

        LocalityScore Measure()
        {
            var sources = packs.Values.ToArray();
            Array.Sort(sources, static (a, b) => IndexOrder.Compare(a.Pack.Id, b.Pack.Id));
            var plans = window.Select(sources, policy, [], ct);
            long fetched = 0, stored = 0;
            int ranges = 0, contiguous = 0, requests = 0;
            foreach (var plan in plans)
            {
                long end = -1;
                ranges += plan.Ranges.Length;
                foreach (var range in plan.Ranges)
                {
                    fetched += range.Length;
                    requests += 1 + (range.Length - 1) / policy.RequestBytes;
                    foreach (var frame in range.Frames)
                    {
                        if (frame.Offset != end) ++contiguous;
                        end = frame.Offset + frame.StoredLength;
                        stored += frame.StoredLength;
                    }
                }
            }
            return new(keys.Length, total, plans.Length, contiguous, ranges, requests,
                window.OutputBytes, fetched, fetched - stored);
        }
    }

    // Consume an external sorted, distinct mark stream without a repository-sized
    // live set. Failure (including a corrupt chosen survivor) vetoes the proposal.
    internal static async Task VerifySurvivorsAsync(RepositoryReadView view, IEnumerable<RestoreRequest> live,
        IReadOnlySet<PackId> retiring, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(retiring);
        ct.ThrowIfCancellationRequested();
        var keys = new ChunkObjectKey[VerifiedPackSession.WindowRequests];
        var lengths = new int[keys.Length];
        var survivors = new IndexHit[keys.Length];
        var byPack = Comparer<IndexHit>.Create(static (a, b) =>
            IndexOrder.Compare(a.Pack.PackId.Value, b.Pack.PackId.Value));
        ChunkObjectKey? prior = null;
        using var input = live.GetEnumerator();
        while (true)
        {
            int count = 0;
            while (count < keys.Length && input.MoveNext())
            {
                ct.ThrowIfCancellationRequested();
                var item = input.Current;
                if (item.RawLength < 0 || item.Key.HashSuite == null ||
                    prior is { } old && IndexOrder.Compare(old, item.Key) >= 0)
                    throw new InvalidDataException("Expected sorted, distinct live keys with lengths.");
                prior = keys[count] = item.Key;
                lengths[count++] = item.RawLength;
            }

            ct.ThrowIfCancellationRequested();
            if (count == 0) return;
            Array.Clear(survivors);
            int remaining = count;
            view.BatchLocate(keys.AsSpan(0, count), (i, hit) =>
            {
                if (hit.Frame.Key != keys[i] || hit.Frame.RawLength != lengths[i])
                    throw new InvalidDataException("Reachable key or length disagrees with the index.");
                if (survivors[i].Pack.HashSuite == null && !retiring.Contains(hit.Pack.PackId))
                {
                    survivors[i] = hit;
                    --remaining;
                }
            }, ct);

            if (remaining != 0) throw new InvalidDataException("No survivor for a reachable key.");

            // Verify each chosen pack only once per bounded window.
            Array.Sort(survivors, 0, count, byPack);
            for (int i = 0; i < count;)
            {
                var id = survivors[i].Pack.PackId;
                using var reader = await view.OpenPackAsync(id, ct).ConfigureAwait(false);
                do
                {
                    var hit = survivors[i++];
                    await reader.ReadAsync(hit, hit.Frame.RawLength, ct).ConfigureAwait(false);
                }
                while (i < count && survivors[i].Pack.PackId == id);
            }
            ct.ThrowIfCancellationRequested();
            if (count < keys.Length) return;
        }
    }
}
