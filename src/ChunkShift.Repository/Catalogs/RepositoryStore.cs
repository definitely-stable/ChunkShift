using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal readonly record struct PublicationResult(RepositoryHead Head, bool Changed, int Rebases)
{
    internal long InheritedLocations { get; init; }
}
internal sealed class PublicationConflictException(string message) : IOException(message);
internal enum PublicationStatus { Current, Historical, Unknown }

/// <summary>
/// Immutable repository generations. The caller owns a trusted, stable directory
/// and explicitly selects sealed Pack v1 objects. Only a fresh managed domain enables reclamation.
/// </summary>
internal sealed partial class RepositoryStore
{
    private readonly PublicationFiles _files;
    private RepositoryLimits Limits => _files.Limits;
    private enum Change { Append, Compact, Rebuild }
    // A single, policy-local receipt. Racing stores can cause a cache miss,
    // never a hit on a different immutable head. No reader populates this.
    private sealed record Admission(CatalogGeneration Generation, long DecodedBytes, long InheritedLocations);
    private Admission? _accepted;

    // Only the writer's acknowledged receipt can vouch for a reopened root
    // and catalog. Hold the images for this attempt, never in the receipt.
    internal sealed class AdmittedParent
    {
        internal RepositoryRoot Root { get; }
        internal IndexCatalog Catalog { get; }
        internal long DecodedBytes { get; }
        internal RepositoryLimits Limits { get; }
        internal CatalogGeneration Generation { get; }

        private AdmittedParent(RepositoryRoot root, IndexCatalog catalog, RepositoryLimits limits, Admission receipt) =>
            (Root, Catalog, Limits, Generation, DecodedBytes) = (root, catalog, limits, receipt.Generation, receipt.DecodedBytes);

        internal static AdmittedParent? Bind(RepositoryStore owner, CatalogGeneration generation,
            RepositoryRoot root, IndexCatalog catalog) =>
            Volatile.Read(ref owner._accepted) is { } receipt && receipt.Generation == generation &&
            generation.Root == root.Id && generation.Catalog == catalog.Id
                ? new(root, catalog, owner.Limits, receipt) : null;
    }

    internal RepositoryStore(string directory, RepositoryLimits? limits = null,
        Action<PublicationPoint>? checkpoint = null) =>
        _files = new(directory, limits ?? new RepositoryLimits(), checkpoint);

    internal RepositoryHead? Head(string name) => _files.Head(name);
    internal RepositoryHead Resolve(GenerationId id) => _files.Generation(id).Head;

    internal RepositoryReadView Open(string name, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        return OpenPinned(name, null, ct);
    }

    internal RepositoryReadView Open(RepositoryHead head, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        return OpenPinned(null, head, ct);
    }

    private RepositoryReadView OpenPinned(string? name, RepositoryHead? head, CancellationToken ct)
    {
        var pin = _files.Pin(name);
        try
        {
            var selected = head ?? Head(name!) ?? throw new FileNotFoundException("No published ref.");
            var view = new RepositoryReadView(_files, _files.Generation(selected), ct, pin);
            if (pin != null && name == null)
            {
                // A formerly published head can outlive its retired payload.
                // Never hand out a new historical pin over a partial sweep.
                foreach (var pack in view.Root.Packs)
                {
                    ct.ThrowIfCancellationRequested();
                    if (new FileInfo(_files.PackPath(pack.PackId)).Length != pack.PhysicalBytes)
                        throw new InvalidDataException("Historical pack extent changed.");
                }
            }
            return view;
        }
        catch
        {
            pin?.Dispose();
            throw;
        }
    }

    // Only the current ref and its authenticated lineage establish publication.
    // Finding a generation file on disk does not settle a lost response.
    internal PublicationStatus Reconcile(string name, RepositoryHead candidate, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        return Head(name) is { } current ? History(current, candidate, ct) : PublicationStatus.Unknown;
    }

