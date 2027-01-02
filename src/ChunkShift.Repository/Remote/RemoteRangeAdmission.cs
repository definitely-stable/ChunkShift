using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.Remote;

internal readonly record struct RemoteReadScope(RemotePublication Publication, int Ordinal, long Start, long Length);

internal sealed partial class RemoteMetadataCache
{
    // This narrower operation cannot validate negative lookups or the
    // complete physical projection. It is never a fallback for PinAsync.
    internal Task<RemoteMetadataPin> PinRangeAsync(string name, RemotePublication publication,
        int ordinal, long start, long length, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        ArgumentOutOfRangeException.ThrowIfNegative(ordinal);
        ArgumentOutOfRangeException.ThrowIfNegative(start);
        ArgumentOutOfRangeException.ThrowIfNegative(length);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(length, long.MaxValue - start);
        RemotePublisher.RequireReceipt(publication, _source.Origin, name, _rangeLimits.Index);
        return PinCoreAsync(name, publication.Head, publication.StrongETag,
            new RemoteReadScope(publication, ordinal, start, length), ct);
    }

    private static async Task<RepositoryReadView> OpenRangeAsync(PublicationFiles files,
        CatalogGeneration generation, RepositoryRoot root, IndexCatalog catalog, IndexStore store,
        RemoteReadScope range, MetadataObjects.Admission admission, CancellationToken ct)
    {
        ArgumentOutOfRangeException.ThrowIfGreaterThanOrEqual(range.Ordinal, root.Manifests.Count);
        CheckInventory(files.Limits, root, catalog, range.Publication, ct);
        await AcquireManifestAsync(files, admission, root.Manifests[range.Ordinal], ct).ConfigureAwait(false);
        var view = new RepositoryReadView(files, generation, ct);
        try
        {
            using var manifest = await ManifestWindows.OpenAsync(view, range.Ordinal, ct).ConfigureAwait(false);
            var held = new bool[catalog.Entries.Length];
            await manifest.ReadAsync(range.Start, range.Length, async (window, token) =>
            {
                var lengths = new Dictionary<ChunkObjectKey, int>(window.Slices.Length);
                foreach (var slice in window.Slices.Span)
                    lengths.TryAdd(slice.Key, slice.RawLength); // ManifestWindows has checked duplicates.
                var keys = lengths.Keys.ToArray();
                Array.Sort(keys, IndexOrder.Compare);

                // Include every possible layer, including overlapping deltas.
                // Keep pins across windows without retaining earlier key sets.
                for (int i = 0; i < held.Length; ++i)
                {
                    if ((i & 255) == 0) token.ThrowIfCancellationRequested();
                    if (held[i]) continue;
                    var segment = catalog.Entries[i].Segment;
                    if (!GlobalIndex.Intersects(segment, keys)) continue;
                    await admission.GetAsync(store.PathOf(segment.Id), segment.Bytes, segment.Bytes,
                        (stream, cancel) =>
                        {
                            var image = IndexSegment.OpenPinned(stream, segment, files.Limits.Index, cancel);
                            for (int j = 0; j < segment.Packs; ++j)
                            {
                                if ((j & 255) == 0) cancel.ThrowIfCancellationRequested();
                                var pack = image.PackAt(j);
                                if (root.Find(pack.PackId) != pack)
                                    throw new InvalidDataException("Remote segment disagrees with the pack root.");
                            }
                            return ValueTask.FromResult(true);
                        }, token).ConfigureAwait(false);
                    held[i] = true;
                }

                // Fail before returning a pin, even if a future restore could
                // source this key from an alternate input without using A.
                int last = -1;
                view.BatchLocate(keys, (i, hit) =>
                {
                    if (i < last || i > last + 1 || hit.Frame.Key != keys[i] ||
                        hit.Frame.RawLength != lengths[keys[i]])
                        throw new InvalidDataException("Remote range does not match the manifest.");
                    last = i;
                }, token);
                if (last != keys.Length - 1)
                    throw new InvalidDataException("Missing remote range location.");
            }, ct).ConfigureAwait(false);
            return view;
        }
        catch
        {
            view.Dispose();
            throw;
        }
    }

    private static void CheckInventory(RepositoryLimits limits, RepositoryRoot root, IndexCatalog catalog,
        RemotePublication publication, CancellationToken ct)
    {
        if (publication.Verified != 3L + root.Packs.Count + catalog.Entries.Length + root.Manifests.Count)
            throw new InvalidDataException("Published object count mismatch.");
        long left = publication.VerifiedBytes;
        Debit(root.PhysicalBytes);
        Debit(limits.Size(root.Packs.Count, root.Manifests.Count));
        Debit(CatalogGeneration.ImageBytes);
        Debit(catalog.Bytes);
        foreach (var manifest in root.Manifests) Debit(manifest.Bytes);
        foreach (var slot in catalog.Entries) Debit(slot.Segment.Bytes);
        if (left != 0) throw new InvalidDataException("Published inventory has excess bytes.");

        void Debit(long bytes)
        {
            ct.ThrowIfCancellationRequested();
            if (bytes > left) throw new InvalidDataException("Published inventory exceeds verified bytes.");
            left -= bytes;
        }
    }
}
