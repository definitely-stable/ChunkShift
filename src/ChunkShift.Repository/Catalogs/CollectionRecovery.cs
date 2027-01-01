using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal readonly record struct CollectionRecovery(int Workspaces, long UnpublishedPacks, int Unrecognized);

internal sealed partial class RepositoryStore
{
    // Explicit, offline reconciliation only. LIST locates private workspaces,
    // never candidates for normal retirement. Publication and reader leases
    // exclude this operation, including active work in another process.
    internal async Task<CollectionRecovery> RecoverCollectionsAsync(CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        using var fence = _files.LockSweep(out var policy);
        _files.Barrier(ct);
        int recovered = 0, unrecognized = 0;
        long packs = 0;
        foreach (var path in Directory.EnumerateDirectories(_files.DirectoryPath, "gc-*"))
        {
            ct.ThrowIfCancellationRequested();
            var job = RepackWorkspace.Open(_files, policy, path);
            if (job is null)
            {
                unrecognized++;
                continue;
            }

            // Do not dispose on error. Keep all records and staged names for retry.
            if (Path.GetFileName(path).StartsWith(RepackWorkspace.Active, StringComparison.Ordinal) &&
                job.ReadIntent(ct) is { } intent)
            {
                packs = checked(packs + await UndoUnpublishedAsync(job, intent.Generation, intent.Root, policy, ct)
                    .ConfigureAwait(false));
            }
            job.Discard();
            recovered++;
        }
        return new(recovered, packs, unrecognized);
    }

    private async Task<int> UndoUnpublishedAsync(RepackWorkspace job, CatalogGeneration candidate, RepositoryRoot root,
        RetentionPolicy policy, CancellationToken ct)
    {
        if (candidate.Parent is not { } parent) throw new InvalidDataException("Missing repack basis.");
        var prior = _files.Generation(new RepositoryHead(parent, candidate.Head.Sequence - 1));
        var basis = _files.Root(prior.Root, ct);
        var packs = root.Packs.Where(p => basis.Find(p.PackId) == null).ToDictionary(p => p.PackId);
        bool seen = false, published = false, rootUsed = false, indexUsed = false;
        var heads = new Dictionary<string, RepositoryHead>(StringComparer.Ordinal);
        foreach (string name in policy.Names)
            heads.Add(name, Head(name) ?? throw new FileNotFoundException("Missing protected ref."));

        // An acknowledged or lost-ACK generation, even far outside today's
        // horizon, has to go through the ordinary retirement/grace protocol.
        // Old payloads may already be gone. Read authenticated metadata only.
        await VisitHistoryAsync(heads, null, head =>
        {
            var generation = _files.Generation(head);
            seen |= head == prior.Head;
            published |= head == candidate.Head;
            rootUsed |= generation.Root == candidate.Root;
            indexUsed |= generation.IndexSpace == candidate.IndexSpace;
            if (packs.Count != 0)
            {
                foreach (var pack in _files.Root(generation.Root, ct).Packs)
                {
                    if (packs.Remove(pack.PackId, out var item) && item != pack)
                        throw new InvalidDataException("Conflicting historical pack identity.");
                }
            }
            return Task.FromResult(generation.Parent);
        }, ct).ConfigureAwait(false);
        if (!seen) throw new InvalidDataException("Unpublished collection basis.");
        if (published) return 0;

        int removed = 0;
        var stage = job.Stage;
        bool Installed(string source, string destination) =>
            !RepackWorkspace.Exists(source) && RepackWorkspace.Exists(destination);

        // A no-replace collision leaves the staged source in place. Never
        // touch that winner. Move proven orphans back under their original
        // staged names, so interrupted cleanup can resume at any prefix.
        void Return(string source, string destination)
        {
            ct.ThrowIfCancellationRequested();
            if (!LocalObjectFile.Install(destination, source))
                throw new IOException("Recovery encountered an unexpected staged object.");
            _files.Signal(PublicationPoint.OrphanReturned);
        }

        string gen = _files.GenerationPath(candidate.Head.Id);
        if (Installed(stage.GenerationPath(candidate.Head.Id), gen))
        {
            if (_files.Generation(candidate.Head) != candidate)
                throw new InvalidDataException("Candidate generation changed.");
            Return(stage.GenerationPath(candidate.Head.Id), gen);
        }
        if (!rootUsed && Installed(stage.RootPath(root.Id), _files.RootPath(root.Id)))
        {
            _ = _files.Root(root.Id, ct);
            Return(stage.RootPath(root.Id), _files.RootPath(root.Id));
        }
        string index = job.IndexPath(candidate.IndexSpace);
        string temporary = Path.Combine(stage.DirectoryPath, Path.GetFileName(index));
        if (!indexUsed && Installed(temporary, index))
        {
            _ = _files.Index(candidate.IndexSpace).OpenCatalog(candidate.Catalog, ct);
            PublicationFiles.InstallDirectory(index, temporary);
            _files.Signal(PublicationPoint.OrphanReturned);
        }

        foreach (var item in packs.Values)
        {
            ct.ThrowIfCancellationRequested();
            string path = _files.PackPath(item.PackId);
            string staged = stage.PackPath(item.PackId);
            if (!Installed(staged, path)) continue;
            using (var file = PublicationFiles.Read(path))
                await PackReader.VerifyAsync(file, Limits.Index.Pack, item, ct: ct).ConfigureAwait(false);
            Return(staged, path);
            removed++;
        }

        stage.Barrier(ct);
        _files.Barrier(ct);
        return removed;
    }
}
