using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository.Collection;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

internal sealed record CollectionResult(RepositoryHead Head, long LiveKeys, IReadOnlyList<PackLiveness> Packs,
    long CopiedFrames);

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

    internal async Task<CollectionResult> RepackAsync(string name, RepositoryHead expected,
        bool manifestsOnly = false, bool collapseAlternates = false, int runKeys = 65536,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        using var session = BeginWriter(name);
        if (Head(name) != expected) throw new PublicationConflictException("Stale collection basis.");
        using var basis = Open(expected, ct);
        await basis.VerifyAsync(ct).ConfigureAwait(false);
        using var marks = await LiveKeySet.CreateAsync(MarkAsync(basis.Root, manifestsOnly, ct),
            _files.DirectoryPath, runKeys, ct, phase => _files.Signal(phase switch
            {
                "run" => PublicationPoint.MarkRun,
                "merge" => PublicationPoint.MarkMerge,
                "complete" => PublicationPoint.MarksReady,
                _ => throw new InvalidOperationException("Unknown marking checkpoint.")
            }), Limits.Index.MaxTemporaryBytes).ConfigureAwait(false);
        var remaining = Limits with
        {
            Index = Limits.Index with { MaxTemporaryBytes = Limits.Index.MaxTemporaryBytes - marks.Length }
        };
        var worker = new RepositoryStore(_files.DirectoryPath, remaining, _files.Signal);
        return await worker.ApplyAsync(name, basis, marks, collapseAlternates, ct).ConfigureAwait(false);
    }

    private async Task<CollectionResult> ApplyAsync(string name, RepositoryReadView basis, LiveKeySet marks,
        bool collapseAlternates, CancellationToken ct)
    {
        var expected = basis.Generation.Head;

        // Sort selected rows back into physical order. Spool only the
        // ordinals of partially retained packs, never a bitmap per chunk.
        using var spool = new FileStream(_files.Temp(), FileMode.CreateNew, FileAccess.ReadWrite,
            FileShare.None, 65536, FileOptions.DeleteOnClose | FileOptions.SequentialScan);
        Dictionary<PackId, PackLiveness> stats;
        using (var order = new LocationSort(Limits.Index, ct, IndexStore.PhysicalOrder, basis.Root.Locations))
        using (var output = new BinaryWriter(spool, Encoding.UTF8, leaveOpen: true))
        {
            stats = PackLiveness.Join(basis, marks, collapseAlternates, order, ct);
            order.Finish(row =>
            {
                var item = stats[row.PackId];
                if (item.SelectedFrames == item.Pack.FrameCount) return;
                if (spool.Position > Limits.Index.MaxTemporaryBytes - sizeof(int) - order.LiveBytes)
                    throw new IndexLimitException("Ordinal plan exceeds the temporary byte limit.");
                output.Write(row.Frame.Ordinal);
            });
        }

        spool.Position = 0;
        using var ordinals = new BinaryReader(spool, Encoding.UTF8, leaveOpen: true);
        var packs = new List<PackDescriptor>(basis.Root.Packs.Count);
        long copied = 0;
        foreach (var pack in basis.Root.Packs)
        {
            ct.ThrowIfCancellationRequested();
            var item = stats[pack.PackId];
            if (item.SelectedFrames == 0) continue;
            if (item.SelectedFrames == pack.FrameCount) packs.Add(pack);
            else
            {
                packs.Add(await RewriteAsync(item, ordinals, ct).ConfigureAwait(false));
                copied += item.SelectedFrames;
            }
        }
        if (spool.Position != spool.Length) throw new InvalidDataException("Unexpected ordinal plan tail.");
        spool.SetLength(0);
        var summary = basis.Root.Packs.Select(pack => stats[pack.PackId]).ToArray();
        if (copied == 0 && packs.Count == basis.Root.Packs.Count)
        {
            if (Head(name) != expected) throw new PublicationConflictException("Stale collection result.");
            return new(expected, marks.Count, summary, 0);
        }

        _files.Barrier(ct);
        _files.Signal(PublicationPoint.PacksReady);
        packs.Sort(static (a, b) => IndexOrder.Compare(a.PackId.Value, b.PackId.Value));
        var root = RepositoryRoot.Create(packs, basis.Root.Manifests, Limits, ct);
        var space = Hash256.FromBytes(RandomNumberGenerator.GetBytes(32));
        var store = _files.Index(space, create: true);
        var built = await IndexRebuilder.RebuildAsync(store, Sources(root.Packs), ct: ct).ConfigureAwait(false);
        new NativeDirectoryBarrier().Execute(store.DirectoryPath, ct);
        _files.Barrier(ct);
        _files.Signal(PublicationPoint.IndexReady);
        _files.Put(_files.RootPath(root.Id), root.WriteTo, PublicationPoint.RootInstalled, ct);
        _files.Barrier(ct);
        byte[] image = CatalogGeneration.Encode(expected, root.Id, space, built.Catalog.Id);
        var id = new GenerationId(IndexWire.Hash(image.AsSpan(^IndexWire.Footer)));
        _files.Put(_files.GenerationPath(id), file => file.Write(image), PublicationPoint.GenerationInstalled, ct);
        _files.Barrier(ct);
        var candidate = _files.Generation(id);
        var swap = await _files.TrySwapAsync(name, expected, candidate, async token =>
        {
            await AdmitAsync(candidate, Change.Rebuild, null, token).ConfigureAwait(false);
            using var check = Open(candidate.Head, token);
            await check.VerifyAsync(token).ConfigureAwait(false);
            // Exhaust and authenticate the same marks against the new
            // projection before any visible ref update.
            PackLiveness.Join(check, marks, false, null, token);
        }, ct).ConfigureAwait(false);
        if (swap != SwapResult.Published)
            throw new PublicationConflictException("Concurrent publication. Recompute the entire collection.");
        return new(candidate.Head, marks.Count, summary, copied);
    }

    private async Task<PackDescriptor> RewriteAsync(PackLiveness item, BinaryReader ordinals, CancellationToken ct)
    {
        var pack = item.Pack;
        var limits = Limits.Index.Pack;
        using var source = PublicationFiles.Read(_files.PackPath(pack.PackId));
        var trusted = await PackVerification.VerifyAsync(source, limits, pack, true, ct, batchReads: true)
            .ConfigureAwait(false);
        using var file = new PackFile(_files.DirectoryPath);
        file.Create();
        using var writer = new PackWriter(file.Output, pack.HashSuite, limits, limits.MaxPhysicalBytes);
        int prior = -1;
        for (int i = 0; i < item.SelectedFrames; ++i)
        {
            ct.ThrowIfCancellationRequested();
            int ordinal = ordinals.ReadInt32();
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
        LocalObjectFile.SyncPack(_files.PackPath(result.PackId));
        return result;
    }
}
