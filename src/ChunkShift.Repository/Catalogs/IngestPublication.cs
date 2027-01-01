using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal sealed partial class RepositoryStore
{
    private sealed record IngestSources(PackDescriptor[] Packs, long MaxDecodedBytes);

    // Normal ingest names logical objects. Explicit PublishAsync continues
    // to name physical placements, including deliberate alternate copies.
    // Only the expected descriptors cross this boundary. Paths, locations
    // and counters returned by the producer cannot establish membership.
    internal Task<PublicationResult> PublishIngestAsync(string name, RepositoryHead? expected,
        PackIngestResult batch, IEnumerable<string>? manifests = null, int maxAttempts = 8,
        PackSetLimits? budget = null, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        ArgumentNullException.ThrowIfNull(batch);
        budget ??= new();
        budget.Validate();
        int declared = batch.Packs.Count;
        if ((uint)declared > (uint)budget.MaxPacks)
            throw new PackLimitException("Invalid ingest pack count.");
        var plan = PrepareAppend(name, batch.Packs, manifests, maxAttempts, declared, ct);
        long frames = 0, bytes = 0;
        foreach (var pack in plan.Inputs.Values)
        {
            ct.ThrowIfCancellationRequested();
            Limits.CheckTotals(bytes, frames, pack);
            frames += pack.FrameCount;
            bytes += pack.PhysicalBytes;
            if (frames > budget.MaxLocations || frames * PackLayout.IndexStride > budget.MaxIndexBytes ||
                bytes > budget.MaxPhysicalBytes)
                throw new PackLimitException("Ingest input exceeds the publication budget.");
        }
        plan.Ingest = new(plan.Inputs.Values.ToArray(), Math.Min(budget.MaxDecodedBytes, Limits.Index.MaxDecodedBytes));
        return UpdateAsync(name, expected, Change.Append, plan, maxAttempts, ct);
    }

    // StageAsync runs again after a lost CAS. Start from the original immutable
    // sources, never the filtered subset from a different generation.
    private async Task SelectIngestAsync(AppendPlan plan, IngestSources sources, CatalogGeneration? basis,
        CancellationToken ct)
    {
        plan.Inputs.Clear();
        using var view = basis == null ? null : Open(basis.Head, ct);
        // Even a structurally valid negative lookup could hide a retained
        // key. Require exact projection against verified pack truth first.
        if (view != null) await view.VerifyAsync(ct).ConfigureAwait(false);

        // A single PackIndex already enforces distinct keys. Bound the
        // cross-pack set by the finite input budget, independent of history.
        HashSet<ChunkObjectKey>? seen = sources.Packs.Length > 1 ? [] : null;
        long remaining = sources.MaxDecodedBytes;
        foreach (var pack in sources.Packs)
        {
            ct.ThrowIfCancellationRequested();
            if (view?.Root.Find(pack.PackId) is { } existing && existing != pack)
                throw new InvalidDataException("Ingest conflicts with a retained PackId.");
            using var input = PublicationFiles.Read(_files.PackPath(pack.PackId));
            var limits = Limits.Index.Pack with { MaxDecodedBytes = Math.Min(remaining, Limits.Index.Pack.MaxDecodedBytes) };
            var verified = await PackVerification.VerifyAsync(input, limits, pack, view != null, ct, batchReads: true)
                .ConfigureAwait(false);
            remaining -= verified.Index.DecodedBytes;
            if (seen != null)
            {
                for (int i = 0; i < pack.FrameCount; ++i)
                {
                    ct.ThrowIfCancellationRequested();
                    if (!seen.Add(verified.Index.At(i).Key))
                        throw new InvalidDataException("Repeated logical key in one ingest operation.");
                }
            }

            if (view == null)
            {
                Include(plan, pack);
                continue;
            }

            var reused = new bool[pack.FrameCount];
            int matches = await MatchIngestAsync(plan, view, verified.Index, reused, ct).ConfigureAwait(false);
            if (matches == pack.FrameCount) continue;
            Include(plan, matches == 0 ? pack : await CopyMissingAsync(verified, reused, ct).ConfigureAwait(false));
        }
    }

    private void Include(AppendPlan plan, PackDescriptor pack)
    {
        if (plan.Inputs.TryGetValue(pack.PackId, out var prior))
        {
            if (prior != pack) throw new InvalidDataException("Conflicting ingest descriptor.");
            return;
        }
        Limits.Size(plan.Inputs.Count + 1, plan.Paths.Count);
        plan.Inputs.Add(pack.PackId, pack);
    }

    private async Task<int> MatchIngestAsync(AppendPlan plan, RepositoryReadView view, PackIndex incoming,
        bool[] reused, CancellationToken ct)
    {
        var keys = new ChunkObjectKey[Math.Min(1024, incoming.FrameCount)];
        var owners = new List<IndexHit>(keys.Length);
        int matches = 0;
        for (int start = 0; start < incoming.FrameCount; start += keys.Length)
        {
            ct.ThrowIfCancellationRequested();
            int count = Math.Min(keys.Length, incoming.FrameCount - start);
            for (int i = 0; i < count; ++i) keys[i] = incoming.At(start + i).Key;
            Array.Sort(keys, 0, count, IngestOrder);
            owners.Clear();
            int last = -1;
            view.BatchLocate(keys.AsSpan(0, count), (query, hit) =>
            {
                if ((uint)query >= (uint)count || query < last || hit.Frame.Key != keys[query])
                    throw new InvalidDataException("Incorrect ingest lookup result.");
                if (query == last) return;
                last = query;
                owners.Add(hit);
            }, ct);

            // One fully verified owner suffices. Other intentional copies
            // remain exactly where they are. Hold just one reader at a time.
            owners.Sort(static (a, b) => IndexOrder.Compare(a.Pack.PackId.Value, b.Pack.PackId.Value));
            for (int i = 0; i < owners.Count;)
            {
                var pack = owners[i].Pack;
                Include(plan, pack); // force a second physical check inside final admission
                using var owner = await view.OpenPackAsync(pack.PackId, ct).ConfigureAwait(false);
                do
                {
                    var hit = owners[i++];
                    if (!incoming.TryLocate(hit.Frame.Key, out var source) || source.RawLength != hit.Frame.RawLength)
                        throw new InvalidDataException("Ingest key or length mismatch.");
                    var bytes = await incoming.ReadVerifiedFrameAsync(source.Key, source.RawLength, ct).ConfigureAwait(false);
                    var prior = await owner.ReadAsync(hit, source.RawLength, ct).ConfigureAwait(false);
                    if (!bytes.AsSpan().SequenceEqual(prior))
                        throw new InvalidDataException("Ingest bytes conflict with a retained key.");
                    reused[source.Ordinal] = true;
                    ++matches;
                } while (i < owners.Count && owners[i].Pack == pack);
            }
        }
        return matches;
    }

    private static readonly IComparer<ChunkObjectKey> IngestOrder = Comparer<ChunkObjectKey>.Create(IndexOrder.Compare);

    private async Task<PackDescriptor> CopyMissingAsync(PackVerification source, bool[] reused, CancellationToken ct)
    {
        var limits = Limits.Index.Pack;
        using var file = new PackFile(_files.DirectoryPath);
        file.Create();
        using var writer = new PackWriter(file.Output, source.Descriptor.HashSuite, limits, limits.MaxPhysicalBytes);
        long expected = source.Descriptor.PhysicalBytes;
        for (int i = 0; i < reused.Length; ++i)
        {
            ct.ThrowIfCancellationRequested();
            if (reused[i])
            {
                expected -= PackLayout.IndexStride + (long)source.Index.At(i).StoredLength;
                continue;
            }
            await source.CopyFrameAsync(i, writer, ct).ConfigureAwait(false);
            _files.Signal(PublicationPoint.FrameCopied);
        }
        var result = await writer.CompleteAsync(ct).ConfigureAwait(false);
        if (result.PhysicalBytes != expected) throw new InvalidDataException("Unexpected filtered ingest size.");
        await file.SealAsync(result, limits, ct).ConfigureAwait(false);
        await file.PromoteAsync(limits, ct).ConfigureAwait(false);
        return result;
    }
}
