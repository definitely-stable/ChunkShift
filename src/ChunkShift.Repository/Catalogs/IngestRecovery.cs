using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal readonly record struct IngestRecovery(int Workspaces, long ReturnedPacks, long Unproven, int Unrecognized);

internal sealed partial class RepositoryStore
{
    // LIST is only a way to find private journals during explicit offline
    // repair. It never establishes membership or the right to remove a pack.
    internal async Task<IngestRecovery> RecoverManagedIngestAsync(CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        using var fence = _files.LockSweep(out var policy);
        _files.Barrier(ct);
        var domain = ManagedIngest.Domain(_files, policy, false, ct);
        int recovered = 0, unrecognized = 0;
        long returned = 0, unproven = 0;
        foreach (var path in Directory.EnumerateDirectories(_files.DirectoryPath, "ingest-*"))
        {
            ct.ThrowIfCancellationRequested();
            var group = domain is { } id ? IngestWorkspace.Open(_files, id, path) : null;
            var root = group?.ReadIntent(ct);
            if (group == null || !group.Recognized(root, ct))
            {
                unrecognized = checked(unrecognized + 1);
                continue;
            }

            if (root != null && !group.IsFinished)
            {
                var adopted = await AdoptedAsync(root, policy, ct).ConfigureAwait(false);
                var result = await group.ReturnAsync(root, adopted, ct).ConfigureAwait(false);
                returned = checked(returned + result.Returned);
                unproven = checked(unproven + result.Unproven);
                if (result.Unproven != 0) continue;
            }
            group.Discard(root, ct);
            recovered = checked(recovered + 1);
        }
        return new(recovered, returned, unproven, unrecognized);
    }

    private async Task<bool[]> AdoptedAsync(RepositoryRoot group, RetentionPolicy policy, CancellationToken ct)
    {
        var adopted = new bool[group.Packs.Count];
        var heads = new Dictionary<string, RepositoryHead>(StringComparer.Ordinal);
        foreach (string name in policy.Names)
        {
            ct.ThrowIfCancellationRequested();
            heads.Add(name, Head(name) ?? throw new FileNotFoundException("Missing protected ref."));
        }
        // Keep is irrelevant here. Even a historical adoption by a sibling
        // puts that PackId permanently under ordinary retirement and grace.
        await VisitHistoryAsync(heads, null, head =>
        {
            var generation = _files.Generation(head);
            var prior = _files.Root(generation.Root, ct);
            for (int i = 0; i < adopted.Length; ++i)
            {
                ct.ThrowIfCancellationRequested();
                var item = group.Packs[i];
                if (prior.Find(item.PackId) is not { } found) continue;
                if (found != item) throw new InvalidDataException("Conflicting historical pack identity.");
                adopted[i] = true;
            }
            return Task.FromResult(generation.Parent);
        }, ct).ConfigureAwait(false);
        return adopted;
    }
}

internal sealed partial class IngestWorkspace
{
    internal static IngestWorkspace? Open(PublicationFiles live, Hash256 domain, string path)
    {
        string name = Path.GetFileName(path);
        if (name.Length != Active.Length + 35 || !(name.StartsWith(Active, StringComparison.Ordinal) ||
            name.StartsWith(Finished, StringComparison.Ordinal))) return null;
        string id = name[Active.Length..];
        if (!Guid.TryParseExact(id[..32], "N", out var guid) || guid.ToString("N") != id[..32] ||
            id[32] != '-' || !char.IsAsciiDigit(id[33]) || !char.IsAsciiDigit(id[34]) ||
            (id[33] - '0') * 10 + id[34] - '0' > 64 || !RepackWorkspace.Exists(path)) return null;
        var group = new IngestWorkspace(live, domain, id, path, null);
        string marker = Path.Combine(path, Owner);
        if (!RepackWorkspace.Exists(marker)) return null;
        using var file = PublicationFiles.Read(marker);
        return Matches(file, group._stamp) ? group : null;
    }

    private static bool Matches(Stream input, byte[] expected)
    {
        Span<byte> actual = stackalloc byte[32];
        if (input.Length != actual.Length) return false;
        input.ReadExactly(actual);
        return actual.SequenceEqual(expected);
    }

    internal RepositoryRoot? ReadIntent(CancellationToken ct)
    {
        string path = Path.Combine(_path, Intent);
        if (!RepackWorkspace.Exists(path)) return null;
        using var input = PublicationFiles.Read(path);
        if (input.Length != 64) throw new InvalidDataException("Invalid ingest intent size.");
        Span<byte> image = stackalloc byte[64];
        input.ReadExactly(image);
        var id = new RootId(Hash256.FromBytes(image[..32]));
        if (!image[32..].SequenceEqual(Seal(id, "intent"))) throw new InvalidDataException("Invalid ingest intent.");
        string members = Path.Combine(_path, Members);
        if (!RepackWorkspace.Exists(members)) throw new InvalidDataException("Missing ingest membership.");
        using var file = PublicationFiles.Read(members);
        var root = RepositoryRoot.Open(file, id, _live.Limits, ct);
        if (root.Packs.Count == 0 || root.Manifests.Count != 0 ||
            root.PhysicalBytes > _live.Limits.MaxManagedIngestBytes - 32 - Metadata(root.Packs.Count))
            throw new InvalidDataException("Invalid or excessive managed ingest membership.");
        return root;
    }