    private PublicationStatus History(RepositoryHead current, RepositoryHead candidate, CancellationToken ct)
    {
        if (candidate.Sequence < 1 || candidate.Sequence > current.Sequence ||
            current.Sequence - candidate.Sequence >= Limits.MaxHistory)
            return PublicationStatus.Unknown;
        var cursor = current;
        while (true)
        {
            ct.ThrowIfCancellationRequested();
            var step = _files.Generation(cursor);
            if (cursor == candidate) return cursor == current ? PublicationStatus.Current : PublicationStatus.Historical;
            if (cursor.Sequence <= candidate.Sequence || step.Parent is not { } previous) return PublicationStatus.Unknown;
            cursor = new(previous, cursor.Sequence - 1);
        }
    }

    internal Task<PublicationResult> PublishAsync(string name, RepositoryHead? expected,
        IEnumerable<PackDescriptor> additions, IEnumerable<string>? manifests = null,
        int maxAttempts = 8, CancellationToken ct = default)
    {
        var plan = PrepareAppend(name, additions, manifests, maxAttempts, null, ct);
        return UpdateAsync(name, expected, Change.Append, plan, maxAttempts, ct);
    }

    private AppendPlan PrepareAppend(string name, IEnumerable<PackDescriptor> additions,
        IEnumerable<string>? manifests, int maxAttempts, int? declaredPacks, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        CatalogGeneration.CheckName(name);
        CheckAttempts(maxAttempts);
        ArgumentNullException.ThrowIfNull(additions);
        var plan = new AppendPlan();
        foreach (var pack in additions)
        {
            ct.ThrowIfCancellationRequested();
            // Bound the actual enumeration before retaining a descriptor.
            // IReadOnlyList.Count alone is not a trusted producer limit.
            if (plan.Inputs.Count == declaredPacks)
                throw new InvalidDataException("More ingest packs than declared.");
            Limits.Size(plan.Inputs.Count + 1, 0);
            Limits.Index.CheckPack(pack);
            _ = PackLayout.SuiteCode(pack.HashSuite);
            if (!plan.Inputs.TryAdd(pack.PackId, pack))
                throw new InvalidDataException("Repeated PackId in one addition.");
        }
        if (declaredPacks.HasValue && plan.Inputs.Count != declaredPacks.Value)
            throw new InvalidDataException("Fewer ingest packs than declared.");
        foreach (string path in manifests ?? [])
        {
            ct.ThrowIfCancellationRequested();
            Limits.Size(plan.Inputs.Count, plan.Paths.Count + 1);
            plan.Paths.Add(path);
        }
        return plan;
    }

    internal Task<PublicationResult> CompactAsync(string name, RepositoryHead expected,
        int maxAttempts = 8, CancellationToken ct = default) =>
        UpdateAsync(name, expected, Change.Compact, null, maxAttempts, ct);

    internal Task<PublicationResult> RebuildAsync(string name, RepositoryHead expected,
        int maxAttempts = 8, CancellationToken ct = default) =>
        UpdateAsync(name, expected, Change.Rebuild, null, maxAttempts, ct);

    private sealed class AppendPlan
    {
        internal readonly Dictionary<PackId, PackDescriptor> Inputs = [];
        internal readonly List<string> Paths = [];
        internal readonly SortedSet<ManifestDescriptor> Manifests = new(ManifestOrder);
        internal IngestSources? Ingest;
        internal PackDescriptor[] Built = [];
        internal IndexCatalog? Delta;
        internal AdmittedParent? Parent;
        internal RepositoryReadView.DeltaFold? Fold;
        internal Hash256 Space;
    }

    private static void CheckAttempts(int maxAttempts)
    {
        if (maxAttempts is < 1 or > 64) throw new ArgumentOutOfRangeException(nameof(maxAttempts));
    }

