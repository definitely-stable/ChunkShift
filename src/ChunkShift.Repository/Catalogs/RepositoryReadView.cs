using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

/// <summary>One pinned generation, single consumer. No path or ref lookup can advance it.</summary>
internal sealed class RepositoryReadView : IDisposable
{
    private readonly FileStream? _pin;
    private void CheckOpen() => ObjectDisposedException.ThrowIf(_pin is { CanRead: false }, this);
    public void Dispose() => _pin?.Dispose();

    internal void VisitAll(Action<IndexHit> emit, CancellationToken ct)
    {
        CheckOpen();
        // One immutable root for the whole traversal. Keep only the last
        // two admitted descriptors so interleaved primary and alternate
        // frames can share a membership lookup. A matching ID alone is
        // insufficient, even when crossing a verified segment boundary.
        PackDescriptor? recent = null, previous = null;
        _index.VisitAll(hit =>
        {
            var pack = hit.Pack;
            if (recent != pack && previous != pack)
            {
                CheckPack(pack);
                previous = recent;
                recent = pack;
            }
            emit(hit);
        }, ct);
    }

    private readonly PublicationFiles _files;
    private readonly IndexStore _store;
    private readonly GlobalIndex _index;
    internal long IndexBytesOpened => _index.BytesOpened;
    internal RepositoryLimits Limits => _files.Limits;
    internal CatalogGeneration Generation { get; }
    internal RepositoryRoot Root { get; }

    internal RepositoryReadView(PublicationFiles files, CatalogGeneration generation, CancellationToken ct,
        FileStream? pin = null)
    {
        _pin = pin;
        _files = files;
        Generation = generation;
        Root = files.Root(generation.Root, ct);
        _store = files.Index(generation.IndexSpace);
        var catalog = _store.OpenCatalog(generation.Catalog, ct);
        if (catalog.Locations != Root.Locations)
            throw new InvalidDataException("Index and root disagree on location count.");
        _index = new GlobalIndex(_store, catalog);
    }

    private void CheckPack(PackDescriptor pack)
    {
        if (Root.Find(pack.PackId) != pack)
            throw new InvalidDataException("Index references a pack outside the retained root.");
    }

    internal IndexHit[] Locate(ChunkObjectKey key, CancellationToken ct = default)
    {
        CheckOpen();
        var hits = _index.Locate(key, ct);
        foreach (var hit in hits) CheckPack(hit.Pack);
        return hits;
    }

    internal void BatchLocate(ReadOnlySpan<ChunkObjectKey> queries, Action<int, IndexHit> emit,
        CancellationToken ct = default)
    {
        CheckOpen();
        ArgumentNullException.ThrowIfNull(emit);
        _index.BatchLocate(queries, (i, hit) =>
        {
            CheckPack(hit.Pack);
            emit(i, hit);
        }, ct);
    }

    internal Task<FileStream> OpenManifestAsync(int ordinal, CancellationToken ct = default)
    {
        CheckOpen();
        return ManifestFiles.OpenAsync(_files, Root.Manifests[ordinal], ct);
    }

    internal async Task<byte[]> ReadAsync(ChunkObjectKey key, int expectedLength, CancellationToken ct = default)
    {
        var hits = Locate(key, ct);
        if (hits.Length == 0) throw new KeyNotFoundException("No retained location for this key.");
        var hit = hits[0];
        using var reader = await OpenPackAsync(hit.Pack.PackId, ct).ConfigureAwait(false);
        return await reader.ReadAsync(hit, expectedLength, ct).ConfigureAwait(false);
    }

    internal Task<RepositoryPackReader> OpenPackAsync(PackId id, CancellationToken ct = default)
    {
        CheckOpen();
        var pack = Root.Find(id) ?? throw new KeyNotFoundException("Pack is not retained by this generation.");
        return RepositoryPackReader.OpenAsync(_files, Generation.Head, pack, ct);
    }

