using System.Net;
using System.Net.Sockets;
using System.Text;

namespace ChunkShift.Repository.Tests;

public sealed class HttpRangeSourceTests
{
    private const string Tag = "\"pin\"";
    private const string Partial = "HTTP/1.1 206 Partial Content\r\n";
    private const string Extent = "Content-Range: bytes 1-3/5\r\n";
    private const string ETag = "ETag: " + Tag + "\r\n";
    private const string Version = "x-amz-version-id: v1\r\n";
    private const string Headers = Partial + Extent + ETag + Version;
    private const string Body = "Content-Length: 3\r\n\r\nbcd";
    private const string Good = Headers + Body;
    private const string Chunked = Headers + "Transfer-Encoding: chunked\r\n\r\n";
    private const string Throttle = "HTTP/1.1 429 Too Many Requests\r\nRetry-After: 0\r\nContent-Length: 0\r\n\r\n";

    [Fact]
    public async Task SingleRangeUsesTheExactPinAndReusesTheConnectionWithoutRetainingCookies()
    {
        await using var server = new RangeLoopback(async (request, stream, ct) =>
        {
            Assert.Equal("GET /pack?versionId=v1 HTTP/1.1", request.Line);
            Assert.Equal("bytes=1-3", request.Headers["Range"]);
            Assert.Equal(Tag, request.Headers["If-Match"]);
            Assert.Equal("identity", request.Headers["Accept-Encoding"]);
            Assert.False(request.Headers.ContainsKey("Cookie"));
            Assert.False(request.Headers.ContainsKey("Content-Length"));
            await WriteAsync(stream, Headers + "Content-Encoding: identity\r\nSet-Cookie: session=test\r\n" + Body, ct);
        });
        using var source = new HttpRangeSource(new Uri(server.Uri, "?versionId=v1"), Tag, "v1");
        var buffer = new byte[5];
        await source.ReadAsync(1, 5, buffer.AsMemory(1, 3), default);
        Assert.Equal(new byte[] { 0, 98, 99, 100, 0 }, buffer);
        await ReadAsync(source);
        Assert.Equal(2, server.Requests);
        Assert.Equal(1, server.Connections);
        Assert.Equal(2, source.Requests);
        Assert.Equal(0, source.Retries);
        Assert.Equal(6, source.ReceivedBytes);
    }