    private async Task<PublicationResult> UpdateAsync(string name, RepositoryHead? expected,
        Change change, AppendPlan? plan, int maxAttempts, CancellationToken ct)
    {
        CheckAttempts(maxAttempts);
        using var session = _files.Pin(name);
        int rebases = 0;
        CatalogGeneration? staged = null;
        for (int attempt = 0; attempt < maxAttempts; ++attempt)
        {
            ct.ThrowIfCancellationRequested();
            var current = Head(name);
            if (current != expected)
            {
                if (current is null || expected is { } old && History(current.Value, old, ct) == PublicationStatus.Unknown)
                    throw new PublicationConflictException("Missing, divergent or unproven successor.");
                expected = current;
                ++rebases;
                staged = null;
                // An initially stale pin spends the first attempt. A stale
                // result from the preceding CAS has already spent one.
                if (attempt == 0)
                {
                    if (maxAttempts == 1) break;
                    ++attempt;
                }
            }

            var basis = expected is { } head ? _files.Generation(head) : null;
            staged ??= await StageAsync(basis, change, plan, ct).ConfigureAwait(false);
            bool changed = staged.Head != expected;
            Admission? admitted = null;
            if (!changed)
            {
                admitted = await AdmitAsync(staged, change, plan, ct).ConfigureAwait(false);
                if (Head(name) != expected)
                {
                    staged = null;
                    continue;
                }
            }
            else
            {
                var result = await _files.TrySwapAsync(name, expected, staged, async token =>
                {
                    admitted = await AdmitAsync(staged, change, plan, token).ConfigureAwait(false);
                }, ct).ConfigureAwait(false);
                if (result != SwapResult.Published)
                {
                    if (result == SwapResult.Busy && attempt + 1 < maxAttempts)
                        await Task.Delay(1 << Math.Min(attempt, 5), ct).ConfigureAwait(false);
                    continue;
                }
            }
            Volatile.Write(ref _accepted, admitted);
            return new(staged.Head, changed, rebases) { InheritedLocations = admitted!.InheritedLocations };
        }
        throw new PublicationConflictException("Ref changed or remained busy. Reload the current generation.");
    }

    private async Task<CatalogGeneration> StageAsync(CatalogGeneration? basis, Change change, AppendPlan? plan,
        CancellationToken ct)
    {
        var root = basis == null ? null : _files.Root(basis.Root, ct);
        bool fresh = basis == null || change == Change.Rebuild;
        var space = fresh ? Hash256.FromBytes(RandomNumberGenerator.GetBytes(32)) : basis!.IndexSpace;
        var store = _files.Index(space, fresh);
        IndexCatalog catalog;
        if (change == Change.Rebuild)
        {
            // Even a completely missing namespace or a corrupt object at its
            // correct content address is recoverable. Never overwrite it.
            catalog = (await IndexRebuilder.RebuildAsync(store, Sources(root!.Packs), ct: ct)
                .ConfigureAwait(false)).Catalog;
        }
        else if (change == Change.Compact)
        {
            catalog = IndexRebuilder.Compact(store, basis!.Catalog, ct).Catalog;
        }
        else
        {
            if (plan!.Ingest is { } sources)
                await SelectIngestAsync(plan, sources, basis, ct).ConfigureAwait(false);
            catalog = await AppendIndexAsync(store, basis, root, plan, space, ct).ConfigureAwait(false);
        }
        new NativeDirectoryBarrier().Execute(store.DirectoryPath, ct);
        _files.Barrier(ct);
        _files.Signal(PublicationPoint.IndexReady);

        if (plan != null)
        {
            root = await AppendRootAsync(root, plan, ct).ConfigureAwait(false);
            if (root.Id != basis?.Root)
            {
                _files.Put(_files.RootPath(root.Id), root.WriteTo, PublicationPoint.RootInstalled, ct);
                _files.Barrier(ct);
            }
        }
        if (basis != null && basis.Root == root!.Id && basis.IndexSpace == space && basis.Catalog == catalog.Id)
            return basis;

        byte[] image = CatalogGeneration.Encode(basis?.Head, root!.Id, space, catalog.Id);
        var id = new GenerationId(IndexWire.Hash(image.AsSpan(^IndexWire.Footer)));
        _files.Put(_files.GenerationPath(id), file => file.Write(image), PublicationPoint.GenerationInstalled, ct);
        _files.Barrier(ct);
        return _files.Generation(id);
    }

