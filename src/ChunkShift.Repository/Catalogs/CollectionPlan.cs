using ChunkShift.Primitives;
using ChunkShift.Repository.Collection;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal readonly record struct ProtectedRef(string Name, RepositoryHead? Head);

// An observation is never a capability to unlink. The identities of future
// packs, their index namespace and wall time do not enter the decision.
internal sealed record CollectionPlan(
    string Name, RepositoryHead Basis, Hash256 Policy, IReadOnlyList<ProtectedRef> Refs,
    bool ManifestsOnly, bool CollapseAlternates, int RunKeys, long TemporaryLimit,
    long LiveKeys, IReadOnlyList<PackLiveness> Packs, Hash256 OrdinalDigest,
    long PeakPlanningBytes)
{
    internal long CopiedFrames => Packs.Sum(p => p.Action == PackAction.Replace ? (long)p.SelectedFrames : 0);
    internal long ReclaimableBytes => Packs.Sum(p => p.ReclaimableBytes);
    internal long ReplacementBytes => Packs.Sum(p => p.ReplacementBytes);
    internal long RetiringBytes => Packs.Sum(p => p.Action == PackAction.Keep ? 0 : p.Pack.PhysicalBytes);
    internal long HeldBytes => Packs.Sum(p => p.HeldAfterPublication ? p.Pack.PhysicalBytes : 0);
    internal long EligibleAfterGraceBytes => RetiringBytes - HeldBytes;

    // Incremental pack I/O for verified copy-through. Excludes the basis
    // scrub, index construction, admission and destination readback.
    internal long VerifySourceBytes => Packs.Sum(p => p.Action == PackAction.Replace ? p.Pack.PhysicalBytes : 0);
    internal long CopyReadBytes => Packs.Sum(p => p.Action == PackAction.Replace ? p.SelectedStoredBytes : 0);
    internal double ReclaimPerIoByte => VerifySourceBytes == 0 ? 0 :
        Packs.Where(p => p.Action == PackAction.Replace).Sum(p => p.ReclaimableBytes) /
        ((double)VerifySourceBytes + CopyReadBytes + ReplacementBytes);

    internal bool SameDecision(CollectionPlan other) =>
        Name == other.Name && Basis == other.Basis && Policy == other.Policy && Refs.SequenceEqual(other.Refs) &&
        ManifestsOnly == other.ManifestsOnly && CollapseAlternates == other.CollapseAlternates &&
        RunKeys == other.RunKeys && TemporaryLimit == other.TemporaryLimit && LiveKeys == other.LiveKeys &&
        Packs.SequenceEqual(other.Packs) && OrdinalDigest == other.OrdinalDigest &&
        PeakPlanningBytes == other.PeakPlanningBytes;
}

internal sealed record CollectionResult(RepositoryHead Head, CollectionPlan Plan)
{
    internal long LiveKeys => Plan.LiveKeys;
    internal IReadOnlyList<PackLiveness> Packs => Plan.Packs;
    internal long CopiedFrames => Plan.CopiedFrames;
}

internal sealed record SweepPlan(IReadOnlyList<PackDescriptor> Victims, bool GraceElapsed)
{
    internal long PendingBytes => Victims.Sum(p => p.PhysicalBytes);
    // Taking the exclusive lease and rechecking the ticket is still mandatory.
    internal long EligibleBytes => GraceElapsed ? PendingBytes : 0;
}

internal sealed partial class RepositoryStore
{
    private ProtectedRef[] ObserveRefs(RetentionPolicy policy, CancellationToken ct)
    {
        var refs = new ProtectedRef[policy.Names.Count];
        for (int i = 0; i < refs.Length; i++)
        {
            ct.ThrowIfCancellationRequested();
            string name = policy.Names[i];
            refs[i] = new(name, Head(name));
        }
        return refs;
    }

    private CollectionPlan Describe(string name, RepositoryReadView basis, RetentionPolicy policy, ProtectedRef[] refs,
        bool manifestsOnly, bool collapse, int runKeys, long temporaryLimit, LiveKeySet marks,
        Dictionary<PackId, PackLiveness> stats, Hash256 digest, long peak, CancellationToken ct)
    {
        // With a horizon above one the entire basis remains retained.
        // A missing registered ref prevents all deletions until initialized.
        bool holdAll = policy.Keep > 1 || refs.Any(r => r.Head is null);
        if (!holdAll)
        {
            foreach (var head in refs.Where(r => r.Name != name).Select(r => r.Head!.Value).Distinct())
            {
                ct.ThrowIfCancellationRequested();
                var root = _files.Root(_files.Generation(head).Root, ct);
                foreach (var pack in root.Packs)
                {
                    if (stats.TryGetValue(pack.PackId, out var item))
                    {
                        if (item.Pack != pack) throw new InvalidDataException("Conflicting protected pack identity.");
                        stats[pack.PackId] = item.Hold();
                    }
                }
            }
        }

        var ordered = new PackLiveness[basis.Root.Packs.Count];
        for (int i = 0; i < ordered.Length; i++)
        {
            ct.ThrowIfCancellationRequested();
            var item = stats[basis.Root.Packs[i].PackId];
            ordered[i] = holdAll ? item.Hold() : item;
        }
        return new(name, basis.Generation.Head, policy.Digest, Array.AsReadOnly(refs),
            manifestsOnly, collapse, runKeys, temporaryLimit, marks.Count, Array.AsReadOnly(ordered), digest, peak);
    }
}
