using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.Catalogs;

internal sealed partial class RepositoryStore
{
    // Every authenticated edge drops exactly one sequence number. Once a
    // head reaches the front, all paths to it are already in the queue.
    private static readonly IComparer<RepositoryHead> NewestFirst = Comparer<RepositoryHead>.Create((a, b) =>
    {
        int sequence = b.Sequence.CompareTo(a.Sequence);
        return sequence != 0 ? sequence : IndexOrder.Compare(a.Id.Value, b.Id.Value);
    });

    // A null horizon requires complete histories for offline migration.
    // The visitor verifies the exact head and returns its authenticated parent.
    private async Task VisitHistoryAsync(Dictionary<string, RepositoryHead> heads, int? keep,
        Func<RepositoryHead, Task<GenerationId?>> visit, CancellationToken ct)
    {
        var pending = new PriorityQueue<int, RepositoryHead>(heads.Count, NewestFirst);
        foreach (var head in heads.Values)
        {
            ct.ThrowIfCancellationRequested();
            long depth = Math.Min(head.Sequence, keep ?? long.MaxValue);
            // Enforce each original path's budget before overlapping windows
            // can merge. A short path must never mask an overlong one.
            if (depth < 1 || depth > Limits.MaxHistory)
                throw new InvalidDataException("Invalid or excessive history depth.");
            pending.Enqueue((int)depth, head);
        }

        // At most one cursor per registered ref. No visited set or receipts
        // survive the walk. Distinct projections of the same root stay distinct.
        while (pending.TryDequeue(out int remaining, out var head))
        {
            ct.ThrowIfCancellationRequested();
            while (pending.TryPeek(out _, out var other) && other == head)
                remaining = Math.Max(remaining, pending.Dequeue());

            var parent = await visit(head).ConfigureAwait(false);
            _files.Signal(PublicationPoint.HistoryVerified);
            ct.ThrowIfCancellationRequested();
            if (remaining > 1)
            {
                if (parent is null) throw new InvalidDataException("Truncated generation chain.");
                pending.Enqueue(remaining - 1, new(parent.Value, head.Sequence - 1));
            }
        }
    }
}