    // Only the protocol's closed private namespace is disposable. Unexpected
    // names, links or subdirectories never get a recursive delete.
    internal bool Recognized(RepositoryRoot? root, CancellationToken ct)
    {
        bool stage = false;
        foreach (var entry in Directory.EnumerateFileSystemEntries(_path))
        {
            ct.ThrowIfCancellationRequested();
            var name = Path.GetFileName(entry);
            if (!RepackWorkspace.Exists(entry)) return false;
            if (name == Private)
            {
                stage = true;
                foreach (var child in Directory.EnumerateFileSystemEntries(entry))
                {
                    ct.ThrowIfCancellationRequested();
                    if (!OwnsPrivateName(child, root)) return false;
                }
                continue;
            }
            if (Directory.Exists(entry)) return false;
            if (name is Owner or Members or Intent) continue;
            if (!OwnsReceipt(name, root)) return false;
        }
        return stage || IsFinished;
    }

    private static bool OwnsReceipt(string name, RepositoryRoot? root) =>
        (Path.GetExtension(name) is ".ack" or ".spent") &&
        Hash256.TryParseHexLower(Path.GetFileNameWithoutExtension(name), out var id) &&
        root?.Find(new PackId(id)) != null;

    private static bool OwnsPrivateName(string path, RepositoryRoot? root)
    {
        if (!RepackWorkspace.Exists(path) || Directory.Exists(path)) return false;
        string item = Path.GetFileNameWithoutExtension(path);
        if (Path.GetExtension(path) == ".tmp")
            return root == null && Guid.TryParseExact(item, "N", out var guid) && guid.ToString("N") == item;
        return Path.GetExtension(path) == ".pack" && Hash256.TryParseHexLower(item, out var pack) &&
            (root == null || root.Find(new PackId(pack)) != null);
    }

    internal async Task<(int Returned, int Unproven)> ReturnAsync(RepositoryRoot root, bool[] adopted,
        CancellationToken ct)
    {
        int returned = 0, unproven = 0;
        long remaining = _live.Limits.Index.MaxDecodedBytes;
        for (int i = 0; i < adopted.Length; ++i)
        {
            ct.ThrowIfCancellationRequested();
            if (adopted[i]) continue;
            var pack = root.Packs[i];
            string staged = Stage.PackPath(pack.PackId);
            string destination = _live.PackPath(pack.PackId);
            string receipt = Receipt(pack.PackId);
            string spent = Receipt(pack.PackId, spent: true);
            bool installed = RepackWorkspace.Exists(receipt);
            if (RepackWorkspace.Exists(staged))
            {
                // Unattempted, collision, or already returned. Never claim
                // the public name, even if an identical file appeared there.
                if (installed) throw new InvalidDataException("Conflicting staged and installed ingest pack.");
                using var input = PublicationFiles.Read(staged);
                if (RepackWorkspace.Exists(spent)) CheckReceipt(root.Id, pack.PackId, input, spent);
                remaining -= await VerifyAsync(input, remaining, pack, ct).ConfigureAwait(false);
                continue;
            }
            if (!installed || RepackWorkspace.Exists(spent) || !RepackWorkspace.Exists(destination))
            {
                // A missing staged name alone is never evidence of success.
                // Preserve both the live name and journal for inspection.
                ++unproven;
                continue;
            }
            using (var input = PublicationFiles.Read(destination))
            {
                CheckReceipt(root.Id, pack.PackId, input, receipt);
                remaining -= await VerifyAsync(input, remaining, pack, ct).ConfigureAwait(false);
            }
            ct.ThrowIfCancellationRequested();
            // Consume before moving. A crash in this narrow gap can strand
            // an orphan, but the proof cannot be replayed against a later
            // writer's object even if the returned stage is subsequently lost.
            if (!LocalObjectFile.Install(receipt, spent)) throw new IOException("Ingest receipt already spent.");
            Barrier(default);
            _live.Signal(PublicationPoint.IngestReturnReady);
            if (!LocalObjectFile.Install(destination, staged)) throw new IOException("Ingest stage name in use.");
            Stage.Barrier(default);
            _live.Barrier(default);
            _live.Signal(PublicationPoint.IngestOrphanReturned);
            ++returned;
        }
        return (returned, unproven);
    }

    private void CheckReceipt(RootId root, PackId id, FileStream input, string path)
    {
        var identity = NativeHandleProvenance.Observe(input.SafeFileHandle);
        using var proof = PublicationFiles.Read(path);
        if (!Matches(proof, Proof(root, id, identity)))
            throw new InvalidDataException("Ingest install receipt or object changed.");
    }

    internal void Discard(RepositoryRoot? root, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        Finish(ct);
        string stage = Path.Combine(_done, Private);
        if (RepackWorkspace.Exists(stage))
        {
            foreach (var path in Directory.EnumerateFiles(stage))
            {
                ct.ThrowIfCancellationRequested();
                if (!OwnsPrivateName(path, root)) throw new IOException("Unexpected ingest scratch name.");
                File.Delete(path);
            }
        }
        foreach (var path in Directory.EnumerateFiles(_done))
        {
            ct.ThrowIfCancellationRequested();
            string name = Path.GetFileName(path);
            if (name is Owner or Members or Intent) continue;
            if (!RepackWorkspace.Exists(path) || !OwnsReceipt(name, root))
                throw new IOException("Unexpected ingest receipt.");
            File.Delete(path);
        }
        RemoveMetadata();
    }
}