    [Fact]
    public async Task PinsShareOneOriginBudgetWithoutSharingObjectValidators()
    {
        const string sidecar = "\"other\"";
        await using var server = new RangeLoopback(async (request, stream, ct) =>
        {
            bool proof = request.Line == "GET /proof HTTP/1.1";
            Assert.Equal(proof ? sidecar : Tag, request.Headers["If-Match"]);
            await WriteAsync(stream, proof ? Good.Replace(Tag, sidecar, StringComparison.Ordinal) : Good, ct);
        });
        using var source = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 1);
        var read = source.Bind(new Uri(server.Uri, "/proof"), sidecar);
        Assert.Throws<ArgumentException>(() => source.Bind(new Uri("https://example.org/other"), Tag));
        var buffer = new byte[3];
        await Task.WhenAll(ReadAsync(source), read(1, 5, buffer, default).AsTask());
        Assert.Equal("bcd"u8.ToArray(), buffer);
        Assert.Equal(1, source.PeakConcurrency);
        Assert.Equal(2, source.Requests);
        Assert.Equal(1, server.Connections);
        source.Dispose();
        await Assert.ThrowsAsync<ObjectDisposedException>(() => read(1, 5, buffer, default).AsTask());
    }

    [Fact]
    public async Task UnversionedSourceReadsTheFinalExtentAndDoesNotTrustIdenticalTagsAsContent()
    {
        var data = "abcde"u8.ToArray();
        await using var server = new RangeLoopback(data, Tag);
        using var source = new HttpRangeSource(server.Uri, Tag);
        var result = new byte[1];
        await source.ReadAsync(4, data.Length, result, default);
        Assert.Equal((byte)'e', result[0]);
        data[^1] = (byte)'f';
        await source.ReadAsync(4, data.Length, result, default);
        Assert.Equal((byte)'f', result[0]); // Logical verification belongs to the caller.
        Assert.Equal(2, server.Requests);
    }

    [Fact]
    public async Task InvalidPolicyAndRangeAreRejectedBeforeAnyRequest()
    {
        await using var server = new RangeLoopback("abcde"u8.ToArray());
        foreach (var tag in new[] { "", "*", "pin", "W/\"pin\"", "\"a\",\"b\"", "\"a\r\nb\"" })
            Assert.Throws<ArgumentException>(() => new HttpRangeSource(server.Uri, tag));
        foreach (var version in new[] { "", "null", " ", "v1,v2", "v1\r\n" })
            Assert.Throws<ArgumentException>(() => new HttpRangeSource(server.Uri, Tag, version));
        foreach (var uri in new[] { "http://example.org/a", "ftp://127.0.0.1/a", "https://user@example.org/", "/a", "https://example.org/#fragment" })
            Assert.Throws<ArgumentException>(() => new HttpRangeSource(new Uri(uri, UriKind.RelativeOrAbsolute), Tag));
        Assert.Throws<ArgumentOutOfRangeException>(() => new HttpRangeSource(server.Uri, Tag, maxConcurrency: 0));
        Assert.Throws<ArgumentOutOfRangeException>(() => new HttpRangeSource(server.Uri, Tag, maxAttempts: 0));
        Assert.Throws<ArgumentOutOfRangeException>(() => new HttpRangeSource(server.Uri, Tag, timeout: TimeSpan.Zero));
        Assert.Throws<ArgumentOutOfRangeException>(() => new HttpRangeSource(server.Uri, Tag, maxRangeBytes: 0));

        Assert.Throws<ArgumentOutOfRangeException>(() => new HttpRangeSource(server.Uri, Tag, maxConcurrency: 17));
        Assert.Throws<ArgumentOutOfRangeException>(() => new HttpRangeSource(server.Uri, Tag, maxAttempts: 9));
        Assert.Throws<ArgumentOutOfRangeException>(() => new HttpRangeSource(server.Uri, Tag, maxRangeBytes: int.MaxValue));
        using var source = new HttpRangeSource(server.Uri, Tag, maxRangeBytes: 3);
        foreach (var (offset, total, length) in new (long, long, int)[]
                 { (-1, 5, 1), (0, -1, 1), (0, 5, 4), (5, 5, 1), (6, 5, 0), (long.MaxValue - 1, long.MaxValue, 2) })
            await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() =>
                source.ReadAsync(offset, total, new byte[length], default).AsTask());
        await source.ReadAsync(5, 5, Memory<byte>.Empty, default);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => ReadAsync(source, new CancellationToken(true)));
        Assert.Equal(0, source.Requests);
        Assert.Equal(0, server.Requests);
    }

    [Theory]
    [InlineData("HTTP/1.1 200 OK\r\n" + Extent + ETag + Version + Body)]
    [InlineData(Partial + ETag + Version + Body)]
    [InlineData(Partial + "Content-Range: bytes 0-2/5\r\n" + ETag + Version + Body)]
    [InlineData(Partial + "Content-Range: bytes 1-4/5\r\n" + ETag + Version + Body)]
    [InlineData(Partial + "Content-Range: bytes 1-3/6\r\n" + ETag + Version + Body)]
    [InlineData(Partial + "Content-Range: bytes 1-3/*\r\n" + ETag + Version + Body)]
    [InlineData(Partial + "Content-Range: items 1-3/5\r\n" + ETag + Version + Body)]
    [InlineData(Headers + Extent + Body)]
    [InlineData(Partial + Extent + Version + Body)]
    [InlineData(Partial + Extent + "ETag: W/\"pin\"\r\n" + Version + Body)]
    [InlineData(Partial + Extent + "ETag: \"PIN\"\r\n" + Version + Body)]
    [InlineData(Headers + ETag + Body)]
    [InlineData(Partial + Extent + ETag + Body)]
    [InlineData(Partial + Extent + ETag + "x-amz-version-id: v2\r\n" + Body)]
    [InlineData(Headers + Version + Body)]
    [InlineData(Headers + "Content-Encoding: gzip\r\n" + Body)]
    [InlineData(Headers + "Content-Type: multipart/byteranges; boundary=test\r\n" + Body)]
    [InlineData(Headers + "Content-Length: 2\r\n\r\nbc")]
    [InlineData(Headers + "Content-Length: 4\r\n\r\nbcde")]
    [InlineData(Headers + "Connection: close\r\n\r\nbcde")]
    [InlineData(Headers + "Transfer-Encoding: gzip, chunked\r\n\r\n3\r\nbcd\r\n0\r\n\r\n")]
    [InlineData(Chunked + "2\r\nbc\r\n0\r\n\r\n")]
    [InlineData(Chunked + "4\r\nbcde\r\n0\r\n\r\n")]
    [InlineData(Chunked + "3\r\nbcd\r\n0\r\nx-amz-version-id: v2\r\n\r\n")]
    public async Task InvalidResponseCannotBecomeANetworkRetry(string raw)
    {
        await using var server = new RangeLoopback((_, stream, ct) => WriteAsync(stream, raw, ct));
        using var source = new HttpRangeSource(server.Uri, Tag, "v1");
        await Assert.ThrowsAsync<InvalidDataException>(() => ReadAsync(source));
        Assert.Equal(1, source.Requests);
        Assert.Equal(0, source.Retries);
    }

    [Fact]
    public async Task ExactChunkedBodySucceedsAndAChangedValidatorOnTheNextRequestFails()
    {
        await using var server = new RangeLoopback((request, stream, ct) => WriteAsync(stream, request.Number == 1
            ? Chunked + "1\r\nb\r\n2\r\ncd\r\n0\r\n\r\n"
            : Partial + Extent + "ETag: \"next\"\r\n" + Version + Body, ct));
        using var source = new HttpRangeSource(server.Uri, Tag, "v1");
        await ReadAsync(source);
        await Assert.ThrowsAsync<InvalidDataException>(() => ReadAsync(source));
        Assert.Equal(3, source.ReceivedBytes);
        Assert.Equal(2, server.Requests);
    }

    [Fact]
    public async Task TruncatedDeclaredBodyFailsOnActualEof()
    {
        await using var server = new RangeLoopback(async (_, stream, ct) =>
        {
            await WriteAsync(stream, Headers + "Content-Length: 3\r\n\r\nbc", ct);
            stream.Socket.Shutdown(SocketShutdown.Send);
        });
        using var source = new HttpRangeSource(server.Uri, Tag);
        await Assert.ThrowsAsync<InvalidDataException>(() => ReadAsync(source));
        Assert.Equal(0, source.Retries);
    }

    [Theory]
    [InlineData(302)]
    [InlineData(307)]
    [InlineData(401)]
    [InlineData(403)]
    [InlineData(404)]
    [InlineData(409)]
    [InlineData(412)]
    [InlineData(416)]
    [InlineData(501)]
    public async Task RedirectOrPermanentFailureStopsWithoutExposingTheSignedRequest(int status)
    {
        await using var server = new RangeLoopback((_, stream, ct) => WriteAsync(stream,
            $"HTTP/1.1 {status} sensitive-text\r\nLocation: /other\r\nContent-Length: 0\r\n\r\n", ct));
        using var source = new HttpRangeSource(new Uri(server.Uri, "?sig=private"), Tag);
        var error = await Assert.ThrowsAsync<HttpRequestException>(() => ReadAsync(source));
        Assert.Equal((HttpStatusCode)status, error.StatusCode);
        Assert.DoesNotContain("private", error.ToString(), StringComparison.Ordinal);
        Assert.DoesNotContain("sensitive-text", error.ToString(), StringComparison.Ordinal);
        Assert.Equal(1, server.Requests);
        Assert.Equal(0, source.Retries);
    }

    [Theory]
    [InlineData(408)]
    [InlineData(429)]
    [InlineData(500)]
    [InlineData(502)]
    [InlineData(503)]
    [InlineData(504)]
    public async Task TransientFailureRetriesOnlyThePinnedRange(int status)
    {
        await using var server = new RangeLoopback((request, stream, ct) =>
        {
            Assert.Equal(Tag, request.Headers["If-Match"]);
            Assert.Equal("bytes=1-3", request.Headers["Range"]);
            return WriteAsync(stream, request.Number == 1
                ? $"HTTP/1.1 {status} transient\r\nContent-Length: 0\r\n\r\n" : Good, ct);
        });
        using var source = new HttpRangeSource(server.Uri, Tag);
        await ReadAsync(source);
        Assert.Equal(2, server.Requests);
        Assert.Equal(1, source.Retries);
        Assert.Equal(3, source.ReceivedBytes);
    }

    [Fact]
    public async Task HandlerCanReplayAnEarlyDisconnectWithinOneApplicationSend()
    {
        await using var server = new RangeLoopback((request, stream, ct) =>
        {
            if (request.Number != 1) return WriteAsync(stream, Good, ct);
            stream.Socket.Shutdown(SocketShutdown.Send);
            return Task.CompletedTask;
        });
        using var source = new HttpRangeSource(server.Uri, Tag, maxAttempts: 1);
        await ReadAsync(source);
        Assert.Equal(2, server.Requests);
        Assert.Equal(1, source.Requests);
        Assert.Equal(0, source.Retries);
        Assert.Equal(3, source.ReceivedBytes);
    }

    [Fact]
    public async Task RepeatedDisconnectsBeforeHeadersDoNotMultiplyTheHandlerReplayBudget()
    {
        await using var server = new RangeLoopback((_, stream, _) =>
        {
            stream.Socket.Shutdown(SocketShutdown.Send);
            return Task.CompletedTask;
        });
        using var source = new HttpRangeSource(server.Uri, Tag, maxAttempts: 3);
        var error = await Assert.ThrowsAsync<HttpRequestException>(() => ReadAsync(source));
        Assert.Equal(HttpRequestError.ResponseEnded, error.HttpRequestError);
        Assert.Equal(1, source.Requests);
        Assert.Equal(0, source.Retries);
        Assert.InRange(server.Requests, 1, 4);
    }

    [Fact]
    public async Task RetryAfterBeyondTheBoundStopsInsteadOfRetryingEarly()
    {
        const string busy = "HTTP/1.1 503 Busy\r\nRetry-After: 600\r\nContent-Length: 0\r\n\r\n";
        await using var server = new RangeLoopback((_, stream, ct) => WriteAsync(stream, busy, ct));
        using var source = new HttpRangeSource(server.Uri, Tag);
        var error = await Assert.ThrowsAsync<HttpRequestException>(() =>
            ReadAsync(source).WaitAsync(TimeSpan.FromSeconds(10)));
        Assert.Equal(HttpStatusCode.ServiceUnavailable, error.StatusCode);
        Assert.Equal(1, source.Requests);
        Assert.Equal(0, source.Retries);
    }

    [Fact]
    public async Task ThrottlingReducesConcurrencyAndSustainedSuccessRestoresItGradually()
    {
        await using var server = new RangeLoopback((request, stream, ct) =>
            WriteAsync(stream, request.Number == 1 ? Throttle : Good, ct));
        using var source = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 4);
        await ReadAsync(source);
        Assert.Equal(2, source.ConcurrencyLimit);
        await ReadAsync(source);
        await ReadAsync(source);
        Assert.Equal(3, source.ConcurrencyLimit);
        for (int i = 0; i < 10; ++i) await ReadAsync(source);
        Assert.Equal(4, source.ConcurrencyLimit);
    }

    [Fact]
    public async Task RepeatedThrottleStopsAtTheAttemptLimit()
    {
        await using var server = new RangeLoopback((_, stream, ct) => WriteAsync(stream, Throttle, ct));
        using var source = new HttpRangeSource(server.Uri, Tag, maxAttempts: 3);
        var error = await Assert.ThrowsAsync<HttpRequestException>(() => ReadAsync(source));
        Assert.Equal(HttpStatusCode.TooManyRequests, error.StatusCode);
        Assert.Equal(3, server.Requests);
        Assert.Equal(2, source.Retries);
        Assert.Equal(1, source.ConcurrencyLimit);
    }

    [Fact]
    public async Task SystemClockExpiresAStalledGetWithoutRetrying()
    {
        await using var server = new RangeLoopback((_, _, ct) => Task.Delay(Timeout.Infinite, ct));
        using var source = new HttpRangeSource(server.Uri, Tag, maxAttempts: 1, timeout: TimeSpan.FromSeconds(1));
        await Assert.ThrowsAsync<TimeoutException>(() => ReadAsync(source)).WaitAsync(TimeSpan.FromSeconds(10));
        Assert.Equal(0, source.ReceivedBytes);
        Assert.Equal(0, source.Retries);
    }

    [Fact]
    public async Task TimeoutContinuesThroughTheBodyAndReleasesCapacity()
    {
        var clock = new AttemptClock();
        var permitHeaders = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = new RangeLoopback(async (request, stream, ct) =>
        {
            if (request.Number == 1)
            {
                await permitHeaders.Task.WaitAsync(ct);
                await WriteAsync(stream, Headers + "Content-Length: 3\r\n\r\nb", ct);
                await Task.Delay(Timeout.Infinite, ct);
            }
            else await WriteAsync(stream, Good, ct);
        });
        using var source = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 1, maxAttempts: 1,
            timeout: TimeSpan.FromSeconds(1)) { AttemptClock = clock };

        // This wall-clock guard can only fail the test, never supply the expected timeout.
        using var guard = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        var first = ReadAsync(source);
        var original = Assert.Single(clock.Timers);
        permitHeaders.SetResult();
        while (source.ReceivedBytes == 0 && !first.IsCompleted) await Task.Delay(1, guard.Token);
        Assert.Equal(1, source.ReceivedBytes);
        Assert.False(first.IsCompleted);

        // A queued GET has its own deadline before admission. Expire the original
        // pre-header timer only once the client has consumed the first body byte.
        var recovery = ReadAsync(source);
        Assert.Equal(2, clock.Timers.Count);
        Assert.Equal(1, source.Requests);
        original.Expire();
        await Assert.ThrowsAsync<TimeoutException>(() => first).WaitAsync(guard.Token);
        await recovery.WaitAsync(guard.Token);
        Assert.Equal(1, source.PeakConcurrency);
        Assert.Equal(2, server.Requests);
        Assert.Equal(2, source.Requests);
        Assert.Equal(0, source.Retries);
        Assert.Equal(4, source.ReceivedBytes);
        Assert.Equal(2, clock.Timers.Count);
        Assert.All(clock.Timers, timer => Assert.True(timer.Disposed));
    }

    private sealed class AttemptClock : TimeProvider
    {
        internal readonly List<Deadline> Timers = [];

        public override ITimer CreateTimer(TimerCallback callback, object? state, TimeSpan dueTime, TimeSpan period)
        {
            Assert.Equal(TimeSpan.FromSeconds(1), dueTime);
            Assert.Equal(Timeout.InfiniteTimeSpan, period);
            var timer = new Deadline(callback, state);
            Timers.Add(timer);
            return timer;
        }

        internal sealed class Deadline(TimerCallback callback, object? state) : ITimer
        {
            internal bool Disposed { get; private set; }

            internal void Expire()
            {
                Assert.False(Disposed);
                callback(state);
            }

            public bool Change(TimeSpan dueTime, TimeSpan period) => throw new NotSupportedException();
            public void Dispose() => Disposed = true;
            public ValueTask DisposeAsync() { Dispose(); return default; }
        }
    }

    [Fact]
    public async Task CancellationWhileWaitingAndReadingNeverRetries()
    {
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = new RangeLoopback(async (_, stream, ct) =>
        {
            await WriteAsync(stream, Headers + "Content-Length: 3\r\n\r\nb", ct);
            started.TrySetResult();
            await Task.Delay(Timeout.Infinite, ct);
        });
        using var source = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 1);
        using var active = new CancellationTokenSource();
        using var queued = new CancellationTokenSource();
        var first = ReadAsync(source, active.Token);
        await started.Task.WaitAsync(TimeSpan.FromSeconds(10));
        var second = ReadAsync(source, queued.Token);
        queued.Cancel();
        var cancelled = await Assert.ThrowsAnyAsync<OperationCanceledException>(() => second);
        Assert.Equal(queued.Token, cancelled.CancellationToken);
        active.Cancel();
        cancelled = await Assert.ThrowsAnyAsync<OperationCanceledException>(() => first);
        Assert.Equal(active.Token, cancelled.CancellationToken);
        Assert.Equal(1, server.Requests);
        Assert.Equal(0, source.Retries);
    }

    [Fact]
    public async Task DisposalRevokesActiveAndQueuedReadsAndRejectsFutureWork()
    {
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = new RangeLoopback(async (_, _, ct) =>
        {
            started.TrySetResult();
            await Task.Delay(Timeout.Infinite, ct);
        });
        using var source = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 1);
        var first = ReadAsync(source);
        await started.Task.WaitAsync(TimeSpan.FromSeconds(10));
        var second = ReadAsync(source);
        source.Dispose();
        await Assert.ThrowsAsync<ObjectDisposedException>(() => first);
        await Assert.ThrowsAsync<ObjectDisposedException>(() => second);
        await Assert.ThrowsAsync<ObjectDisposedException>(() => ReadAsync(source));
        Assert.Equal(1, server.Requests);
    }

    [Fact]
    public async Task ConcurrentRangeGetsRespectTheLimitAndReleaseEveryWaiter()
    {
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = new RangeLoopback(async (request, stream, ct) =>
        {
            if (request.Number == 2) entered.TrySetResult();
            await release.Task.WaitAsync(ct);
            await WriteAsync(stream, Good, ct);
        });
        using var source = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 2);
        var pending = Task.WhenAll(Enumerable.Range(0, 8).Select(_ => ReadAsync(source)));
        try
        {
            await entered.Task.WaitAsync(TimeSpan.FromSeconds(10));
            Assert.Equal(2, source.Requests);
        }
        finally { release.TrySetResult(); }

        await pending.WaitAsync(TimeSpan.FromSeconds(10));
        Assert.Equal(2, source.PeakConcurrency);
        Assert.Equal(8, server.Requests);
        Assert.Equal(24, source.ReceivedBytes);
    }

    private static Task WriteAsync(NetworkStream stream, string raw, CancellationToken ct) =>
        stream.WriteAsync(Encoding.ASCII.GetBytes(raw), ct).AsTask();

    private static async Task ReadAsync(HttpRangeSource source, CancellationToken ct = default)
    {
        var buffer = new byte[3];
        await source.ReadAsync(1, 5, buffer, ct);
        Assert.Equal("bcd"u8.ToArray(), buffer);
    }
}
