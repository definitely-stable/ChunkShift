namespace ChunkShift.Repository.Catalogs;

internal sealed partial class RepositoryStore
{
    // Offline handoff. The operator freezes publication through client cutover.
    // Legacy readers may outlive this call because their files are never unlinked.
    internal async Task MigrateAsync(string destination, IReadOnlyDictionary<string, RepositoryHead> expected,
        TimeSpan grace, int keepGenerations = 1, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        string path = NativeDirectoryBarrier.ValidatePath(Path.GetFullPath(destination));
        string parent = Path.GetDirectoryName(path) ?? throw new ArgumentException("Expected a sibling.", nameof(destination));
        if (parent != Path.GetDirectoryName(_files.DirectoryPath) ||
            Directory.Exists(path) || File.Exists(path))
            throw new IOException("Migration requires a fresh sibling directory.");

        var heads = new Dictionary<string, RepositoryHead>(StringComparer.Ordinal);
        foreach (var (name, head) in expected)
        {
            CatalogGeneration.CheckName(name);
            if (heads.Count == RetentionPolicy.MaxRefs || !heads.TryAdd(name, head))
                throw new ArgumentException("Invalid ref inventory.", nameof(expected));
        }
        if (heads.Count == 0) throw new ArgumentException("Empty ref inventory.", nameof(expected));

        using var pin = _files.PinMigration(out var policy);
        if (policy != null)
        {
            if (grace < policy.Grace || keepGenerations < policy.Keep || !policy.Names.All(heads.ContainsKey))
                throw new InvalidOperationException("Migration cannot reduce retention.");
        }
        CheckInventory(heads, ct);
        string stage = Path.Combine(parent, Guid.NewGuid().ToString("N"));
        PublicationFiles.CreateCollectible(stage, grace, heads.Keys, keepGenerations);
        bool installed = false;
        try
        {
            var copy = new RepositoryStore(stage, Limits);
            byte[] buffer = new byte[64 << 10];
            foreach (var head in heads.Values)
            {
                var cursor = head;
                if (cursor.Sequence > Limits.MaxHistory)
                    throw new InvalidDataException("Migration exceeds history budget.");
                while (true)
                {
                    ct.ThrowIfCancellationRequested();
                    var generation = _files.Generation(cursor);
                    await CopyGenerationAsync(copy._files, generation, buffer, ct).ConfigureAwait(false);
                    using var view = copy.Open(cursor, ct);
                    await view.VerifyAsync(ct).ConfigureAwait(false);
                    if (generation.Parent is not { } previous) break;
                    cursor = new(previous, cursor.Sequence - 1);
                }
            }

            copy._files.Barrier(ct);
            foreach (var (name, head) in heads)
            {
                ct.ThrowIfCancellationRequested();
                using (var file = PublicationFiles.Create(Path.Combine(stage, $"ref-{name}.head")))
                {
                    file.Write(CatalogGeneration.EncodeRef(name, head));
                    LocalObjectFile.Flush(file);
                }
                if (copy.Head(name) != head) throw new InvalidDataException("Staged ref mismatch.");
            }
            copy._files.Barrier(ct);
            _files.Signal(PublicationPoint.MigrationStaged);
            CheckInventory(heads, ct);
            ct.ThrowIfCancellationRequested();
            PublicationFiles.InstallDirectory(stage, path);
            installed = true;
            _files.Signal(PublicationPoint.MigrationInstalled);
            new NativeDirectoryBarrier().Execute(parent, CancellationToken.None);
        }
        finally
        {
            if (!installed) Directory.Delete(stage, recursive: true);
        }
    }

    // Only offline reconciliation enumerates ref filenames. The caller's pins
    // authorize the copy. Neither migration nor GC discovers payloads by listing.
    private void CheckInventory(Dictionary<string, RepositoryHead> heads, CancellationToken ct)
    {
        var remaining = heads.Keys.Select(n => $"ref-{n}.head").ToHashSet(StringComparer.Ordinal);
        var options = new EnumerationOptions
        {
            AttributesToSkip = 0, IgnoreInaccessible = false, MatchCasing = MatchCasing.CaseInsensitive
        };
        foreach (string file in Directory.EnumerateFileSystemEntries(_files.DirectoryPath, "ref-*.head", options))
        {
            ct.ThrowIfCancellationRequested();
            if (!remaining.Remove(Path.GetFileName(file)))
                throw new PublicationConflictException("Unaccounted source ref.");
        }
        if (remaining.Count != 0) throw new PublicationConflictException("Missing source ref.");
        foreach (var (name, head) in heads)
            if (Head(name) != head) throw new PublicationConflictException("Source ref changed.");
    }

    private async Task CopyGenerationAsync(PublicationFiles target, CatalogGeneration generation,
        byte[] buffer, CancellationToken ct)
    {
        var root = _files.Root(generation.Root, ct);
        foreach (var pack in root.Packs)
            await CopyAsync(_files.PackPath(pack.PackId), target.PackPath(pack.PackId), pack.PhysicalBytes).ConfigureAwait(false);
        foreach (var manifest in root.Manifests)
            await CopyAsync(_files.ManifestPath(manifest.Digest), target.ManifestPath(manifest.Digest), manifest.Bytes).ConfigureAwait(false);
        var source = _files.Index(generation.IndexSpace);
        var index = target.Index(generation.IndexSpace, create: true);
        var catalog = source.OpenCatalog(generation.Catalog, ct);
        for (int i = 0; i < catalog.Entries.Length; ++i)
        {
            var segment = catalog.Entries[i].Segment;
            await CopyAsync(source.PathOf(segment.Id), index.PathOf(segment.Id), segment.Bytes).ConfigureAwait(false);
        }
        await CopyAsync(source.PathOf(catalog.Id), index.PathOf(catalog.Id), catalog.Bytes).ConfigureAwait(false);
        new NativeDirectoryBarrier().Execute(index.DirectoryPath, ct);
        await CopyAsync(_files.RootPath(root.Id), target.RootPath(root.Id),
            Limits.Size(root.Packs.Count, root.Manifests.Count)).ConfigureAwait(false);
        var id = generation.Head.Id;
        await CopyAsync(_files.GenerationPath(id), target.GenerationPath(id), CatalogGeneration.ImageBytes).ConfigureAwait(false);

        async Task CopyAsync(string from, string to, long length)
        {
            ct.ThrowIfCancellationRequested();
            if (File.Exists(to)) return; // Private stage, still verified for every generation.
            using var input = PublicationFiles.Read(from);
            if (input.Length != length) throw new InvalidDataException("Source extent mismatch.");
            using var output = PublicationFiles.Create(to);
            for (long left = length; left > 0;)
            {
                var block = buffer.AsMemory(0, (int)Math.Min(left, buffer.Length));
                await input.ReadExactlyAsync(block, ct).ConfigureAwait(false);
                await output.WriteAsync(block, ct).ConfigureAwait(false);
                left -= block.Length;
            }
            LocalObjectFile.Flush(output);
        }
    }
}
