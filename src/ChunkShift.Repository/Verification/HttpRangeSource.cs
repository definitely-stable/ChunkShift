using System.Diagnostics;
using System.Globalization;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Sockets;

namespace ChunkShift.Repository;

/// <summary>
/// Pinned single and optional multi-range GETs against caller-pinned objects on one origin. The caller supplies any versioned
/// or presigned URI and owns the private destination. Discard it on failure and verify
/// its contents independently on success. A matching HTTP validator is not a digest.
/// </summary>
internal sealed partial class HttpRangeSource : IDisposable
{
    private readonly HttpClient _client;
    private sealed record Pin(Uri Uri, EntityTagHeaderValue? ETag, string? Version,
        FirstResponse? Discovery = null);

    // A cold reader can have the trusted index without provider ETags.
    // Learn a transport validator once per binding. Parallel initial
    // responses must agree even if both requests left without If-Match.
    private sealed class FirstResponse(Func<CancellationToken, ValueTask<Uri>>? authorize)
    {
        internal readonly Func<CancellationToken, ValueTask<Uri>>? Authorize = authorize;
        private EntityTagHeaderValue? _tag;
        internal EntityTagHeaderValue? Tag => Volatile.Read(ref _tag);

        internal bool Accepts(string? tag)
        {
            if (Tag is { } known) return tag == known.Tag;
            if (tag == null || tag.Length > 512 || !ValidTag(tag)) return false;
            var parsed = new EntityTagHeaderValue(tag);
            return (Interlocked.CompareExchange(ref _tag, parsed, null) ?? parsed).Tag == tag;
        }
    }
    private readonly int _maximum, _attempts, _maxBytes;
    private readonly TimeSpan _timeout;
    private readonly CancellationTokenSource _stop = new();
    private readonly Lock _gate = new();
    private TaskCompletionSource? _changed;
    private Pin? _primary;
    private int _limit, _active, _successes, _requests, _retries, _peak;
    private long _received;

    internal TimeProvider AttemptClock { private get; init; } = TimeProvider.System;

    // Count application sends and actual 206 body reads, including partial attempts.
    // HttpClient can replay an idempotent request before receiving any response bytes.
    internal int Requests => Volatile.Read(ref _requests);
    internal int Retries => Volatile.Read(ref _retries);
    internal int PeakConcurrency => Volatile.Read(ref _peak);
    internal long ReceivedBytes => Interlocked.Read(ref _received);
    internal int ConcurrencyLimit => Volatile.Read(ref _limit);

    internal HttpRangeSource(Uri uri, string strongETag, string? versionId = null, int maxConcurrency = 4,
        int maxAttempts = 3, TimeSpan? timeout = null, int maxRangeBytes = 4 * 1024 * 1024,
        Func<Uri, CancellationToken, ValueTask<Uri?>>? renew = null, Action<HttpRangeAttempt>? observe = null)
        : this(ValidateObject(uri, strongETag, versionId), maxConcurrency, maxAttempts, timeout, maxRangeBytes,
            renew, observe) { }

    private HttpRangeSource(Pin primary, int maxConcurrency, int maxAttempts, TimeSpan? timeout, int maxRangeBytes,
        Func<Uri, CancellationToken, ValueTask<Uri?>>? renew, Action<HttpRangeAttempt>? observe)
    {
        _renew = renew;
        _observe = observe;
        _primary = primary;
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(maxConcurrency);
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(maxAttempts);
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(maxRangeBytes);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(maxConcurrency, 16);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(maxAttempts, 8);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(maxRangeBytes, FetchPolicy.MaximumFetch);
        _timeout = timeout ?? TimeSpan.FromSeconds(30);
        if (_timeout.TotalMilliseconds is < 1 or > uint.MaxValue - 1)
            throw new ArgumentOutOfRangeException(nameof(timeout));

        _maximum = _limit = maxConcurrency;
        _attempts = maxAttempts;
        _maxBytes = maxRangeBytes;
        _client = new HttpClient(new SocketsHttpHandler
        {
            AllowAutoRedirect = false,
            AutomaticDecompression = DecompressionMethods.None,
            UseCookies = false,
            UseProxy = primary.Uri.Scheme == Uri.UriSchemeHttps,
            ActivityHeadersPropagator = null,
            MaxConnectionsPerServer = maxConcurrency,
            MaxResponseDrainSize = 0,
            PooledConnectionLifetime = TimeSpan.FromMinutes(5)
        }) { Timeout = Timeout.InfiniteTimeSpan };
    }