    // A pack may be split across L0 and L1. Compare complete physical
    // rows, including CRC and encoding, without assuming pack completeness
    // within either L0 set. Both sides are opened again after ref staging.
    internal sealed record DeltaFold(IndexCatalog Before, IndexCatalog After)
    {
        internal void Verify(IndexStore store, IndexCatalog candidate, CancellationToken ct)
        {
            var old = Before.Entries;
            var folded = After.Entries;
            int removed = old.Length - folded.Length + 1;
            if (removed < 2 || removed > old.Length || After.Parent != Before.Id ||
                candidate.Parent != After.Id || candidate.Entries.Length <= folded.Length ||
                !candidate.Entries[^folded.Length..].SequenceEqual(folded) || folded[0].Level != 0 ||
                !old[removed..].SequenceEqual(folded[1..]) || old[removed - 1].Level != 0 ||
                folded.Length > 1 && folded[1].Level == 0 || Before.Locations != After.Locations)
                throw new InvalidDataException("Incorrect folded catalog.");
            var d = folded[0].Segment;
            int count = d.Keys + d.Extras;
            if (count > IndexRebuilder.SmallAppendRows) throw new InvalidDataException("Oversized L0 fold.");
            var rows = new HashSet<IndexHit>(count);
            foreach (var slot in old[..removed])
            {
                var image = store.OpenSegment(slot.Segment, ct);
                for (int i = 0; i < slot.Segment.Keys + slot.Segment.Extras; ++i)
                    if (!rows.Add(new(image.PackForRow(i), image.Frame(i))))
                        throw new InvalidDataException("Duplicate L0 location.");
            }
            var output = store.OpenSegment(d, ct);
            for (int i = 0; i < count; ++i)
                if (!rows.Remove(new(output.PackForRow(i), output.Frame(i))))
                    throw new InvalidDataException("L0 fold changed a location.");
            if (rows.Count != 0) throw new InvalidDataException("Incomplete L0 fold.");
        }
    }

    internal (long Decoded, long Inherited) ValidateIndex(CancellationToken ct,
        RepositoryStore.AdmittedParent? parent = null, DeltaFold? fold = null)
    {
        ct.ThrowIfCancellationRequested();
        fold?.Verify(_store, _index.Catalog, ct);
        if (parent != null && (fold == null || fold.Before.Id == parent.Catalog.Id) &&
            TryValidateAppend(parent, fold?.After ?? parent.Catalog, ct) is { } decoded)
            return (decoded, parent.Root.Locations);
        var coverage = _store.Validate(_index.Catalog, CheckPack, ct, _files.Limits.MaxAdmissionMapBytes);
        if (coverage.Packs != Root.Packs.Count || coverage.Locations != Root.Locations)
            throw new InvalidDataException("Incomplete retained pack coverage.");
        return (coverage.DecodedBytes, 0);
    }