    private IEnumerable<IndexSource> Sources(IEnumerable<PackDescriptor> packs) =>
        packs.Select(pack => new IndexSource(_files.PackPath(pack.PackId), pack));

    private async Task<IndexCatalog> AppendIndexAsync(IndexStore store, CatalogGeneration? basis,
        RepositoryRoot? root, AppendPlan plan, Hash256 space, CancellationToken ct)
    {
        var added = new List<PackDescriptor>();
        long physical = root?.PhysicalBytes ?? 0;
        long locations = root?.Locations ?? 0;
        foreach (var pack in plan.Inputs.Values)
        {
            ct.ThrowIfCancellationRequested();
            if (root?.Find(pack.PackId) is { } prior)
            {
                if (prior != pack) throw new InvalidDataException("PackId reused with conflicting metadata.");
                continue;
            }
            Limits.Size((root?.Packs.Count ?? 0) + added.Count + 1, root?.Manifests.Count ?? 0);
            Limits.CheckTotals(physical, locations, pack);
            physical += pack.PhysicalBytes;
            locations += pack.FrameCount;
            added.Add(pack);
        }
        foreach (var pack in added)
        {
            ct.ThrowIfCancellationRequested();
            LocalObjectFile.SyncPack(_files.PackPath(pack.PackId));
        }
        _files.Barrier(ct);
        _files.Signal(PublicationPoint.PacksReady);
        // Re-select on every rebase, including a winner that already added
        // everything. Never infer admission from the reusable delta.
        var current = basis == null ? null : store.OpenCatalog(basis.Catalog, ct);
        plan.Fold = null;
        plan.Parent = basis == null ? null : AdmittedParent.Bind(this, basis, root!, current!);
        if (added.Count == 0 && current != null)
        {
            plan.Delta = null;
            plan.Built = [];
            return current;
        }

        added.Sort(static (a, b) => IndexOrder.Compare(a.PackId.Value, b.PackId.Value));
        // A winning writer may already have published part of our input.
        // Reuse only an exact surviving set in the same index namespace.
        if (plan.Delta == null || plan.Space != space || !added.SequenceEqual(plan.Built))
        {
            plan.Delta = (await IndexRebuilder.RebuildAsync(store, Sources(added), ct: ct).ConfigureAwait(false)).Catalog;
            plan.Built = added.ToArray();
            plan.Space = space;
        }
        return current == null ? plan.Delta : AppendSegments(store, current, plan.Delta, plan, ct);
    }

    private static IndexCatalog AppendSegments(IndexStore store, IndexCatalog basis, IndexCatalog delta,
        AppendPlan plan, CancellationToken ct)
    {
        var limits = store.Limits;
        var pending = delta.Entries;
        while (!pending.IsEmpty)
        {
            ct.ThrowIfCancellationRequested();
            int active = 0;
            while (active < basis.Entries.Length && basis.Entries[active].Level == 0) ++active;
            long free = limits.MaxViewBytes - new GlobalIndex(store, basis).MaximumResidentBytes;
            int capacity = Math.Min(limits.MaxDeltas - active, limits.MaxSegments - basis.Entries.Length);
            long available = free;
            int count = 0;
            while (count < capacity && count < pending.Length && pending[count].Segment.Bytes <= free)
                free -= pending[count++].Segment.Bytes;
            if (count < pending.Length && pending.Length == delta.Entries.Length &&
                IndexRebuilder.TryFold(store, basis, active, delta, available, ct) is { } folded)
            {
                plan.Fold = new(basis, folded);
                var result = IndexRebuilder.Overlay(folded, delta, limits, ct);
                store.Put(result, ct);
                return result;
            }
            if (count == 0)
            {
                if (active == 0) throw new IndexLimitException("No room to admit an L0 segment.");
                basis = IndexRebuilder.Compact(store, basis.Id, ct).Catalog;
                continue;
            }
            var section = IndexCatalog.Create(pending[..count], null, limits);
            basis = IndexRebuilder.Overlay(basis, section, limits, ct);
            store.Put(basis, ct);
            pending = pending[count..];
        }
        return basis;
    }

