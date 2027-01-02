using System.Net;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.Remote;

// Deployment contract, never inferred from successful GETs. An unqualified
// endpoint (including a CDN) can only use RemoteMetadataCache.
internal sealed record RemoteWritePolicy(bool ConditionalPut, bool RetainHistory,
    int MaxObjects = 4096, long MaxBytes = 4L << 30, long MaxLogicalBytes = 4L << 30);

internal readonly record struct RemotePublication(RepositoryHead Head, string StrongETag,
    bool AlreadyCurrent, int Created, int Verified, long VerifiedBytes)
{
    internal RemotePublisher.ReadReceipt? Receipt { get; init; }
}

internal sealed class RemotePublicationConflictException()
    : IOException("Remote ref differs from the intended transition. Reopen the winner before rebasing.");

internal sealed class RemoteOutcomeUnknownException(RepositoryHead head, Exception cause)
    : IOException("Ref update may have committed. Recheck the intended generation.", cause)
{
    internal RepositoryHead Candidate { get; } = head;
}

internal sealed class RemotePublicationCancelledException(RepositoryHead head, CancellationToken token)
    : OperationCanceledException("Cancellation after ref dispatch. Recheck the intended generation.", token)
{
    internal RepositoryHead Candidate { get; } = head;
}

// Serialize publication on this handle. Independent writers contend only
// on conditional requests. The origin must be strongly consistent and
// retain all objects. This implementation never issues DELETE or LIST.
internal sealed class RemotePublisher : IDisposable
{
    // A positive-only range read requires evidence of the full verification
    // above the transport. Only this publisher can issue the private subtype.
    // Copies of public counters and HTTP validators confer no such authority.
    internal abstract record ReadReceipt;
    private sealed record Issued(Uri Origin, string Name, RepositoryHead Head, string Validator,
        RepositoryReadView.VerifiedTotals Totals) : ReadReceipt;

    internal static void RequireReceipt(RemotePublication publication, Uri origin, string name, IndexLimits limits)
    {
        if (publication.Receipt is not Issued proof || proof.Origin != origin || proof.Name != name ||
            proof.Head != publication.Head || proof.Validator != publication.StrongETag)
            throw new ArgumentException("Expected a verified publication for this ref.", nameof(publication));
        var totals = proof.Totals;
        if (totals.MostCopies > 1)
            limits.CheckSegment(1, totals.MostCopies - 1, totals.MostCopies);
        if (totals.DecodedBytes > limits.MaxDecodedBytes || totals.LargestDecodedPack > limits.Pack.MaxDecodedBytes ||
            totals.LargestRawFrame > limits.Pack.MaxRawBytes || totals.LargestStoredFrame > limits.Pack.MaxStoredBytes)
            throw new IndexLimitException("Verified generation exceeds range reader limits.");
    }

    private readonly MetadataHttpSource _transport;
    private readonly RemoteWritePolicy _policy;
    private readonly RepositoryLimits _limits;
    private int _state;

    private readonly record struct ObjectImage(string Key, long Bytes, Hash256 Digest);
    private sealed record Version(RepositoryHead Head, EntityTagHeaderValue Tag);

    internal RemotePublisher(Uri origin, RemoteWritePolicy policy, RemoteObjectGrant? grant = null,
        RepositoryLimits? limits = null, TimeSpan? requestTimeout = null)
    {
        ArgumentNullException.ThrowIfNull(policy);
        if (!policy.ConditionalPut || !policy.RetainHistory)
            throw new NotSupportedException("Publication requires qualified conditional writes and retained history.");
        if (policy.MaxObjects is < 1 or > 65_536 || policy.MaxBytes < 1 || policy.MaxLogicalBytes < 1)
            throw new ArgumentOutOfRangeException(nameof(policy));
        _limits = limits ?? new();
        _limits.Validate();
        _policy = policy;
        _transport = new(origin, requestTimeout ?? TimeSpan.FromSeconds(30), grant);
    }

