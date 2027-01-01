using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository;

/// <summary>
/// Resolve one published ref for an entire restore. Only the ref selects the snapshot.
/// A staged generation on disk cannot grant access. Readers own independent caches.
/// </summary>
internal sealed class VerifiedRepositorySnapshot : IDisposable
{
    private readonly FileStream? _pin;
    public void Dispose() => _pin?.Dispose();
    private RepositoryHead Current
    {
        get
        {
            ObjectDisposedException.ThrowIf(_pin is { CanRead: false }, this);
            return Head;
        }
    }
    private readonly string _directory;
    private readonly RepositoryLimits _limits;
    internal RepositoryHead Head { get; }

    internal VerifiedRepositorySnapshot(string directory, string name, RepositoryLimits limits,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        var files = new PublicationFiles(directory, limits, null);
        _directory = files.DirectoryPath;
        _limits = files.Limits;
        using var opening = files.Pin(name);
        var head = files.Head(name) ?? throw new FileNotFoundException("No published ref.");
        Head = files.Generation(head).Head;
        ct.ThrowIfCancellationRequested();
        _pin = files.Pin(name);
    }

    internal Task<VerifiedPackSession> OpenPackAsync(PackId id, VerificationBudget budget,
        CancellationToken ct = default) =>
        VerifiedPackSession.OpenCatalogAsync(_directory, Current, id, _limits, budget, ct);

    internal VerifiedRangeReader OpenRanges(ReadOnlySpan<RangeEndpoint> endpoints, FetchPolicy? policy = null,
        CancellationToken ct = default) =>
        VerifiedRangeReader.FromCatalog(_directory, Current, _limits, endpoints, policy, ct);

    internal VerifiedRangeReader BindRanges(Func<RangePack, RangeEndpoint?> bind, FetchPolicy? policy = null,
        CancellationToken ct = default) =>
        VerifiedRangeReader.BindCatalog(_directory, Current, _limits, bind, policy, ct);

    // Resolve local paths from checked PackIds. Open handles only during
    // bounded reads so a wide window does not pin thousands of files.
    internal VerifiedRangeReader LocalRanges(FetchPolicy? policy = null, CancellationToken ct = default)
    {
        var files = new PublicationFiles(_directory, _limits, null);
        return BindRanges(pack =>
        {
            string path = files.PackPath(new PackId(pack.Id));
            async ValueTask Read(long offset, long total, Memory<byte> output, CancellationToken token)
            {
                token.ThrowIfCancellationRequested();
                using var handle = File.OpenHandle(path, FileMode.Open, FileAccess.Read,
                    FileShare.Read | FileShare.Delete, FileOptions.Asynchronous | FileOptions.RandomAccess);
                await RangeEndpoint.FromFile(pack, handle).Read(offset, total, output, token).ConfigureAwait(false);
            }
            return new(pack, Read);
        }, policy, ct);
    }
}