    private async Task<RepositoryRoot> AppendRootAsync(RepositoryRoot? basis, AppendPlan plan, CancellationToken ct)
    {
        if (basis != null && plan.Built.Length == 0 && plan.Paths.Count == 0) return basis;
        IReadOnlyCollection<ManifestDescriptor> manifests = basis?.Manifests ?? [];
        if (plan.Manifests.Count == 0 && plan.Paths.Count != 0)
        {
            long remaining = Limits.MaxTotalManifestBytes;
            foreach (string path in plan.Paths)
            {
                var item = await ManifestFiles.InstallAsync(_files, path, remaining, ct).ConfigureAwait(false);
                plan.Manifests.Add(item);
                remaining -= item.Bytes;
            }
            _files.Barrier(ct);
        }
        if (plan.Manifests.Count != 0)
        {
            // BIDX and physical grouping are outside ManifestId. Preserve the
            // first accepted representation when rebasing equivalent content.
            var combined = new SortedSet<ManifestDescriptor>(manifests, ManifestOrder);
            // UnionWith can substitute the incoming value on a comparer tie.
            foreach (var item in plan.Manifests)
            {
                ct.ThrowIfCancellationRequested();
                combined.Add(item);
                Limits.Size((basis?.Packs.Count ?? 0) + plan.Built.Length, combined.Count);
            }
            manifests = combined;
        }
        return RepositoryRoot.Create(plan.Built, manifests, Limits, ct, basis?.Packs);
    }

    private static readonly IComparer<ManifestDescriptor> ManifestOrder =
        Comparer<ManifestDescriptor>.Create(RepositoryRoot.Compare);

    private async Task<Admission> AdmitAsync(CatalogGeneration candidate, Change change, AppendPlan? plan, CancellationToken ct)
    {
        using var view = Open(candidate.Head, ct);
        _files.Signal(PublicationPoint.CandidateOpened);
        var (decoded, inherited) = view.ValidateIndex(ct, plan?.Parent, plan?.Fold);
        _files.Signal(PublicationPoint.IndexAdmitted);
        // A new manifest may rely entirely on accepted older packs. Include
        // those exact dependencies in the final physical check as well.
        var dependencies = plan == null ? null : new HashSet<PackId>(plan.Inputs.Keys);
        foreach (var item in view.Root.Manifests)
        {
            ct.ThrowIfCancellationRequested();
            if (new FileInfo(_files.ManifestPath(item.Digest)).Length != item.Bytes)
                throw new InvalidDataException("Retained manifest extent changed.");
            if (change == Change.Rebuild || plan != null && plan.Manifests.Contains(item))
                await view.CheckManifestAsync(item, dependencies, ct).ConfigureAwait(false);
        }
        foreach (var pack in view.Root.Packs)
        {
            ct.ThrowIfCancellationRequested();
            string path = _files.PackPath(pack.PackId);
            if (new FileInfo(path).Length != pack.PhysicalBytes)
                throw new InvalidDataException("Retained pack extent changed.");
            if (change == Change.Rebuild || dependencies?.Contains(pack.PackId) == true)
            {
                using var input = PublicationFiles.Read(path);
                var digest = await SHA256.HashDataAsync(input, ct).ConfigureAwait(false);
                if (!Hash256.FromBytes(digest).FixedTimeEquals(pack.PackDigest.Value))
                    throw new PackDescriptorMismatchException();
            }
        }
        _files.Signal(PublicationPoint.DependenciesChecked);
        return new(candidate, decoded, inherited);
    }
}