    public void Dispose()
    {
        int prior = Interlocked.CompareExchange(ref _state, 2, 0);
        if (prior == 1) throw new InvalidOperationException("Publication is in progress.");
        if (prior == 0) _transport.Dispose();
    }

    // Publish only a locally published, verified direct child of the
    // caller's trusted remote basis. A pin prevents concurrent local GC.
    internal async Task<RemotePublication> PublishAsync(string directory, string name, RepositoryHead candidate,
        RepositoryHead? parent, CancellationToken ct = default)
    {
        CatalogGeneration.CheckName(name);
        ct.ThrowIfCancellationRequested();
        int prior = Interlocked.CompareExchange(ref _state, 1, 0);
        ObjectDisposedException.ThrowIf(prior == 2, this);
        if (prior != 0) throw new InvalidOperationException("Publication is in progress.");
        try
        {
            var files = new PublicationFiles(directory, _limits, null);
            using var view = new RepositoryStore(files.DirectoryPath, _limits).Open(name, ct);
            if (view.Generation.Head != candidate || view.Generation.Parent != parent?.Id ||
                candidate.Sequence - 1 != (parent?.Sequence ?? 0))
                throw new InvalidDataException("Expected a published local successor of the trusted parent.");
            if (parent is { } basis) _ = files.Generation(basis);

            string key = $"ref-{name}.head";
            var current = await ObserveAsync(name, key, ct).ConfigureAwait(false);
            bool already = current?.Head == candidate;
            if (!already && current?.Head != parent) throw new RemotePublicationConflictException();

            // Fingerprint the complete transfer set before issuing the
            // first PUT. A full local scrub checks pack and projection
            // equality, including reused objects. No trust from an ETag.
            var images = await InventoryAsync(files, view, ct).ConfigureAwait(false);
            var totals = await view.VerifyWithTotalsAsync(ct).ConfigureAwait(false);
            await PublicationContent.CheckAsync(view, files.DirectoryPath, name, _limits, _policy.MaxLogicalBytes, ct)
                .ConfigureAwait(false);
            long bytes = 0;
            int created = 0;
            foreach (var image in images)
            {
                ct.ThrowIfCancellationRequested();
                if (!already)
                {
                    using var file = PublicationFiles.Read(Path.Combine(files.DirectoryPath, image.Key));
                    if (await _transport.PutAsync(image.Key, file, null, null, (image.Bytes, image.Digest), ct)
                        .ConfigureAwait(false)) ++created;
                }
                // Validate full object bytes even after 412. A pre-existing
                // object can be a winning installation or a name collision.
                await VerifyBodyAsync(image, ct).ConfigureAwait(false);
                bytes += image.Bytes;
            }

            var (observed, reused) = await FinalizeAsync(name, key, current, candidate, already, ct)
                .ConfigureAwait(false);
            return new(candidate, observed.Tag.Tag, reused, created, images.Count, bytes)
            {
                Receipt = new Issued(_transport.Origin, name, candidate, observed.Tag.Tag, totals)
            };
        }
        finally
        {
            Volatile.Write(ref _state, 0);
        }
    }

    private async Task<(Version Observed, bool Reused)> FinalizeAsync(string name, string key, Version? current,
        RepositoryHead candidate, bool already, CancellationToken ct)
    {
        bool sending = false;
        try
        {
            bool accepted = false;
            if (!already)
            {
                using var body = new MemoryStream(CatalogGeneration.EncodeRef(name, candidate), writable: false);
                accepted = await _transport.PutAsync(key, body, current?.Tag, () => sending = true, null, ct)
                    .ConfigureAwait(false);
                if (!accepted) sending = false;
            }
            var selected = await ObserveAsync(name, key, ct).ConfigureAwait(false);
            // Observing different bodies under one strong validator disproves
            // the origin's conditional replacement contract, even on a 412.
            if (current != null && selected != null && current.Head != selected.Head &&
                current.Tag.Tag == selected.Tag.Tag)
                throw new InvalidDataException("A changed remote ref reused its validator.");
            if (selected == null || selected.Head != candidate)
                throw new RemotePublicationConflictException();
            return (selected, !accepted);
        }
        catch (OperationCanceledException) when (sending && ct.IsCancellationRequested)
        {
            throw new RemotePublicationCancelledException(candidate, ct);
        }
        catch (Exception ex) when (sending && ex is not OutOfMemoryException)
        {
            throw new RemoteOutcomeUnknownException(candidate, ex);
        }
    }