    // Every old byte is authenticated again. Only the deterministic
    // interpretation under the exact same policy can be inherited.
    private long? TryValidateAppend(RepositoryStore.AdmittedParent parent, IndexCatalog prior, CancellationToken ct)
    {
        if (!ReferenceEquals(parent.Limits, _files.Limits) || Generation.IndexSpace != parent.Generation.IndexSpace ||
            Generation != parent.Generation && Generation.Parent != parent.Generation.Head.Id)
            return null;
        var entries = _index.Catalog.Entries;
        int prefix = entries.Length - prior.Entries.Length;
        long added = Root.Locations - parent.Root.Locations;
        if (parent.Root.Locations == 0 || added is < 0 or > IndexRebuilder.SmallAppendRows || entries.Length > 65_536 ||
            prefix < 0 || !entries[prefix..].SequenceEqual(prior.Entries) || _index.SegmentsOpened != 0)
            return null;
        foreach (var slot in entries[..prefix])
            if (slot.Level != 0) return null;

        // Both roots are strictly ordered by PackId. The old pack set,
        // including every physical descriptor, must be an exact subsequence.
        int previous = 0;
        foreach (var pack in Root.Packs)
        {
            ct.ThrowIfCancellationRequested();
            if (previous < parent.Root.Packs.Count && parent.Root.Packs[previous] == pack) ++previous;
        }
        if (previous != parent.Root.Packs.Count)
            throw new InvalidDataException("Append changed a retained pack.");

        var keys = new ChunkObjectKey[entries.Length + (int)added];
        int count = 0;
        long decoded = parent.DecodedBytes;
        if (prefix != 0)
        {
            var delta = IndexCatalog.Create(entries[..prefix], null, _store.Limits);
            if (delta.Locations != added) throw new InvalidDataException("Incorrect delta extent.");
            var extra = _store.Validate(delta, pack =>
            {
                CheckPack(pack);
                if (parent.Root.Find(pack.PackId) != null)
                    throw new InvalidDataException("Append repeats an inherited pack.");
            }, ct, _files.Limits.MaxAdmissionMapBytes, hit => keys[count++] = hit.Frame.Key);
            if (extra.Packs != Root.Packs.Count - previous || extra.Locations != added)
                throw new InvalidDataException("Incomplete delta pack coverage.");
            if (extra.DecodedBytes > _store.Limits.MaxDecodedBytes - decoded)
                throw new IndexLimitException("Decoded length budget exceeded.");
            decoded += extra.DecodedBytes;
        }
        else if (added != 0) throw new InvalidDataException("Missing delta.");

        // A first-key probe forces every slot through the existing pinned
        // window loader. Each changed key also goes through the normal merge
        // across all layers, including length and combined copy limits.
        foreach (var slot in entries)
            keys[count++] = new(slot.Segment.Suite, new(slot.Segment.First));
        Array.Sort(keys, 0, count, KeyOrder);
        int distinct = 0;
        for (int i = 0; i < count; ++i)
            if (distinct == 0 || keys[i] != keys[distinct - 1]) keys[distinct++] = keys[i];
        int answered = 0;
        // After an L0 fold only the untouched stable suffix has the
        // parent's structural proof. Parse the replacement like any new slot.
        _index.RecheckSuffix(parent, prior.Entries.Length - (prior.Id == parent.Catalog.Id ? 0 : 1));
        _index.BatchLocate(keys.AsSpan(0, distinct), (query, hit) =>
        {
            if (query > answered || query < answered - 1 || hit.Frame.Key != keys[query])
                throw new InvalidDataException("Incorrect admission probe result.");
            answered = query + 1;
        }, ct);
        if (answered != distinct || _index.SegmentsOpened != entries.Length)
            throw new InvalidDataException("Incomplete physical segment validation.");
        return decoded;
    }

    private static readonly IComparer<ChunkObjectKey> KeyOrder = Comparer<ChunkObjectKey>.Create(IndexOrder.Compare);

    internal Task CheckManifestAsync(ManifestDescriptor manifest, HashSet<PackId>? dependencies, CancellationToken ct) =>
        ManifestFiles.CheckAsync(_files, manifest, _index, dependencies, ct);

    // A scrub checks persisted bytes even when lookups have populated the
    // reader's windows. Reopen this exact pin, never the moving ref.
    internal Task VerifyAsync(CancellationToken ct = default) => InspectAsync(false, ct);

    // Per-generation and per-pack work follow immutable pack truth, even
    // when an index reader later opens only a small subset of segments.
    internal readonly record struct VerifiedTotals(long ScratchBytes, long DecodedBytes,
        long LargestDecodedPack, int LargestRawFrame, int LargestStoredFrame, int MostCopies);

    // Return the peak scratch file length for the physical sort. The
    // planner accounts for this phase before allocating any live marks.
    internal async Task<long> ScrubAsync(CancellationToken ct) =>
        (await InspectAsync(false, ct).ConfigureAwait(false)).ScratchBytes;

    internal Task<VerifiedTotals> VerifyWithTotalsAsync(CancellationToken ct) => InspectAsync(true, ct);

    private async Task<VerifiedTotals> InspectAsync(bool collectBounds, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        using var session = _files.Pin();
        CheckOpen();
        using var fresh = new RepositoryReadView(_files, _files.Generation(Generation.Head), ct);
        return await fresh.VerifyCoreAsync(collectBounds, ct).ConfigureAwait(false);
    }

