using System.Globalization;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Sockets;

namespace ChunkShift.Repository.PackLab;

// Experimental loopback client for #145. The transport validator binds successive
// reads. Only the separately pinned E2/GIC/GIX verifiers can approve the bytes.
internal sealed class V1HttpTransport : IDisposable
{
    internal sealed record VersionPin(string Tag, long Total);
    internal sealed record Attempt(int Slot, int Number, long Offset, int Requested, int Status, int Received,
        string Outcome);
    internal sealed class BadResponse(string reason) : Exception(reason);
    internal sealed class Exhausted(string reason, Exception inner) : IOException(reason, inner);

    private sealed class ConnectionTicket { internal int Used; }
    private static readonly HttpRequestOptionsKey<ConnectionTicket> Ticket = new("OneConnection");
    // A wave assigns each request its own sequential HTTP/1.1 lane. This
    // also prevents an internal retry from borrowing a peer's idle socket.
    private readonly HttpClient[] _lanes;
    private readonly bool[] _reusable;
    private readonly bool _keepAlive;
    private int _phase = -1;
    private int _connections;
    internal int Connections => Volatile.Read(ref _connections);
    private readonly List<Attempt> _attempts = [];
    private readonly Lock _lock = new();
    private int _active, _retries;
    internal int Peak { get; private set; }
    internal int Active => _active;
    internal IEnumerable<Attempt> Attempts => _attempts.OrderBy(a => a.Slot).ThenBy(a => a.Number);
    internal int AttemptMs { get; init; } = 3000;
    internal Action<int, bool>? Probe { get; set; }

    // Only the socket pool survives a batch. Counters, retry credit and
    // traces are always per-call and can only be reset after all writers drain.
    internal void BeginPhase(int phase)
    {
        if (_active != 0 || phase != _phase + 1) throw new InvalidOperationException("Invalid HTTP phase.");
        _phase = phase;
        _attempts.Clear();
        _retries = Peak = 0;
    }

    internal V1HttpTransport(string origin, int parallel, bool keepAlive = false)
    {
        var uri = new Uri(origin, UriKind.Absolute);
        if (uri.Port < 1 || origin != $"http://127.0.0.1:{uri.Port}/")
            throw new ArgumentException("Only a literal loopback origin is supported.", nameof(origin));
        if (parallel is < 1 or > 4) throw new ArgumentOutOfRangeException(nameof(parallel));
        _keepAlive = keepAlive;
        _reusable = new bool[parallel];
        _lanes = new HttpClient[parallel];
        for (int i = 0; i < parallel; ++i) _lanes[i] = CreateClient(uri);
    }

