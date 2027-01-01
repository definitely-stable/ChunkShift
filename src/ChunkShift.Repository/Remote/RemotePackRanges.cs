using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository;

// No publisher session, precomputed PackId list or per-chunk HEAD is
// required. The trust anchor is the independently pinned catalog. The
// HTTP validator only prevents mixing representations inside a binding.
internal sealed partial class HttpRangeSource
{
    private RemoteObjectGrant? PackGrant { get; init; }

    internal static HttpRangeSource ForRepository(Uri origin, RemoteObjectGrant? grant = null,
        int maxConcurrency = 4, int maxAttempts = 3, TimeSpan? timeout = null, int maxRangeBytes = 4 << 20,
        Action<HttpRangeAttempt>? observe = null)
    {
        MetadataHttpSource.ValidateDirectory(origin);
        return new HttpRangeSource(new Pin(origin, null, null), maxConcurrency, maxAttempts, timeout,
            maxRangeBytes, null, observe) { PackGrant = grant };
    }

    // One instance per eligible PackId in this window. No requests or
    // credentials for unselected alternatives. Reuse the endpoint's full
    // admission, cancellation, retry, multipart and observation policy.
    internal RangeEndpoint BindRepositoryPack(RangePack pack, bool multipart = false)
    {
        var directory = Volatile.Read(ref _primary);
        ObjectDisposedException.ThrowIf(directory == null, this);
        if (directory.ETag != null) throw new InvalidOperationException("Expected a repository origin.");
        var key = pack.Id.ToHexLower() + ".pack";
        ValueTask<Uri> Authorize(CancellationToken ct) =>
            MetadataHttpSource.AuthorizeAsync(directory.Uri, key, null, PackGrant, ct);
        var pin = new Pin(new Uri(directory.Uri, key), null, null, new(PackGrant == null ? null : Authorize));
        return Endpoint(pack, pin, multipart, null);
    }
}