    // Sort the index projection by physical ordinal and compare every field
    // against verified pack truth, independently of segment boundaries.
    private async Task<VerifiedTotals> VerifyCoreAsync(bool collectBounds, CancellationToken ct)
    {
        using var expected = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        long decoded = 0, largest = 0;
        int raw = 0, stored = 0;
        foreach (var pack in Root.Packs)
        {
            ct.ThrowIfCancellationRequested();
            using var input = PublicationFiles.Read(_files.PackPath(pack.PackId));
            var limits = _store.Limits.Pack with
            {
                MaxDecodedBytes = Math.Min(_store.Limits.Pack.MaxDecodedBytes, _store.Limits.MaxDecodedBytes - decoded)
            };
            var verified = await PackVerification.VerifyAsync(input, limits, pack, false, ct, batchReads: true)
                .ConfigureAwait(false);
            decoded += verified.Index.DecodedBytes;
            largest = Math.Max(largest, verified.Index.DecodedBytes);
            for (int i = 0; i < pack.FrameCount; ++i)
            {
                ct.ThrowIfCancellationRequested();
                var frame = verified.Index.At(i);
                if (collectBounds)
                {
                    raw = Math.Max(raw, frame.RawLength);
                    stored = Math.Max(stored, frame.StoredLength);
                }
                Append(expected, new(pack.PackId, frame));
            }
        }
        using var actual = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        long peak;
        int mostCopies = 0;
        using (var sort = new LocationSort(_store.Limits, ct, IndexStore.PhysicalOrder, Root.Locations))
        {
            if (collectBounds)
            {
                // VisitAll merges copies across all levels in logical key order.
                ChunkObjectKey prior = default;
                int copies = 0;
                VisitAll(hit =>
                {
                    copies = copies != 0 && prior == hit.Frame.Key ? copies + 1 : 1;
                    mostCopies = Math.Max(mostCopies, copies);
                    prior = hit.Frame.Key;
                    sort.Add(new(hit.Pack.PackId, hit.Frame));
                }, ct);
            }
            else VisitAll(hit => sort.Add(new(hit.Pack.PackId, hit.Frame)), ct);
            sort.Finish(row => Append(actual, row));
            peak = sort.PeakBytes;
        }
        if (!CryptographicOperations.FixedTimeEquals(expected.GetHashAndReset(), actual.GetHashAndReset()))
            throw new InvalidDataException("Index projection differs from retained pack frames.");
        foreach (var item in Root.Manifests) await CheckManifestAsync(item, null, ct).ConfigureAwait(false);
        ct.ThrowIfCancellationRequested();
        return new(peak, decoded, largest, raw, stored, mostCopies);
    }

    private static void Append(IncrementalHash hash, RebuiltLocation location)
    {
        Span<byte> row = stackalloc byte[LocationSort.Stride];
        LocationSort.Encode(location, row);
        hash.AppendData(row);
    }
}

/// <summary>One verified handle per lease. A failed operation invalidates the lease.</summary>
internal sealed class RepositoryPackReader : IDisposable
{
    private readonly FileStream _file;
    private readonly PackVerification _verified;
    internal RepositoryHead Head { get; }
    private int _busy;

    private RepositoryPackReader(RepositoryHead head, FileStream file, PackVerification verified)
    {
        Head = head;
        _file = file;
        _verified = verified;
    }

    internal static async Task<RepositoryPackReader> OpenAsync(PublicationFiles files, RepositoryHead head,
        PackDescriptor descriptor, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var file = PublicationFiles.Read(files.PackPath(descriptor.PackId));
        try
        {
            var verified = await PackVerification.VerifyAsync(file, files.Limits.Index.Pack, descriptor, false,
                ct, batchReads: true).ConfigureAwait(false);
            return new(head, file, verified);
        }
        catch
        {
            file.Dispose();
            throw;
        }
    }

    internal async ValueTask<byte[]> ReadAsync(IndexHit hit, int expectedLength, CancellationToken ct = default)
    {
        if (Interlocked.Exchange(ref _busy, 1) != 0) throw new InvalidOperationException("Concurrent pack read.");
        try
        {
            ObjectDisposedException.ThrowIf(!_file.CanRead, this);
            ct.ThrowIfCancellationRequested();
            if (hit.Pack != _verified.Descriptor ||
                !_verified.Index.TryLocate(hit.Frame.Key, out var actual) || actual != hit.Frame)
                throw new InvalidDataException("Index hit does not match the pinned pack entry.");
            return await _verified.Index.ReadVerifiedFrameAsync(hit.Frame.Key, expectedLength, ct).ConfigureAwait(false);
        }
        catch
        {
            Dispose();
            throw;
        }
        finally { Volatile.Write(ref _busy, 0); }
    }

    public void Dispose() => _file.Dispose();
}