    private static bool ValidTag(string tag) =>
        tag.Length >= 2 && tag[0] == '"' && tag[^1] == '"' &&
        !tag.AsSpan(1, tag.Length - 2).Contains('"') && !tag.AsSpan().ContainsAnyExceptInRange('!', '~');

    private static Pin ValidateObject(Uri uri, string strongETag, string? versionId)
    {
        ArgumentNullException.ThrowIfNull(uri);
        ArgumentNullException.ThrowIfNull(strongETag);
        if (!uri.IsAbsoluteUri || uri.UserInfo.Length != 0 || uri.Fragment.Length != 0 ||
            !(uri.Scheme == Uri.UriSchemeHttps || uri.Scheme == Uri.UriSchemeHttp &&
                IPAddress.TryParse(uri.IdnHost, out var address) && IPAddress.IsLoopback(address)))
            throw new ArgumentException("Expected HTTPS or a literal HTTP loopback address.", nameof(uri));
        if (!ValidTag(strongETag))
            throw new ArgumentException("Expected a single quoted strong ETag.", nameof(strongETag));
        if (versionId is "" or "null" || versionId.AsSpan().ContainsAnyExceptInRange('!', '~') ||
            versionId.AsSpan().Contains(','))
            throw new ArgumentException("Expected an immutable provider version.", nameof(versionId));
        return new(uri, new EntityTagHeaderValue(strongETag), versionId);
    }

    // Related pack and outboard objects share one pool and throttle budget.
    // Operation-specific pins must never be attached to a different authority.
    internal RangeRead Bind(Uri uri, string strongETag, string? versionId = null)
    {
        var pin = Related(uri, strongETag, versionId);
        return (offset, total, output, ct) => ReadPinnedAsync(pin, offset, total, output, ct);
    }

    private Pin Related(Uri uri, string strongETag, string? versionId)
    {
        var primary = Volatile.Read(ref _primary);
        ObjectDisposedException.ThrowIf(primary == null, this);
        var pin = ValidateObject(uri, strongETag, versionId);
        if (uri.Scheme != primary.Uri.Scheme || uri.IdnHost != primary.Uri.IdnHost || uri.Port != primary.Uri.Port)
            throw new ArgumentException("Expected an object on the same origin.", nameof(uri));
        return pin;
    }

    internal ValueTask ReadAsync(long offset, long totalLength, Memory<byte> destination, CancellationToken ct) =>
        ReadPinnedAsync(null, offset, totalLength, destination, ct);

    private async ValueTask ReadPinnedAsync(Pin? pin, long offset, long totalLength,
        Memory<byte> destination, CancellationToken ct)
    {
        var primary = Volatile.Read(ref _primary);
        ObjectDisposedException.ThrowIf(primary == null, this);
        pin ??= primary;
        ct.ThrowIfCancellationRequested();
        ArgumentOutOfRangeException.ThrowIfNegative(offset);
        ArgumentOutOfRangeException.ThrowIfNegative(totalLength);
        if (destination.Length > _maxBytes || destination.Length > totalLength - offset)
            throw new ArgumentOutOfRangeException(nameof(destination), "Range exceeds the object or read limit.");
        if (destination.IsEmpty) return;
        _ = await RequestAsync(pin, offset, totalLength, destination, null, ct).ConfigureAwait(false);
    }

