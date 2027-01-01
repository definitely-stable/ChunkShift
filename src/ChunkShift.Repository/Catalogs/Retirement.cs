using System.Diagnostics;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal sealed partial class RepositoryStore
{
    // The durable retirement edge is an authenticated historical root and
    // a published descendant. This capability never survives process loss.
    // Reobserving the edge restarts the full grace period, even on retries.
    internal sealed class Retirement
    {
        internal RepositoryStore Owner { get; }
        internal RepositoryHead Old { get; }
        internal RepositoryHead Current { get; }
        internal long Started { get; }

        private Retirement(RepositoryStore owner, RepositoryHead old, RepositoryHead current)
        {
            Owner = owner;
            Old = old;
            Current = current;
            Started = Stopwatch.GetTimestamp();
        }

        internal static Retirement Observe(RepositoryStore owner, RepositoryHead old, CancellationToken ct)
        {
            using var guard = owner.BeginWriter();
            var head = owner.Head("main") ?? throw new FileNotFoundException("Missing current ref.");
            if (owner.History(head, old, ct) != PublicationStatus.Historical)
                throw new PublicationConflictException("Expected a published ancestor.");
            // A visible ref after lost acknowledgement may still require
            // a directory sync. Never start the grace clock before it.
            owner._files.Barrier(ct);
            owner._files.Signal(PublicationPoint.RetirementStarted);
            return new(owner, old, head);
        }
    }

    // Writers can acquire this before constructing a staged pack. Fresh,
    // unpublished IDs are never in the reclamation candidate set.
    internal FileStream BeginWriter() => _files.Pin("main")
        ?? throw new InvalidOperationException("Collection is disabled in this repository.");

    internal Retirement Retire(RepositoryHead old, CancellationToken ct = default) =>
        Retirement.Observe(this, old, ct);

    internal async Task<int> SweepAsync(Retirement ticket, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(ticket);
        if (!ReferenceEquals(ticket.Owner, this)) throw new ArgumentException("Foreign retirement.", nameof(ticket));
        ct.ThrowIfCancellationRequested();
        Dictionary<PackId, PackDescriptor> victims;
        int protectedCount;
        using (var checking = _files.PinRetention(out protectedCount))
        {
            if (Head("main") != ticket.Current || History(ticket.Current, ticket.Old, ct) != PublicationStatus.Historical)
                throw new PublicationConflictException("Reobserve retirement after any publication.");
            var old = _files.Generation(ticket.Old);
            victims = _files.Root(old.Root, ct).Packs.ToDictionary(p => p.PackId);
            var head = ticket.Current;
            for (int i = 0; i < protectedCount; ++i)
            {
                if (i >= Limits.MaxHistory) throw new InvalidDataException("Retention exceeds history budget.");
                using var generation = Open(head, ct);
                // Re-read every physical pack, manifest and exact index row.
                // A stale admission receipt or verification cache is insufficient.
                await generation.VerifyAsync(ct).ConfigureAwait(false);
                foreach (var pack in generation.Root.Packs)
                    victims.Remove(pack.PackId);
                if (generation.Generation.Parent is not { } parent) break;
                head = new(parent, head.Sequence - 1);
            }
        }

        // Writers and readers can run throughout the scrub. If any reader
        // or writer remains (including in another process), defer deletion.
        // A large retirement must not keep the entire repository closed
        // for its duration. Reacquire and recheck before every bounded group.
        int deleted = 0;
        foreach (var group in victims.Values.Chunk(32))
        {
            ct.ThrowIfCancellationRequested();
            using var fence = _files.LockSweep(out var grace, out int keep);
            if (keep != protectedCount || Head("main") != ticket.Current)
                throw new PublicationConflictException("Ref or retention changed during sweep.");
            if (Stopwatch.GetElapsedTime(ticket.Started) < grace)
                throw new InvalidOperationException("Retention grace has not elapsed.");
            _files.Barrier(ct);
            foreach (var pack in group)
            {
                ct.ThrowIfCancellationRequested();
                string path = _files.PackPath(pack.PackId);
                try
                {
                    if (new FileInfo(path).Length != pack.PhysicalBytes)
                        throw new InvalidDataException("Retired pack extent changed.");
                }
                catch (FileNotFoundException) { continue; }
                File.Delete(path);
                deleted++;
                _files.Signal(PublicationPoint.PackDeleted);
            }
            _files.Barrier(CancellationToken.None);
        }
        return deleted;
    }
}
