using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

/// <summary>One pinned generation, single consumer. No path or ref lookup can advance it.</summary>
internal sealed class RepositoryReadView
{
    private readonly PublicationFiles _files;
    private readonly IndexStore _store;
    private readonly GlobalIndex _index;
    internal CatalogGeneration Generation { get; }
    internal RepositoryRoot Root { get; }

    internal RepositoryReadView(PublicationFiles files, CatalogGeneration generation, CancellationToken ct)
    {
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
        var hits = _index.Locate(key, ct);
        foreach (var hit in hits) CheckPack(hit.Pack);
        return hits;
    }

    internal void BatchLocate(ReadOnlySpan<ChunkObjectKey> queries, Action<int, IndexHit> emit,
        CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(emit);
        _index.BatchLocate(queries, (i, hit) =>
        {
            CheckPack(hit.Pack);
            emit(i, hit);
        }, ct);
    }

    internal Task<FileStream> OpenManifestAsync(int ordinal, CancellationToken ct = default) =>
        ManifestFiles.OpenAsync(_files, Root.Manifests[ordinal], ct);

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
        var pack = Root.Find(id) ?? throw new KeyNotFoundException("Pack is not retained by this generation.");
        return RepositoryPackReader.OpenAsync(_files, Generation.Head, pack, ct);
    }

    // Supplied only by a writer that admitted this exact parent under the
    // same limits. The parent images live for one staging attempt.
    internal sealed record AdmittedParent(RepositoryRoot Root, IndexCatalog Catalog, long DecodedBytes);

    internal (long Decoded, long Inherited) ValidateIndex(CancellationToken ct, AdmittedParent? parent = null)
    {
        ct.ThrowIfCancellationRequested();
        if (parent != null && TryValidateAppend(parent, ct) is { } decoded)
            return (decoded, parent.Root.Locations);
        var coverage = _store.Validate(_index.Catalog, CheckPack, ct, _files.Limits.MaxAdmissionMapBytes);
        if (coverage.Packs != Root.Packs.Count || coverage.Locations != Root.Locations)
            throw new InvalidDataException("Incomplete retained pack coverage.");
        return (coverage.DecodedBytes, 0);
    }

    // Inherit only cross-segment coverage of a proven suffix. The fresh
    // view still reads, hashes and structurally validates every GIX.
    private long? TryValidateAppend(AdmittedParent parent, CancellationToken ct)
    {
        const int maxDelta = 4096;
        var entries = _index.Catalog.Entries;
        int prefix = entries.Length - parent.Catalog.Entries.Length;
        long added = Root.Locations - parent.Root.Locations;
        if (parent.Root.Locations == 0 || added is < 0 or > maxDelta || entries.Length > 65_536 ||
            prefix < 0 || !entries[prefix..].SequenceEqual(parent.Catalog.Entries) || _index.SegmentsOpened != 0)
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
    internal Task VerifyAsync(CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        var fresh = new RepositoryReadView(_files, _files.Generation(Generation.Head), ct);
        return fresh.VerifyCoreAsync(ct);
    }

    // Sort the index projection by physical ordinal and compare every field
    // against verified pack truth, independently of segment boundaries.
    private async Task VerifyCoreAsync(CancellationToken ct)
    {
        using var expected = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        long decoded = 0;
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
            for (int i = 0; i < pack.FrameCount; ++i)
            {
                ct.ThrowIfCancellationRequested();
                Append(expected, new(pack.PackId, verified.Index.At(i)));
            }
        }
        using var actual = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        using (var sort = new LocationSort(_store.Limits, ct, IndexStore.PhysicalOrder))
        {
            _index.VisitAll(hit =>
            {
                CheckPack(hit.Pack);
                sort.Add(new(hit.Pack.PackId, hit.Frame));
            }, ct);
            sort.Finish(row => Append(actual, row));
        }
        if (!CryptographicOperations.FixedTimeEquals(expected.GetHashAndReset(), actual.GetHashAndReset()))
            throw new InvalidDataException("Index projection differs from retained pack frames.");
        foreach (var item in Root.Manifests) await CheckManifestAsync(item, null, ct).ConfigureAwait(false);
        ct.ThrowIfCancellationRequested();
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
