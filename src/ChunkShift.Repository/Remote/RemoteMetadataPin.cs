using ChunkShift.Repository.Catalogs;

namespace ChunkShift.Repository.Remote;

// Each operation borrows this pin until both manifest and range cursors have
// closed. No independently disposable reader can outlive the eviction guard.
internal sealed class RemoteMetadataPin(
    RepositoryReadView view, VerifiedRepositorySnapshot snapshot, string directory,
    int hits, int downloads, long downloadedBytes, Action release, RemoteReadScope? scope) : IDisposable
{
    private int _state;
    private RepositoryReadView? _view = view;
    private VerifiedRepositorySnapshot? _snapshot = snapshot;
    private Action? _release = release;
    internal RepositoryHead Head { get; } = snapshot.Head;
    internal IReadOnlyList<ManifestDescriptor> Manifests =>
        (_view ?? throw new ObjectDisposedException(nameof(RemoteMetadataPin))).Root.Manifests;
    internal int CacheHits => hits;
    internal int ImmutableDownloads => downloads;
    internal long MetadataBytesDownloaded => downloadedBytes;

    public void Dispose()
    {
        int state = Interlocked.CompareExchange(ref _state, 2, 0);
        if (state == 2) return;
        if (state != 0) throw new InvalidOperationException("A restore is still using this pin.");
        _view!.Dispose();
        _snapshot!.Dispose();
        _release!();
        _view = null;
        _snapshot = null;
        _release = null;
    }

    internal Task<RestoreSummary> ToStreamAsync(int ordinal, long start, long length, Stream output,
        Func<RangePack, RangeEndpoint?> bind, FetchPolicy? policy = null, RestoreInputs? inputs = null,
        CancellationToken ct = default) =>
        RestoreAsync(ordinal, start, length, bind, policy, (manifest, reader) =>
            ManifestRestore.ToStreamAsync(manifest, reader, start, length, output, inputs, ct: ct), ct);

    internal Task<RestoreSummary> ToNewFileAsync(int ordinal, long start, long length, string destination,
        Func<RangePack, RangeEndpoint?> bind, FetchPolicy? policy = null, RestoreInputs? inputs = null,
        CancellationToken ct = default)
    {
        string path = Path.GetFullPath(destination);
        string relative = Path.GetRelativePath(directory, path);
        if (!Path.IsPathFullyQualified(relative) && !relative.StartsWith(".." + Path.DirectorySeparatorChar,
                StringComparison.Ordinal))
            throw new ArgumentException("Choose a destination outside the metadata cache.", nameof(destination));
        if (ct.IsCancellationRequested) return Task.FromCanceled<RestoreSummary>(ct);
        string parent = Path.GetDirectoryName(path) ??
            throw new ArgumentException("Expected a file destination.", nameof(destination));
        try
        {
            MetadataObjects.RequireOrdinaryDirectoryAncestry(parent);
        }
        catch (InvalidDataException ex)
        {
            throw new ArgumentException("Expected an ordinary destination directory outside the metadata cache.",
                nameof(destination), ex);
        }
        return RestoreAsync(ordinal, start, length, bind, policy, (manifest, reader) =>
            ManifestRestore.ToNewFileAsync(manifest, reader, start, length, path, inputs, ct: ct), ct);
    }

    private async Task<RestoreSummary> RestoreAsync(int ordinal, long start, long length,
        Func<RangePack, RangeEndpoint?> bind,
        FetchPolicy? policy, Func<ManifestWindows, VerifiedRangeReader, Task<RestoreSummary>> run, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        int state = Interlocked.CompareExchange(ref _state, 1, 0);
        ObjectDisposedException.ThrowIf(state == 2, this);
        if (state != 0) throw new InvalidOperationException("Use one restore at a time per metadata pin.");
        try
        {
            if (scope is { } range && (range.Ordinal != ordinal || range.Start != start || range.Length != length))
                throw new InvalidOperationException("Requested restore differs from the admitted range.");
            using var manifest = await ManifestWindows.OpenAsync(_view!, ordinal, ct).ConfigureAwait(false);
            using var reader = _snapshot!.BindRanges(bind, policy, ct);
            return await run(manifest, reader).ConfigureAwait(false);
        }
        finally
        {
            Volatile.Write(ref _state, 0);
        }
    }
}
