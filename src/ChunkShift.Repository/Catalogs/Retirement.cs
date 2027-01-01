using System.Diagnostics;
using ChunkShift.Primitives;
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
        internal long Started { get; }
        private readonly Hash256 _policy;
        private readonly Dictionary<string, RepositoryHead> _heads;
        private readonly string _name;

        private Retirement(RepositoryStore owner, string name, RepositoryHead old, Hash256 policy,
            Dictionary<string, RepositoryHead> heads)
        {
            Owner = owner;
            Old = old;
            _name = name;
            _policy = policy;
            _heads = heads;
            Started = Stopwatch.GetTimestamp();
        }

        internal static Retirement Observe(RepositoryStore owner, string name, RepositoryHead old, CancellationToken ct)
        {
            CatalogGeneration.CheckName(name);
            using var guard = owner._files.PinRetention(out var policy);
            var heads = new Dictionary<string, RepositoryHead>(StringComparer.Ordinal);
            foreach (string reference in policy.Names)
            {
                ct.ThrowIfCancellationRequested();
                heads.Add(reference, owner.Head(reference) ?? throw new FileNotFoundException("Missing protected ref."));
            }
            if (!heads.TryGetValue(name, out var current) ||
                owner.History(current, old, ct) != PublicationStatus.Historical)
                throw new PublicationConflictException("Expected a published ancestor of the selected ref.");
            // A visible ref after lost acknowledgement may still require
            // a directory sync. Never start the grace clock before it.
            owner._files.Barrier(ct);
            owner._files.Signal(PublicationPoint.RetirementStarted);
            return new(owner, name, old, policy.Digest, heads);
        }

        internal void Check(RetentionPolicy policy, CancellationToken ct)
        {
            if (policy.Digest != _policy) throw new PublicationConflictException("Retention policy changed.");
            foreach (var (name, head) in _heads)
            {
                ct.ThrowIfCancellationRequested();
                if (Owner.Head(name) != head)
                    throw new PublicationConflictException("Reobserve retirement after any ref change.");
            }
        }

        internal async Task<Dictionary<PackId, PackDescriptor>> CandidatesAsync(CancellationToken ct)
        {
            using var checking = Owner._files.PinRetention(out var policy);
            Check(policy, ct);
            if (Owner.History(_heads[_name], Old, ct) != PublicationStatus.Historical)
                throw new PublicationConflictException("Unproven retirement history.");
            var old = Owner._files.Generation(Old);
            var victims = Owner._files.Root(old.Root, ct).Packs.ToDictionary(p => p.PackId);
            // Bound memory to the candidate pack inventory plus one retained
            // view. Shared histories can be scrubbed repeatedly without retaining
            // a repository-sized set of keys or making refs trust one another.
            foreach (var head in _heads.Values)
            {
                var cursor = head;
                for (int i = 0; i < policy.Keep; ++i)
                {
                    if (i >= Owner.Limits.MaxHistory)
                        throw new InvalidDataException("Retention exceeds history budget.");
                    using var generation = Owner.Open(cursor, ct);
                    await generation.VerifyAsync(ct).ConfigureAwait(false);
                    foreach (var pack in generation.Root.Packs)
                        victims.Remove(pack.PackId);
                    if (generation.Generation.Parent is not { } parent) break;
                    cursor = new(parent, cursor.Sequence - 1);
                }
            }
            return victims;
        }
    }

    // Writers can acquire this before constructing a staged pack. Fresh,
    // unpublished IDs are never in the reclamation candidate set.
    internal FileStream BeginWriter(string name = "main") => _files.Pin(name)
        ?? throw new InvalidOperationException("Collection is disabled in this repository.");

    internal Retirement Retire(RepositoryHead old, CancellationToken ct = default) =>
        Retire("main", old, ct);

    internal Retirement Retire(string name, RepositoryHead old, CancellationToken ct = default) =>
        Retirement.Observe(this, name, old, ct);

    internal async Task<int> SweepAsync(Retirement ticket, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(ticket);
        if (!ReferenceEquals(ticket.Owner, this)) throw new ArgumentException("Foreign retirement.", nameof(ticket));
        ct.ThrowIfCancellationRequested();
        var victims = await ticket.CandidatesAsync(ct).ConfigureAwait(false);

        // Writers and readers can run throughout the scrub. If any reader
        // or writer remains (including in another process), defer deletion.
        // A large retirement must not keep the entire repository closed
        // for its duration. Reacquire and recheck before every bounded group.
        int deleted = 0;
        foreach (var group in victims.Values.Chunk(32))
        {
            ct.ThrowIfCancellationRequested();
            using var fence = _files.LockSweep(out var policy);
            ticket.Check(policy, ct);
            if (Stopwatch.GetElapsedTime(ticket.Started) < policy.Grace)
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
