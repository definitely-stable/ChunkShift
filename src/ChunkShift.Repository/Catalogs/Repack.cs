using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Collection;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal sealed partial class RepositoryStore
{
    // By default every retained frame is a root, even if no CSM mentions
    // it. Only an explicit manifest-closed policy can discard loose keys.
    // Other generations keep their original, independently protected packs.
    private async IAsyncEnumerable<ChunkObjectKey> MarkAsync(RepositoryRoot root, bool manifestsOnly,
        [EnumeratorCancellation] CancellationToken ct)
    {
        if (!manifestsOnly)
        {
            foreach (var pack in root.Packs)
            {
                using var input = PublicationFiles.Read(_files.PackPath(pack.PackId));
                var index = await PackReader.OpenAsync(input, Limits.Index.Pack, pack, false, ct).ConfigureAwait(false);
                for (int i = 0; i < pack.FrameCount; ++i)
                {
                    ct.ThrowIfCancellationRequested();
                    yield return index.At(i).Key;
                }
            }
            yield break;
        }
        if (root.Manifests.Count == 0)
            throw new InvalidOperationException("Manifest-only collection requires retained manifests.");
        var chunks = new ChunkInfo[4096];
        foreach (var manifest in root.Manifests)
        {
            using var input = await ManifestFiles.OpenAsync(_files, manifest, ct).ConfigureAwait(false);
            using var reader = await ManifestReader.OpenAsync(input, ct).ConfigureAwait(false);
            int count;
            while ((count = await reader.ReadAsync(chunks, ct).ConfigureAwait(false)) != 0)
                for (int i = 0; i < count; ++i)
                    yield return new(manifest.Suite, chunks[i].Id);
            if (reader.VerificationResult is not { IsValid: true } result ||
                result.Manifest.HashSuite != manifest.Suite || result.Manifest.ManifestId != manifest.Id ||
                result.Manifest.PhysicalLength != manifest.Bytes)
                throw new InvalidDataException("Invalid retained manifest.");
        }
    }

    internal Task<CollectionResult> RepackAsync(RepositoryHead expected,
        bool manifestsOnly = false, bool collapseAlternates = false, int runKeys = 65536,
        CancellationToken ct = default) =>
        RepackAsync("main", expected, manifestsOnly, collapseAlternates, runKeys, ct);

    internal Task<CollectionResult> RepackAsync(string name, RepositoryHead expected,
        bool manifestsOnly = false, bool collapseAlternates = false, int runKeys = 65536,
        CancellationToken ct = default) =>
        CollectAsync(name, expected, manifestsOnly, collapseAlternates, runKeys, false, null, ct);

    internal async Task<CollectionPlan> PlanRepackAsync(string name, RepositoryHead expected,
        bool manifestsOnly = false, bool collapseAlternates = false, int runKeys = 65536,
        CancellationToken ct = default) =>
        (await CollectAsync(name, expected, manifestsOnly, collapseAlternates, runKeys, true, null, ct)
            .ConfigureAwait(false)).Plan;

    internal Task<CollectionResult> RepackAsync(CollectionPlan preview, CancellationToken ct = default) =>
        CollectAsync(preview.Name, preview.Basis, preview.ManifestsOnly, preview.CollapseAlternates,
            preview.RunKeys, false, preview, ct);

    private async Task<CollectionResult> CollectAsync(string name, RepositoryHead expected,
        bool manifestsOnly, bool collapseAlternates, int runKeys, bool preview,
        CollectionPlan? approval, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        using var session = _files.PinRetention(out var policy);
        if (!policy.Names.Contains(name, StringComparer.Ordinal))
            throw new InvalidOperationException("Unregistered collection ref.");
        var refs = ObserveRefs(policy, ct);
        if (Head(name) != expected || approval != null &&
            (policy.Digest != approval.Policy || !refs.SequenceEqual(approval.Refs)))
            throw new PublicationConflictException("Stale collection basis.");
        using var workspace = RepackWorkspace.Create(_files, policy);
        var scoped = Limits with { Index = Limits.Index with { SortDirectory = workspace.DirectoryPath } };
        using var basis = new RepositoryStore(_files.DirectoryPath, scoped, _files.Signal).Open(expected, ct);
        long scrubPeak = await basis.ScrubAsync(ct).ConfigureAwait(false);
        using var marks = await LiveKeySet.CreateAsync(MarkAsync(basis.Root, manifestsOnly, ct),
            workspace.DirectoryPath, runKeys, ct, phase => _files.Signal(phase switch
            {
                "run" => PublicationPoint.MarkRun,
                "merge" => PublicationPoint.MarkMerge,
                "complete" => PublicationPoint.MarksReady,
                _ => throw new InvalidOperationException("Unknown marking checkpoint.")
            }), Limits.Index.MaxTemporaryBytes).ConfigureAwait(false);
        var remaining = scoped with
        {
            Index = scoped.Index with { MaxTemporaryBytes = Limits.Index.MaxTemporaryBytes - marks.Length }
        };
        var worker = new RepositoryStore(_files.DirectoryPath, remaining, _files.Signal);
        using var spool = new OrdinalPlan(workspace.Stage.Temp());
        var plan = worker.Plan(name, basis, policy, refs, manifestsOnly, collapseAlternates, runKeys,
            Limits.Index.MaxTemporaryBytes, scrubPeak, marks, spool, ct);
        _files.Signal(PublicationPoint.PlanReady);
        _files.CheckObservation(plan, ct);
        if (approval != null && !approval.SameDecision(plan))
            throw new PublicationConflictException("Collection plan changed. Review a new plan.");
        if (preview || plan.RetiringBytes == 0) return new(expected, plan);
        return await worker.ApplyAsync(plan, basis, marks, spool, workspace, ct).ConfigureAwait(false);
    }

    private CollectionPlan Plan(string name, RepositoryReadView basis, RetentionPolicy policy, ProtectedRef[] refs,
        bool manifestsOnly, bool collapseAlternates, int runKeys, long temporaryLimit, long scrubPeak, LiveKeySet marks,
        OrdinalPlan spool, CancellationToken ct)
    {
        // Only partial packs need a spool. Bound live run bytes and the
        // ordinal file together while the final merge still has open inputs.
        using var order = new LocationSort(Limits.Index, ct, IndexStore.PhysicalOrder, basis.Root.Locations);
        var stats = PackLiveness.Join(basis, marks, collapseAlternates, order, ct);
        // A readable source may still exceed the extra copy bindings or
        // replacement writer capacity. Reject this in the common planner.
        var limits = Limits.Index.Pack;
        foreach (var item in stats.Values)
        {
            ct.ThrowIfCancellationRequested();
            if (item.Action != PackAction.Replace) continue;
            limits.CheckCopyBindings(item.Pack.FrameCount);
            if (item.SelectedFrames > limits.WriterCapacity)
                throw new PackLimitException("Replacement pack exceeds writer capacity.");
        }
        _files.Signal(PublicationPoint.LivenessJoined);
        order.Finish(row =>
        {
            var item = stats[row.PackId];
            if (item.Action == PackAction.Replace)
                spool.Write(row.Frame.Ordinal, Limits.Index.MaxTemporaryBytes - order.LiveBytes);
        });
        long peak = Math.Max(Math.Max(scrubPeak, marks.PeakTempBytes), marks.Length +
            Math.Max(order.PeakBytes, order.LiveBytes + spool.Length));
        return Describe(name, basis, policy, refs, manifestsOnly, collapseAlternates, runKeys,
            temporaryLimit, marks, stats, spool.Rewind(), peak, ct);
    }

    private async Task<CollectionResult> ApplyAsync(CollectionPlan plan, RepositoryReadView basis, LiveKeySet marks,
        OrdinalPlan ordinals, RepackWorkspace workspace, CancellationToken ct)
    {
        var expected = plan.Basis;
        var packs = new List<PackDescriptor>(plan.Packs.Count);
        foreach (var item in plan.Packs)
        {
            ct.ThrowIfCancellationRequested();
            if (item.Action == PackAction.Keep) packs.Add(item.Pack);
            else if (item.Action == PackAction.Replace)
                packs.Add(await RewriteAsync(item, ordinals, workspace.Stage, ct).ConfigureAwait(false));
        }
        ordinals.Finish(plan.OrdinalDigest);
        ordinals.Dispose();
        workspace.Stage.Barrier(ct);
        packs.Sort(static (a, b) => IndexOrder.Compare(a.PackId.Value, b.PackId.Value));
        var root = RepositoryRoot.Create(packs, basis.Root.Manifests, Limits, ct);
        var space = Hash256.FromBytes(RandomNumberGenerator.GetBytes(32));
        var store = workspace.Stage.Index(space, create: true, limits: Limits.Index);
        var sources = root.Packs.Select(pack => new IndexSource(
            (basis.Root.Find(pack.PackId) != null ? _files : workspace.Stage).PackPath(pack.PackId), pack));
        var built = await IndexRebuilder.RebuildAsync(store, sources, ct: ct).ConfigureAwait(false);
        new NativeDirectoryBarrier().Execute(store.DirectoryPath, ct);
        byte[] image = CatalogGeneration.Encode(expected, root.Id, space, built.Catalog.Id);
        var id = new GenerationId(IndexWire.Hash(image.AsSpan(^IndexWire.Footer)));
        workspace.Install(basis.Root, root, space, id, image, ct);
        var candidate = _files.Generation(id);
        var swap = await _files.TrySwapAsync(plan.Name, expected, candidate, async token =>
        {
            await AdmitAsync(candidate, Change.Rebuild, null, token).ConfigureAwait(false);
            using var check = Open(candidate.Head, token);
            await check.VerifyAsync(token).ConfigureAwait(false);
            // Exhaust and authenticate the same marks against the new
            // projection before any visible ref update.
            PackLiveness.Join(check, marks, false, null, token);
            // Close all fallible scratch before attempting the CAS. No
            // cleanup failure may mask a published or uncertain outcome.
            marks.Dispose();
        }, ct, plan, workspace).ConfigureAwait(false);
        if (swap != SwapResult.Published)
            throw new PublicationConflictException("Concurrent publication. Recompute the entire collection.");
        workspace.Published();
        return new(candidate.Head, plan);
    }

    private async Task<PackDescriptor> RewriteAsync(PackLiveness item, OrdinalPlan ordinals,
        PublicationFiles stage, CancellationToken ct)
    {
        var pack = item.Pack;
        var limits = Limits.Index.Pack;
        using var source = PublicationFiles.Read(_files.PackPath(pack.PackId));
        var trusted = await PackVerification.VerifyAsync(source, limits, pack, true, ct, batchReads: true)
            .ConfigureAwait(false);
        using var file = new PackFile(stage.DirectoryPath);
        file.Create();
        using var writer = new PackWriter(file.Output, pack.HashSuite, limits, limits.MaxPhysicalBytes);
        int prior = -1;
        for (int i = 0; i < item.SelectedFrames; ++i)
        {
            ct.ThrowIfCancellationRequested();
            int ordinal = ordinals.Read();
            if (ordinal <= prior || ordinal >= pack.FrameCount) throw new InvalidDataException("Invalid copy plan.");
            await trusted.CopyFrameAsync(ordinal, writer, ct).ConfigureAwait(false);
            _files.Signal(PublicationPoint.FrameCopied);
            prior = ordinal;
        }
        var result = await writer.CompleteAsync(ct).ConfigureAwait(false);
        if (result.PhysicalBytes != pack.PhysicalBytes - item.ReclaimableBytes)
            throw new InvalidDataException("Unexpected copy-through size.");
        await file.SealAsync(result, limits, ct).ConfigureAwait(false);
        await file.PromoteAsync(limits, ct).ConfigureAwait(false);
        LocalObjectFile.SyncPack(stage.PackPath(result.PackId));
        return result;
    }
}