    private async Task<Version?> ObserveAsync(string name, string key, CancellationToken ct)
    {
        byte[] bytes = new byte[MetadataHttpSource.RefBytes];
        string? tag;
        try
        {
            tag = await _transport.GetAsync(key, bytes.Length, bytes.Length, null, true,
                _ => new MemoryStream(bytes, writable: true), ct).ConfigureAwait(false);
        }
        catch (HttpRequestException ex) when (ex.StatusCode == HttpStatusCode.NotFound) { return null; }

        using var body = new MemoryStream(bytes, writable: false);
        var head = CatalogGeneration.ReadRef(body, name);
        try
        {
            var strong = MetadataHttpSource.RefValidator(tag);
            return strong == null ? throw new InvalidDataException("Missing strong ref validator.") : new(head, strong);
        }
        catch (ArgumentException) { throw new InvalidDataException("Invalid ref validator."); }
    }

    private async Task VerifyBodyAsync(ObjectImage image, CancellationToken ct)
    {
        using var hash = SHA256.Create();
        await _transport.GetAsync(image.Key, image.Bytes, image.Bytes, null, true,
            _ => new CryptoStream(Stream.Null, hash, CryptoStreamMode.Write, leaveOpen: true), ct).ConfigureAwait(false);
        if (hash.Hash == null || !Hash256.FromBytes(hash.Hash).FixedTimeEquals(image.Digest))
            throw new InvalidDataException("Remote object differs from the sealed publication.");
    }

    private async Task<List<ObjectImage>> InventoryAsync(PublicationFiles files, RepositoryReadView view,
        CancellationToken ct)
    {
        var generation = view.Generation;
        var index = files.Index(generation.IndexSpace);
        var catalog = index.OpenCatalog(generation.Catalog, ct);
        long count = 3L + view.Root.Packs.Count + catalog.Entries.Length + view.Root.Manifests.Count;
        if (count > _policy.MaxObjects) throw new IndexLimitException("Publication object budget exceeded.");
        var result = new List<ObjectImage>((int)count);
        long remaining = _policy.MaxBytes;
        async Task Include(string path)
        {
            ct.ThrowIfCancellationRequested();
            using var file = PublicationFiles.Read(path);
            long length = file.Length;
            if (length <= 0 || length > remaining) throw new IndexLimitException("Publication byte budget exceeded.");
            remaining -= length;
            var digest = Hash256.FromBytes(await SHA256.HashDataAsync(file, ct).ConfigureAwait(false));
            if (length != file.Length || file.Position != length)
                throw new InvalidDataException("Unstable publication input.");
            string relative = Path.GetRelativePath(files.DirectoryPath, path).Replace(Path.DirectorySeparatorChar, '/');
            result.Add(new(relative, length, digest));
        }

        foreach (var pack in view.Root.Packs)
            await Include(files.PackPath(pack.PackId)).ConfigureAwait(false);
        for (int i = 0; i < catalog.Entries.Length; ++i)
            await Include(index.PathOf(catalog.Entries[i].Segment.Id)).ConfigureAwait(false);
        await Include(index.PathOf(generation.Catalog)).ConfigureAwait(false);
        foreach (var manifest in view.Root.Manifests)
            await Include(files.ManifestPath(manifest.Digest)).ConfigureAwait(false);
        await Include(files.RootPath(generation.Root)).ConfigureAwait(false);
        await Include(files.GenerationPath(generation.Head.Id)).ConfigureAwait(false);
        return result;
    }
}
