using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Collection;

internal enum PackAction { Keep, Replace, Retire }

internal sealed record PackLiveness(PackDescriptor Pack)
{
    internal PackAction Action => SelectedFrames == 0 ? PackAction.Retire :
        SelectedFrames == Pack.FrameCount ? PackAction.Keep : PackAction.Replace;
    internal bool HeldAfterPublication { get; private init; }
    internal long ReplacementBytes => Action == PackAction.Replace ? Pack.PhysicalBytes - ReclaimableBytes : 0;
    internal PackLiveness Hold() => Action == PackAction.Keep || HeldAfterPublication ? this :
        this with { HeldAfterPublication = true };
    internal int LiveFrames { get; private set; }
    internal long LiveStoredBytes { get; private set; }
    internal int SelectedFrames { get; private set; }
    internal long SelectedStoredBytes { get; private set; }
    internal long ReclaimableBytes => Pack.PhysicalBytes - (SelectedFrames == 0 ? 0 :
        PackLayout.FixedBytes + (long)SelectedFrames * PackLayout.IndexStride + SelectedStoredBytes);

    // Advance the live cursor only at a change of logical key. A missing
    // mark, even one beyond the last row, vetoes the entire operation.
    internal static Dictionary<PackId, PackLiveness> Join(RepositoryReadView view, LiveKeySet marks,
        bool collapseAlternates, LocationSort? selected, CancellationToken ct)
    {
        var stats = view.Root.Packs.ToDictionary(p => p.PackId, p => new PackLiveness(p));
        using var keys = marks.Read(ct).GetEnumerator();
        bool more = keys.MoveNext();
        ChunkObjectKey? prior = null;
        bool live = false;
        view.VisitAll(hit =>
        {
            var frame = hit.Frame;
            bool first = prior != frame.Key;
            if (first)
            {
                if (live) more = keys.MoveNext();
                int order = more ? IndexOrder.Compare(keys.Current, frame.Key) : 1;
                if (order < 0) throw new InvalidDataException("A marked key has no physical location.");
                live = order == 0;
                prior = frame.Key;
            }
            if (!live) return;
            var entry = stats[hit.Pack.PackId];
            entry.LiveFrames++;
            entry.LiveStoredBytes = checked(entry.LiveStoredBytes + frame.StoredLength);
            if (!first && collapseAlternates) return;
            entry.SelectedFrames++;
            entry.SelectedStoredBytes = checked(entry.SelectedStoredBytes + frame.StoredLength);
            selected?.Add(new(hit.Pack.PackId, frame));
        }, ct);
        if (live) more = keys.MoveNext();
        if (more) throw new InvalidDataException("Unresolved tail of live keys.");
        return stats;
    }
}