    private async ValueTask<bool> RequestAsync(Pin pin, long offset, long totalLength, Memory<byte> destination,
        TransferPart[]? parts, CancellationToken ct)
    {
        if (pin.ETag == null && pin.Discovery == null)
            throw new InvalidOperationException("Bind a pack before reading a directory.");
        bool refreshed = false;
        // Each attempt covers admission, headers, the entire body and EOF. A backoff
        // is bounded by the same interval. The caller can set a shorter deadline with ct.
        using var lifetime = CancellationTokenSource.CreateLinkedTokenSource(ct, _stop.Token);
        try
        {
            for (int attempt = 1; ; ++attempt)
            {
                // CancelAfter uses the system clock. Arm one timed source and
                // disconnect the lifetime callback before disposing the source.
                using var deadline = new CancellationTokenSource(_timeout, AttemptClock);
                using var link = lifetime.Token.UnsafeRegister(
                    static state => ((CancellationTokenSource)state!).Cancel(), deadline);
                bool entered = false, success = false, reduce = false, observerFailed = false;
                var outcome = RangeOutcome.Permanent;
                int active = 0;
                long started = Stopwatch.GetTimestamp();
                TimeSpan? retryAfter = null;
                try
                {
                    await EnterAsync(deadline.Token).ConfigureAwait(false);
                    entered = true;
                    active = Volatile.Read(ref _active);
                    var target = pin.Discovery?.Authorize is { } authorize
                        ? await authorize(deadline.Token).ConfigureAwait(false) : pin.Uri;
                    using var request = new HttpRequestMessage(HttpMethod.Get, target);
                    request.Headers.Range = parts == null
                        ? new RangeHeaderValue(offset, offset + destination.Length - 1)
                        : RequestedRanges(parts);
                    if ((pin.ETag ?? pin.Discovery?.Tag) is { } match) request.Headers.IfMatch.Add(match);
                    request.Headers.AcceptEncoding.Add(new StringWithQualityHeaderValue("identity"));
                    deadline.Token.ThrowIfCancellationRequested();
                    Interlocked.Increment(ref _requests);
                    if (attempt > 1) Interlocked.Increment(ref _retries);
                    using var response = await _client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead,
                        deadline.Token).ConfigureAwait(false);
                    if (parts != null && Unsupported(pin, response, totalLength, parts))
                    {
                        deadline.Token.ThrowIfCancellationRequested();
                        outcome = RangeOutcome.CapabilityMismatch;
                    }
                    else
                    {
                        if (response.StatusCode != HttpStatusCode.PartialContent)
                        {
                            if (response.IsSuccessStatusCode)
                                throw new InvalidDataException("Range GET requires a single 206 response.");
                            var retry = response.Headers.RetryAfter;
                            retryAfter = retry?.Delta ?? retry?.Date - DateTimeOffset.UtcNow;
                            throw new HttpRequestException("Range GET rejected.", null, response.StatusCode);
                        }

                        if (parts == null)
                        {
                            ValidateHeaders(pin, response, offset, totalLength, destination.Length);
                            await ReadBodyAsync(response, destination, deadline.Token).ConfigureAwait(false);
                        }
                        else
                        {
                            await ReadMultipartAsync(response, totalLength, parts, deadline.Token).ConfigureAwait(false);
                        }
                        deadline.Token.ThrowIfCancellationRequested();
                        success = true;
                        outcome = RangeOutcome.Success;
                    }
                }
                catch (OperationCanceledException) when (!lifetime.IsCancellationRequested && deadline.IsCancellationRequested)
                {
                    outcome = RangeOutcome.Timeout;
                    reduce = true;
                    if (!entered || attempt == _attempts) throw new TimeoutException("Range GET timed out.");
                }
                catch (OperationCanceledException)
                {
                    outcome = RangeOutcome.Cancelled;
                    throw;
                }
                catch (InvalidDataException)
                {
                    outcome = RangeOutcome.InvalidResponse;
                    throw;
                }
                catch (HttpRequestException error) when (error.StatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden)
                {
                    outcome = RangeOutcome.Authorization;
                    lifetime.Token.ThrowIfCancellationRequested();
                    if ((_renew == null && pin.Discovery?.Authorize == null) || refreshed || attempt == _attempts)
                        throw new HttpRequestException("Range authorization failed.", null, error.StatusCode);
                    outcome = RangeOutcome.RefreshAuthorization;
                }
                catch (HttpRequestException error)
                {
                    lifetime.Token.ThrowIfCancellationRequested();
                    reduce = error.StatusCode is HttpStatusCode.TooManyRequests or HttpStatusCode.ServiceUnavailable
                        or HttpStatusCode.RequestTimeout or HttpStatusCode.GatewayTimeout;
                    // A headerless EOF can already have exhausted the HTTP handler's
                    // own replay budget. Do not start a second retry loop for it.
                    bool transient = reduce || error.StatusCode is HttpStatusCode.InternalServerError or HttpStatusCode.BadGateway ||
                        error.HttpRequestError == HttpRequestError.ConnectionError;
                    outcome = error.StatusCode switch
                    {
                        HttpStatusCode.TooManyRequests or HttpStatusCode.ServiceUnavailable => RangeOutcome.Throttle,
                        HttpStatusCode.GatewayTimeout or HttpStatusCode.RequestTimeout => RangeOutcome.Timeout,
                        _ => transient ? RangeOutcome.Transient : RangeOutcome.Permanent
                    };
                    if (!transient || attempt == _attempts || retryAfter > _timeout)
                        throw new HttpRequestException(error.HttpRequestError, "Range GET failed.", null, error.StatusCode);
                }
                catch (IOException error) when (error.InnerException is SocketException)
                {
                    lifetime.Token.ThrowIfCancellationRequested();
                    outcome = RangeOutcome.Transient;
                    if (attempt == _attempts)
                        throw new HttpRequestException(HttpRequestError.ConnectionError, "Range connection lost.");
                }
                catch (HttpIOException)
                {
                    lifetime.Token.ThrowIfCancellationRequested();
                    outcome = RangeOutcome.InvalidResponse;
                    throw new InvalidDataException("Malformed or incomplete HTTP range body.");
                }
                finally
                {
                    if (entered) Leave(success, reduce);
                    try
                    {
                        _observe?.Invoke(new(attempt, parts?.Length ?? 1, active, ConcurrencyLimit,
                            lifetime.IsCancellationRequested ? RangeOutcome.Cancelled : outcome,
                            Stopwatch.GetElapsedTime(started)));
                    }
                    catch (Exception ex) when (ex is not OutOfMemoryException)
                    {
                        // Preserve any pending transfer exception. A failure
                        // in telemetry alone must not trigger an alternate.
                        observerFailed = true;
                    }
                }

                lifetime.Token.ThrowIfCancellationRequested();
                if (observerFailed) throw new InvalidOperationException("The HTTP attempt observer failed.");
                if (success) return true;
                if (outcome == RangeOutcome.CapabilityMismatch) return false;
                if (outcome == RangeOutcome.RefreshAuthorization)
                {
                    refreshed = true;
                    if (pin.Discovery?.Authorize != null) continue;
                    try
                    {
                        pin = await RenewAsync(pin, deadline.Token).ConfigureAwait(false);
                    }
                    catch (OperationCanceledException) when (!lifetime.IsCancellationRequested && deadline.IsCancellationRequested)
                    {
                        throw new TimeoutException("Range authorization renewal timed out.");
                    }
                    continue;
                }

                var delay = TimeSpan.FromMilliseconds((50 << Math.Min(attempt - 1, 5)) + Random.Shared.Next(25));
                if (retryAfter > delay) delay = retryAfter.Value;
                await Task.Delay(delay > _timeout ? _timeout : delay, lifetime.Token).ConfigureAwait(false);
            }
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            throw new OperationCanceledException(ct);
        }
        catch (OperationCanceledException) when (_stop.IsCancellationRequested)
        {
            throw new ObjectDisposedException(nameof(HttpRangeSource));
        }
    }

    private static void ValidateHeaders(Pin pin, HttpResponseMessage response, long start, long total, int length)
    {
        var content = response.Content.Headers;
        if (!ContentRangeHeaderValue.TryParse(Single(content, "Content-Range"), out var range) ||
            !range.Unit.Equals("bytes", StringComparison.OrdinalIgnoreCase) ||
            range.From != start || range.To != start + length - 1 || range.Length != total)
            throw new InvalidDataException("Range extent differs from the request.");
        ValidatePin(pin, response);
        var size = Single(content, "Content-Length");
        if (size != null && (!long.TryParse(size, NumberStyles.None, CultureInfo.InvariantCulture, out var n) || n != length))
            throw new InvalidDataException("Unexpected range length.");
        if (Single(content, "Content-Type")?.StartsWith("multipart/", StringComparison.OrdinalIgnoreCase) == true)
            throw new InvalidDataException("Multipart content returned for a single range.");
    }

    private static void ValidatePin(Pin pin, HttpResponseMessage response)
    {
        string? tag = Single(response.Headers, "ETag");
        bool matches = pin.Discovery?.Accepts(tag) ?? (pin.ETag != null && tag == pin.ETag.Tag);
        if (!matches || pin.Version != null && Single(response.Headers, "x-amz-version-id") != pin.Version)
            throw new InvalidDataException("Range representation changed or lacked the required validator.");
        var content = response.Content.Headers;
        var size = Single(content, "Content-Length");
        if (Single(content, "Content-Encoding") is { } encoding && !encoding.Equals("identity", StringComparison.OrdinalIgnoreCase) ||
            Single(response.Headers, "Transfer-Encoding") is { } transfer &&
                (size != null || !transfer.Equals("chunked", StringComparison.OrdinalIgnoreCase)))
            throw new InvalidDataException("Unsupported range encoding or framing.");
    }

    private static string? Single(HttpHeaders headers, string name)
    {
        if (!headers.NonValidated.TryGetValues(name, out var values)) return null;
        if (values.Count != 1) throw new InvalidDataException("Ambiguous range headers.");
        return values.ToString();
    }

    private async ValueTask ReadBodyAsync(HttpResponseMessage response, Memory<byte> destination, CancellationToken ct)
    {
        using var body = await response.Content.ReadAsStreamAsync(ct).ConfigureAwait(false);
        while (!destination.IsEmpty)
        {
            int n = await body.ReadAsync(destination, ct).ConfigureAwait(false);
            if (n == 0) throw new InvalidDataException("Incomplete range body.");
            Interlocked.Add(ref _received, n);
            destination = destination[n..];
        }
        // Chunked and close-delimited bodies need an explicit check beyond the requested extent.
        if (await body.ReadAsync(new byte[1], ct).ConfigureAwait(false) != 0)
        {
            Interlocked.Increment(ref _received);
            throw new InvalidDataException("Overlong range body.");
        }
        if (response.TrailingHeaders.NonValidated.Count != 0)
            throw new InvalidDataException("Unexpected range trailers.");
    }

    private async ValueTask EnterAsync(CancellationToken ct)
    {
        while (true)
        {
            Task wait;
            lock (_gate)
            {
                ct.ThrowIfCancellationRequested();
                if (_active < _limit)
                {
                    _peak = Math.Max(_peak, ++_active);
                    return;
                }
                wait = (_changed ??= new(TaskCreationOptions.RunContinuationsAsynchronously)).Task;
            }
            await wait.WaitAsync(ct).ConfigureAwait(false);
        }
    }

    private void Leave(bool success, bool reduce)
    {
        lock (_gate)
        {
            // Let existing transfers finish after a decrease. Add one slot after
            // more than a full window of consecutive successful transfers.
            --_active;
            if (!success) _successes = 0;
            if (reduce) _limit = Math.Max(1, _limit / 2);
            else if (success && _limit < _maximum && ++_successes > _limit)
            {
                ++_limit;
                _successes = 0;
            }
            if (_active < _limit)
            {
                _changed?.TrySetResult();
                _changed = null;
            }
        }
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref _primary, null) == null) return;
        _stop.Cancel();
        _client.Dispose();
        _stop.Dispose();
    }
}
