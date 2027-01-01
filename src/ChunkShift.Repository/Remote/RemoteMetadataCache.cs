using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.Remote;

// Download one bounded metadata closure. A head supplied by a trusted caller
// selects the identity. Neither a transport validator nor cached bytes may do so.
internal sealed partial class RemoteMetadataCache : IDisposable
{
    private readonly MetadataObjects _disk;
    private readonly MetadataHttpSource _source;
    private readonly PublicationFiles _files;
    private readonly RepositoryLimits _rangeLimits;
    private readonly SemaphoreSlim _admit = new(1, 1);
    private readonly Lock _gate = new();
    private readonly long _maxBytes;
    private readonly int _maxFiles, _maxPins;
    private int _users;
    private bool _disposed;

    internal RemoteMetadataCache(string directory, Uri origin, long maxBytes = 64L << 20, int maxFiles = 1024,
        int maxPins = 2, RepositoryLimits? limits = null, TimeSpan? requestTimeout = null,
        RemoteObjectGrant? grant = null)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(maxPins, 1);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(maxPins, 16);
        _maxPins = maxPins;
        _maxBytes = maxBytes;
        _maxFiles = maxFiles;
        limits ??= new();
        limits.Validate();
        _source = new MetadataHttpSource(origin, requestTimeout ?? TimeSpan.FromSeconds(30), grant);
        try
        {
            _disk = new MetadataObjects(directory, maxBytes, maxFiles);
            // Admission may use the bounded physical map or in-memory sort.
            // Never spill outside this cache's quota.
            var index = limits.Index;
            _files = new PublicationFiles(_disk.DirectoryPath, limits with
            {
                MaxManifests = Math.Min(limits.MaxManifests, maxFiles),
                MaxTotalManifestBytes = Math.Min(limits.MaxTotalManifestBytes, maxBytes),
                Index = index with
                {
                    MaxTemporaryBytes = 0,
                    MaxSegments = Math.Min(index.MaxSegments, maxFiles),
                    MaxSegmentBytes = Math.Min(index.MaxSegmentBytes, (int)maxBytes),
                    MaxViewBytes = Math.Min(index.MaxViewBytes, maxBytes)
                }
            }, null);
            // File quotas limit downloaded objects. For a scoped pin the root
            // and catalog can describe more objects than it needs to fetch.
            // Their full byte extents still have to fit in the private cache.
            _rangeLimits = limits with
            {
                Index = _files.Limits.Index with { MaxSegments = limits.Index.MaxSegments }
            };
        }
        catch
        {
            _disk?.Dispose();
            _source.Dispose();
            throw;
        }
    }

    public void Dispose()
    {
        lock (_gate)
        {
            if (_disposed) return;
            RequireIdle();
            _disposed = true;
            _source.Dispose();
            _disk.Dispose();
            _admit.Dispose();
        }
    }

    internal void Clear()
    {
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_disposed, this);
            RequireIdle();
            _disk.Clear();
        }
    }

    private void RequireIdle()
    {
        if (_users != 0) throw new InvalidOperationException("Metadata pins or admissions are still active.");
    }

    internal Task<RemoteMetadataPin> PinAsync(string name, RepositoryHead expected,
        string? strongETag = null, CancellationToken ct = default) =>
        PinCoreAsync(name, expected, strongETag, null, ct);

    private async Task<RemoteMetadataPin> PinCoreAsync(string name, RepositoryHead expected,
        string? strongETag, RemoteReadScope? scope, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        CatalogGeneration.CheckName(name);
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(expected.Sequence);
        var version = MetadataHttpSource.RefValidator(strongETag);
        var admission = new MetadataObjects.Admission(_disk, _source);
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_disposed, this);
            if (_users >= _maxPins) throw new IndexLimitException("Metadata reader limit reached.");
            ++_users;
        }

        try
        {
            await _admit.WaitAsync(ct).ConfigureAwait(false);
            try
            {
                await _source.CheckRefAsync(name, expected, version, ct).ConfigureAwait(false);
                var files = scope.HasValue ? new PublicationFiles(_disk.DirectoryPath, _rangeLimits, null) : _files;
                var view = await OpenAsync(files, expected, admission, scope, ct).ConfigureAwait(false);
                try
                {
                    await _source.CheckRefAsync(name, expected, version, ct).ConfigureAwait(false);
                    var snapshot = Snapshot(files, expected, ct);
                    return new(view, snapshot, _disk.DirectoryPath, admission.Hits, admission.Downloads,
                        admission.DownloadedBytes + 2 * MetadataHttpSource.RefBytes, Release, scope);
                }
                catch
                {
                    view.Dispose();
                    throw;
                }
            }
            finally
            {
                _admit.Release();
            }
        }
        catch
        {
            Release();
            throw;
        }

        void Release()
        {
            admission.Release();
            lock (_gate) --_users;
        }
    }

    private async Task<RepositoryReadView> OpenAsync(PublicationFiles files, RepositoryHead expected,
        MetadataObjects.Admission admission, RemoteReadScope? scope, CancellationToken ct)
    {
        var limits = files.Limits;
        var generation = await admission.GetAsync(files.GenerationPath(expected.Id), CatalogGeneration.ImageBytes,
            CatalogGeneration.ImageBytes, (s, _) => ValueTask.FromResult(CatalogGeneration.Open(s, expected.Id)), ct)
            .ConfigureAwait(false);
        if (generation.Head != expected) throw new InvalidDataException("Generation sequence differs from the ref.");
        var root = await admission.GetAsync(files.RootPath(generation.Root), limits.MaxRootBytes, null,
            (s, token) => ValueTask.FromResult(RepositoryRoot.Open(s, generation.Root, limits, token)), ct)
            .ConfigureAwait(false);

        var store = files.Index(generation.IndexSpace, create: true);
        try
        {
            long catalogLimit = IndexWire.Header + IndexWire.Footer + (long)IndexWire.SlotBytes * limits.Index.MaxSegments;
            var catalog = await admission.GetAsync(store.PathOf(generation.Catalog), catalogLimit, null,
                (s, token) => ValueTask.FromResult(IndexCatalog.Open(s, generation.Catalog, limits.Index, token)), ct)
                .ConfigureAwait(false);
            if (catalog.Locations != root.Locations)
                throw new InvalidDataException("Remote index and root location counts disagree.");
            if (scope is { } range)
                return await OpenRangeAsync(files, generation, root, catalog, store, range, admission, ct)
                    .ConfigureAwait(false);
            CheckClosure(root, catalog);
            for (int i = 0; i < catalog.Entries.Length; ++i)
            {
                var segment = catalog.Entries[i].Segment;
                await admission.GetAsync(store.PathOf(segment.Id), segment.Bytes, segment.Bytes, (s, token) =>
                {
                    _ = IndexSegment.OpenPinned(s, segment, limits.Index, token);
                    return ValueTask.FromResult(true);
                }, ct).ConfigureAwait(false);
            }
        }
        finally
        {
            if (Directory.Exists(store.DirectoryPath) && !Directory.EnumerateFileSystemEntries(store.DirectoryPath).Any())
                Directory.Delete(store.DirectoryPath);
        }

        var view = new RepositoryReadView(files, files.Generation(expected), ct);
        try
        {
            // Validate every physical row across segments against root membership.
            // The aggregate header counts alone cannot establish pack coverage.
            view.ValidateIndex(ct);
            foreach (var manifest in root.Manifests)
            {
                await AcquireManifestAsync(files, admission, manifest, ct).ConfigureAwait(false);
                await view.CheckManifestAsync(manifest, null, ct).ConfigureAwait(false);
            }
            return view;
        }
        catch
        {
            view.Dispose();
            throw;
        }
    }

    private static async Task AcquireManifestAsync(PublicationFiles files, MetadataObjects.Admission admission,
        ManifestDescriptor manifest, CancellationToken ct)
    {
        await admission.GetAsync(files.ManifestPath(manifest.Digest), manifest.Bytes, manifest.Bytes,
            async (s, token) =>
            {
                var digest = Hash256.FromBytes(await SHA256.HashDataAsync(s, token).ConfigureAwait(false));
                if (!digest.FixedTimeEquals(manifest.Digest))
                    throw new InvalidDataException("Remote manifest representation differs from the root.");
                s.Position = 0;
                var result = await ChunkManifest.VerifyManifestAsync(s, token).ConfigureAwait(false);
                if (!result.IsValid || result.Manifest.ManifestId != manifest.Id ||
                    result.Manifest.HashSuite != manifest.Suite || result.Manifest.PhysicalLength != manifest.Bytes)
                    throw new InvalidDataException("Remote manifest identity differs from the root.");
                return true;
            }, ct).ConfigureAwait(false);
    }

    private void CheckClosure(RepositoryRoot root, IndexCatalog catalog)
    {
        long left = _maxBytes - MetadataHttpSource.RefBytes - CatalogGeneration.ImageBytes - catalog.Bytes -
                    _files.Limits.Size(root.Packs.Count, root.Manifests.Count);
        if (left < 0 || 3L + root.Manifests.Count + catalog.Entries.Length > _maxFiles)
            throw new IndexLimitException("Generation exceeds metadata cache capacity.");
        foreach (var descriptor in root.Manifests) Charge(descriptor.Bytes);
        foreach (var slot in catalog.Entries) Charge(slot.Segment.Bytes);

        void Charge(long bytes)
        {
            if (bytes > left) throw new IndexLimitException("Generation exceeds metadata byte quota.");
            left -= bytes;
        }
    }

    // Only the local snapshot constructor consumes this synthetic selector.
    // It never represents remote freshness, even after an interrupted process.
    private VerifiedRepositorySnapshot Snapshot(PublicationFiles files, RepositoryHead head, CancellationToken ct)
    {
        bool owned = false;
        try
        {
            using (var file = PublicationFiles.Create(_disk.RefPath))
            {
                owned = true;
                file.Write(CatalogGeneration.EncodeRef(MetadataObjects.LocalRef, head));
            }
            var snapshot = new VerifiedRepositorySnapshot(files.DirectoryPath, MetadataObjects.LocalRef, files.Limits, ct);
            if (snapshot.Head == head) return snapshot;
            snapshot.Dispose();
            throw new InvalidDataException("Local snapshot head changed during admission.");
        }
        finally
        {
            if (owned) File.Delete(_disk.RefPath);
        }
    }
}