    private HttpClient CreateClient(Uri uri) =>
        new(new SocketsHttpHandler
        {
            UseProxy = false, UseCookies = false, AllowAutoRedirect = false,
            AutomaticDecompression = DecompressionMethods.None,
            MaxConnectionsPerServer = 1, MaxResponseHeadersLength = 16, MaxResponseDrainSize = 0,
            // The handler can silently replay a GET on EOF before headers, even on a fresh socket.
            // Permit at most one connection per application attempt so the retry ledger is exact.
            PooledConnectionLifetime = _keepAlive ? Timeout.InfiniteTimeSpan : TimeSpan.Zero,
            ConnectCallback = async (context, token) =>
            {
                if (!context.InitialRequestMessage.Options.TryGetValue(Ticket, out var ticket) ||
                    Interlocked.Exchange(ref ticket.Used, 1) != 0)
                    throw new IOException("Disconnected before response headers.");
                var socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp) { NoDelay = true };
                try
                {
                    await socket.ConnectAsync(IPAddress.Loopback, context.DnsEndPoint.Port, token);
                    Interlocked.Increment(ref _connections);
                    return new NetworkStream(socket, ownsSocket: true);
                }
                catch
                {
                    socket.Dispose();
                    throw;
                }
            }
        }) { BaseAddress = uri, Timeout = Timeout.InfiniteTimeSpan };

    private static string Single(HttpHeaders headers, string key)
    {
        if (!headers.NonValidated.TryGetValues(key, out var values) || values.Count != 1)
            throw new BadResponse("Missing or repeated " + key);
        return values.First();
    }

    private static VersionPin Validate(HttpResponseMessage response, long? start, int count,
        VersionPin? version, int directoryLimit)
    {
        var headers = response.Headers;
        var body = response.Content.Headers;
        if (response.StatusCode != (start.HasValue ? HttpStatusCode.PartialContent : HttpStatusCode.OK))
            throw new BadResponse("Unexpected HTTP status.");
        if (headers.Contains("Transfer-Encoding") || body.Contains("Content-Encoding") ||
            body.Contains("Content-Type") && (!MediaTypeHeaderValue.TryParse(Single(body, "Content-Type"), out var type)
                || type.MediaType?.Equals("application/octet-stream", StringComparison.OrdinalIgnoreCase) != true))
            throw new BadResponse("Unexpected representation or transfer coding.");
        if (!EntityTagHeaderValue.TryParse(Single(headers, "ETag"), out var tag) || tag.IsWeak || tag.Tag == "*" ||
            version != null && version.Tag != tag.Tag)
            throw new BadResponse("Invalid or changed strong ETag.");
        if (!int.TryParse(Single(body, "Content-Length"), NumberStyles.None, CultureInfo.InvariantCulture,
                out var size) || size <= 0 || (directoryLimit > 0 ? size > directoryLimit : size != count))
            throw new BadResponse("Invalid response length.");
        long total = size;
        if (start.HasValue)
        {
            if (!ContentRangeHeaderValue.TryParse(Single(body, "Content-Range"), out var range) ||
                !range.Unit.Equals("bytes", StringComparison.OrdinalIgnoreCase) ||
                range.From != start || range.To != checked(start.Value + count - 1) ||
                range.Length is not long length || length <= range.To)
                throw new BadResponse("Incorrect Content-Range.");
            total = length;
        }
        else if (body.Contains("Content-Range")) throw new BadResponse("Range on whole-object GET.");
        if (version != null && total != version.Total) throw new BadResponse("Changed object extent.");
        return new(tag.Tag, total);
    }

    // Only the standalone GIC has an initially unknown (but capped) length.
    // The destination is private to the current wave and unusable until all reads finish.
    internal async Task<(VersionPin Pin, Memory<byte> Body)> ReadAsync(int slot, string name, long? offset,
        Memory<byte> target, VersionPin? version, CancellationToken ct, int directoryLimit = 0, int lane = 0)
    {
        int filled = 0;
        for (int attempt = 1; ; ++attempt)
        {
            ct.ThrowIfCancellationRequested();
            long? start = offset + filled;
            int count = target.Length - filled;
            using var request = new HttpRequestMessage(HttpMethod.Get, name)
            {
                Version = HttpVersion.Version11, VersionPolicy = HttpVersionPolicy.RequestVersionExact
            };
            // An existing socket consumes this attempt's ticket too. If the
            // peer has closed it, reconnect only on a budgeted explicit retry.
            request.Options.Set(Ticket, new ConnectionTicket { Used = _reusable[lane] ? 1 : 0 });
            _reusable[lane] = false;
            if (_phase >= 0) request.Headers.Add("X-CS-Phase", _phase.ToString(CultureInfo.InvariantCulture));
            if (start.HasValue) request.Headers.Range = new(start.Value, checked(start.Value + count - 1));
            if (version != null) request.Headers.IfMatch.Add(new(version.Tag));
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(ct);
            deadline.CancelAfter(slot < 0 ? 3000 : AttemptMs);
            var token = deadline.Token;
            int status = 0, received = 0;
            string outcome = "rejected";
            lock (_lock) Peak = Math.Max(Peak, ++_active);
            try
            {
                using var response = await _lanes[lane].SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token);
                status = (int)response.StatusCode;
                version = Validate(response, start, count, version, directoryLimit);
                if (target.IsEmpty)
                {
                    count = checked((int)version.Total);
                    target = new byte[count];
                }
                using var body = await response.Content.ReadAsStreamAsync(token);
                while (received < count)
                {
                    int n = await body.ReadAsync(target.Slice(filled + received, Math.Min(65536, count - received)), token);
                    if (n == 0) throw new EndOfStreamException();
                    received += n;
                    if (received == n) Probe?.Invoke(slot, false);
                }
                ct.ThrowIfCancellationRequested();
                _reusable[lane] = _keepAlive && response.Headers.ConnectionClose != true;
                outcome = "ok";
                return (version, target);
            }
            catch (Exception ex) when (ex is OperationCanceledException or IOException or HttpRequestException)
            {
                if (ct.IsCancellationRequested)
                {
                    outcome = "cancelled";
                    ct.ThrowIfCancellationRequested();
                }
                outcome = ex switch
                {
                    OperationCanceledException when token.IsCancellationRequested => "timeout",
                    HttpRequestException { HttpRequestError: HttpRequestError.ConnectionError or HttpRequestError.ResponseEnded } => "disconnect",
                    HttpIOException { HttpRequestError: HttpRequestError.ResponseEnded } => "disconnect",
                    EndOfStreamException => "disconnect",
                    IOException { InnerException: SocketException } => "disconnect",
                    _ => "rejected"
                };
                if (ex is HttpRequestException { HttpRequestError: HttpRequestError.InvalidResponse
                    or HttpRequestError.ConfigurationLimitExceeded or HttpRequestError.HttpProtocolError })
                    throw new BadResponse("Malformed HTTP response.");
                if (outcome == "rejected") throw;
                lock (_lock)
                {
                    if (attempt >= 3 || _retries >= 4) throw new Exhausted(outcome, ex);
                    ++_retries;
                }
            }
            finally
            {
                // A zero-length error or cancellation after the final byte can
                // leave an idle connection behind. Retire only that lane so a
                // later attempt cannot use both an old socket and its ticket.
                if (_keepAlive && outcome != "ok")
                {
                    var previous = _lanes[lane];
                    _lanes[lane] = CreateClient(previous.BaseAddress!);
                    previous.Dispose();
                }
                lock (_lock)
                {
                    --_active;
                    _attempts.Add(new(slot, attempt, start ?? 0, count, status, received, outcome));
                }
            }
            // Never append to an ordinary GET. A range retry requests only
            // the missing suffix, under the same If-Match and absolute end.
            if (offset.HasValue) filled += received;
            var backoff = Task.Delay(10 * attempt, ct);
            Probe?.Invoke(slot, true);
            await backoff;
        }
    }

    public void Dispose()
    {
        foreach (var lane in _lanes) lane.Dispose();
    }
}
