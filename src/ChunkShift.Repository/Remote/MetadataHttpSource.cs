using System.Globalization;
using System.Net;
using System.Net.Http.Headers;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.Remote;

// Each cache has one admission lane and a separate, bounded full-object client.
// Paths come exclusively from checked ref names and content-addressed filenames.
internal sealed partial class MetadataHttpSource : IDisposable
{
    private readonly HttpClient _client;
    private readonly TimeSpan _timeout;
    private readonly RemoteObjectGrant? _grant;
    private readonly byte[] _buffer = new byte[64 << 10];

    internal MetadataHttpSource(Uri origin, TimeSpan timeout, RemoteObjectGrant? grant = null)
    {
        ValidateDirectory(origin);
        if (timeout.TotalMilliseconds is < 1 or > uint.MaxValue - 1)
            throw new ArgumentOutOfRangeException(nameof(timeout));

        _grant = grant;
        _timeout = timeout;
        _client = new HttpClient(new SocketsHttpHandler
        {
            AllowAutoRedirect = false,
            AutomaticDecompression = DecompressionMethods.None,
            UseCookies = false,
            UseProxy = origin.Scheme == Uri.UriSchemeHttps,
            ActivityHeadersPropagator = null,
            MaxConnectionsPerServer = 1,
            MaxResponseHeadersLength = 16,
            MaxResponseDrainSize = 0,
            PooledConnectionLifetime = TimeSpan.FromMinutes(5)
        }) { BaseAddress = origin, Timeout = Timeout.InfiniteTimeSpan };
    }

    internal static void ValidateDirectory(Uri origin)
    {
        ArgumentNullException.ThrowIfNull(origin);
        if (!origin.IsAbsoluteUri || origin.UserInfo.Length != 0 || origin.Fragment.Length != 0 ||
            origin.Query.Length != 0 || !origin.AbsolutePath.EndsWith('/') ||
            !(origin.Scheme == Uri.UriSchemeHttps || origin.Scheme == Uri.UriSchemeHttp &&
                IPAddress.TryParse(origin.IdnHost, out var address) && IPAddress.IsLoopback(address)))
            throw new ArgumentException("Expected a directory on HTTPS or a literal HTTP loopback address.", nameof(origin));
    }

    internal Uri Origin => _client.BaseAddress!;

    public void Dispose() => _client.Dispose();

    internal static EntityTagHeaderValue? RefValidator(string? version)
    {
        if (version == null) return null;
        if (version.Length is < 2 or > 512 || version.AsSpan(1, version.Length - 2).Contains('"') ||
            version.AsSpan().ContainsAnyExceptInRange('!', '~') ||
            !EntityTagHeaderValue.TryParse(version, out var tag) || tag.IsWeak || tag.Tag == "*" || tag.Tag != version)
            throw new ArgumentException("Expected a single quoted strong ref ETag.", nameof(version));
        return tag;
    }

    internal async Task CheckRefAsync(string name, RepositoryHead expected, EntityTagHeaderValue? version,
        CancellationToken ct)
    {
        CatalogGeneration.CheckName(name);
        byte[] bytes = new byte[RefBytes];
        await GetAsync($"ref-{name}.head", RefBytes, RefBytes, version, true, _ => new MemoryStream(bytes, writable: true), ct).ConfigureAwait(false);
        // GetAsync closes its destination. Parse only the complete fixed-size response.
        using var body = new MemoryStream(bytes, writable: false);
        if (CatalogGeneration.ReadRef(body, name) != expected)
            throw new InvalidDataException("Remote ref differs from the trusted generation and sequence.");
    }

    internal const int RefBytes = 96 + IndexWire.Footer;

    internal async Task<string?> GetAsync(string relative, long maximum, long? exact, EntityTagHeaderValue? version,
        bool mutable, Func<long, Stream> destination, CancellationToken ct)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(_timeout);
        var token = timeout.Token;
        try
        {
            var target = await TargetAsync(relative, null, token).ConfigureAwait(false);
            using var request = new HttpRequestMessage(HttpMethod.Get, target);
            request.Headers.AcceptEncoding.Add(new StringWithQualityHeaderValue("identity"));
            if (mutable)
                request.Headers.CacheControl = new CacheControlHeaderValue { NoCache = true, NoStore = true };
            if (version != null) request.Headers.IfMatch.Add(version);
            using var response = await _client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token)
                .ConfigureAwait(false);
            if (response.StatusCode == HttpStatusCode.PreconditionFailed)
                throw new InvalidDataException("Remote object version changed.");
            if (!response.IsSuccessStatusCode)
                throw new HttpRequestException("Object GET rejected.", null, response.StatusCode);
            var content = response.Content.Headers;
            if (response.StatusCode != HttpStatusCode.OK || content.Contains("Content-Range") ||
                content.Contains("Content-Encoding") || response.Headers.Contains("Transfer-Encoding") ||
                !content.NonValidated.TryGetValues("Content-Length", out var sizes) || sizes.Count != 1 ||
                !long.TryParse(sizes.ToString(), NumberStyles.None, CultureInfo.InvariantCulture, out long length) ||
                content.ContentLength != length || length <= 0 || exact != null && length != exact)
                throw new InvalidDataException("Expected an exact full metadata object.");
            if (length > maximum) throw new IndexLimitException("Metadata response exceeds the read limit.");
            if (version != null && (!response.Headers.NonValidated.TryGetValues("ETag", out var tags) ||
                                    tags.Count != 1 || tags.ToString() != version.Tag))
                throw new InvalidDataException("Missing or stale ref validator.");

            using var source = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
            using var sink = destination(length);
            for (long left = length; left > 0;)
            {
                var chunk = _buffer.AsMemory(0, (int)Math.Min(left, _buffer.Length));
                await source.ReadExactlyAsync(chunk, token).ConfigureAwait(false);
                await sink.WriteAsync(chunk, token).ConfigureAwait(false);
                left -= chunk.Length;
            }
            if (await source.ReadAsync(_buffer.AsMemory(0, 1), token).ConfigureAwait(false) != 0)
                throw new InvalidDataException("Metadata response exceeds Content-Length.");
            if (response.TrailingHeaders.NonValidated.Count != 0)
                throw new InvalidDataException("Unexpected full object trailers.");
            token.ThrowIfCancellationRequested();
            return response.Headers.NonValidated.TryGetValues("ETag", out var all) && all.Count == 1
                ? all.ToString() : null;
        }
        catch (HttpRequestException error)
        {
            throw new HttpRequestException(error.HttpRequestError, "Remote GET failed.", null, error.StatusCode);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            throw new OperationCanceledException(ct);
        }
        catch (OperationCanceledException) when (timeout.IsCancellationRequested)
        {
            throw new TimeoutException("Timed out reading the remote object.");
        }
    }
}
