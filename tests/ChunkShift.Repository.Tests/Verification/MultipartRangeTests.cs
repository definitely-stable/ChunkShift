using System.Net;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Text;

namespace ChunkShift.Repository.Tests;

public sealed partial class VerifiedRangeTests
{
    private const string Tag = "\"parts-v1\"";
    private const string Entity = "ETag: " + Tag + "\r\n";
    private const string Type = "Content-Type: multipart/byteranges; boundary=\"cuts\"\r\n";
    private const string One = "--cuts\r\nContent-Range: bytes 0-1/8\r\n\r\nab\r\n";
    private const string Two = "--cuts\r\nContent-Range: bytes 5-7/8\r\nContent-Length: 3\r\n\r\nfgh\r\n";
    private const string Tail = "--cuts--\r\n";
    private const string GoodParts = Two + One + Tail;
    private static readonly byte[] Alphabet = "abcdefgh"u8.ToArray();

    private static Task SendAsync(NetworkStream stream, string message, CancellationToken ct) =>
        stream.WriteAsync(Encoding.ASCII.GetBytes(message), ct).AsTask();

    private static string Response(string body, string headers = Entity + Type) =>
        FormattableString.Invariant($"HTTP/1.1 206 Partial Content\r\n{headers}Content-Length: {body.Length}\r\n\r\n{body}");

    private static async Task GetPairAsync(HttpRangeSource source, byte[] output, CancellationToken ct = default)
    {
        var batch = source.Endpoint(default, multipart: true).Batch!;
        TransferPart[] parts = [new(0, output.AsMemory(0, 2)), new(5, output.AsMemory(2, 3))];
        await batch(8, parts, ct);
    }

    [Fact]
    public async Task OnePlanSupportsLocalSingleCoalescedAndOutOfOrderMultipartReads()
    {
        var pack = await WriteAsync(A, B, C);
        ChunkSlice[] slices = [new(Key(C), 6, 2, 4, 0), Slice(A, 4), new(Key(C), 6, 0, 1, 10)];
        byte[] expected = "opqrabcdefm"u8.ToArray();
        using var output = new MemoryStream();
        using var local = pack.Reader();
        var reference = await local.RestoreAsync(slices, output);
        Assert.Equal(expected, output.ToArray());
        Assert.Equal(2, reference.Ranges);
        Assert.Equal(2, reference.SelectedFrames);
        await using var server = new RangeLoopback(async (request, stream, ct) =>
        {
            var ranges = RangeHeaderValue.Parse(request.Headers["Range"]).Ranges;
            if (ranges.Count == 1)
            {
                await RangeLoopback.RespondAsync(request, stream, pack.Bytes, Tag, "v1", ct);
                return;
            }
            Assert.Equal(2, ranges.Count);
            Assert.Equal(Tag, request.Headers["If-Match"]);
            var body = new StringBuilder();
            foreach (var range in ranges.Reverse())
            {
                int from = checked((int)range.From!.Value);
                int to = checked((int)range.To!.Value);
                body.Append(FormattableString.Invariant(
                    $"--cuts\r\nContent-Type: application/octet-stream\r\nContent-Range: bytes {from}-{to}/{pack.Bytes.Length}\r\n\r\n"));
                body.Append(Encoding.ASCII.GetString(pack.Bytes, from, to - from + 1));
                body.Append("\r\n");
            }
            await SendAsync(stream, Response(body.Append(Tail).ToString(), Entity + Type + "x-amz-version-id: v1\r\n"), ct);
        });
        using var source = new HttpRangeSource(server.Uri, Tag, "v1", maxConcurrency: 2);
        foreach (var (batch, gap, reads) in new[] { (false, 0, 2), (false, 6, 1), (true, 0, 1) })
        {
            int before = server.Requests;
            output.SetLength(0);
            using var reader = VerifiedRangeReader.FromRaw(Generation,
                [(pack.Index, source.Endpoint(pack.Identity, batch))], new(GapBytes: gap));
            var result = await reader.RestoreAsync(slices, output);
            Assert.Equal(expected, output.ToArray());
            Assert.Equal(reads, server.Requests - before);
            Assert.Equal(gap == 0 ? 2 : 1, result.Ranges);
            Assert.Equal(reference.TransferBytes + gap, result.TransferBytes);
            Assert.Equal(reference.VerifiedRepositoryBytes, result.VerifiedRepositoryBytes);
            Assert.Equal(reference.ReorderBytes, result.ReorderBytes);
        }
        Assert.True(source.MultipartAvailable);
        Assert.InRange(source.PeakConcurrency, 1, 2);
    }

    [Theory]
    [InlineData(200)]
    [InlineData(206)]
    [InlineData(416)]
    [InlineData(501)]
    public async Task UnsupportedMultipartIsRememberedAndNeverAuthorizesBytes(int status)
    {
        await using var server = new RangeLoopback(async (request, stream, ct) =>
        {
            if (request.Number == 1)
            {
                Assert.Contains(',', request.Headers["Range"]);
                string response = status switch
                {
                    206 => Response("XX", Entity + "Content-Range: bytes 0-1/8\r\n"),
                    200 => "HTTP/1.1 200 OK\r\n" + Entity + "Content-Length: 8\r\n\r\nXXXXXXXX",
                    _ => $"HTTP/1.1 {status} Unsupported\r\nContent-Length: 0\r\n\r\n"
                };
                await SendAsync(stream, response, ct);
                return;
            }
            await RangeLoopback.RespondAsync(request, stream, Alphabet, Tag, null, ct);
        });
        var events = new List<HttpRangeAttempt>();
        using var source = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 1, observe: events.Add);
        Assert.Null(source.MultipartAvailable);
        for (int i = 0; i < 2; ++i)
        {
            var output = new byte[5];
            await GetPairAsync(source, output);
            Assert.Equal("abfgh"u8.ToArray(), output);
            Assert.False(source.MultipartAvailable);
        }
        Assert.Equal(5, source.Requests);
        Assert.Equal(0, source.Retries);
        Assert.Equal(10, source.ReceivedBytes);
        Assert.Equal(RangeOutcome.CapabilityMismatch, events[0].Outcome);
        Assert.All(events.Skip(1), item => Assert.Equal(RangeOutcome.Success, item.Outcome));
    }

    [Fact]
    public async Task StaticServerMayPrecedeTheFirstBoundaryWithOneEmptyLine()
    {
        const string body = "\r\n" + GoodParts;
        await using var server = new RangeLoopback((_, stream, ct) => SendAsync(stream, Response(body), ct));
        using var source = new HttpRangeSource(server.Uri, Tag);
        var output = new byte[5];
        await GetPairAsync(source, output);
        Assert.Equal("abfgh"u8.ToArray(), output);
        Assert.True(source.MultipartAvailable);
        Assert.Equal(1, source.Requests);
        Assert.Equal(body.Length, source.ReceivedBytes);
    }

    public static IEnumerable<object[]> RejectedResponses()
    {
        foreach (string value in new[]
        {
            One + One + Tail, One + Tail, Two + One + Two + Tail, One + Two,
            "\r\n\r\n" + GoodParts, "\n" + GoodParts, " \r\n" + GoodParts,
            GoodParts + "tail", "preamble" + GoodParts, GoodParts + new string('x', 5000),
            GoodParts.Replace("Content-Length: 3", "Content-Length: 3\r\nContent-Length: 3", StringComparison.Ordinal), GoodParts.Replace("5-7/8", "4-6/8", StringComparison.Ordinal),
            GoodParts.Replace("0-1/8", "0-1/9", StringComparison.Ordinal),
            GoodParts.Replace("0-1/8", "0-1/*", StringComparison.Ordinal),
            GoodParts.Replace("Content-Length: 3", "Content-Length: 2", StringComparison.Ordinal),
            GoodParts.Replace("Content-Length: 3", "Content-Encoding: gzip", StringComparison.Ordinal),
            GoodParts.Replace("Content-Length: 3", "Content-Range: bytes 5-7/8", StringComparison.Ordinal),
            GoodParts.Replace("Content-Length: 3", new string('a', 1100), StringComparison.Ordinal),
            GoodParts.Replace("\r\n", "\n", StringComparison.Ordinal),
            GoodParts.Replace("fgh", "fg", StringComparison.Ordinal)
        }) yield return [Response(value)];
        foreach (string headers in new[]
        {
            Type, Entity + Type + Entity, Entity + Type + Type,
            Entity + Type + "Content-Range: bytes 0-1/8\r\n",
            Entity + Type + "Content-Encoding: gzip\r\n",
            Entity + "Content-Type: multipart/byteranges; boundary=cuts; boundary=a\r\n",
            Entity + "Content-Type: multipart/byteranges; boundary=" + new string('b', 71) + "\r\n",
            Entity + "Content-Type: multipart/byteranges; boundary=\"\"\r\n",
            Entity + "Content-Type: multipart/byteranges; boundary=\"abc def\"\r\n",
            Entity + "Content-Type: multipart/mixed; boundary=cuts\r\n",
            Entity + "Content-Range: bytes 2-3/8\r\n"
        }) yield return [Response(GoodParts, headers)];
        yield return ["HTTP/1.1 416 Range Error\r\nContent-Range: bytes */9\r\nContent-Length: 0\r\n\r\n"];
        yield return ["HTTP/1.1 200 OK\r\n" + Entity + "Content-Length: 7\r\n\r\nshorter"];
    }

    [Theory]
    [MemberData(nameof(RejectedResponses))]
    public async Task MalformedOrChangedMultipartIsNeverTreatedAsUnsupported(string message)
    {
        await using var server = new RangeLoopback((_, stream, ct) => SendAsync(stream, message, ct));
        using var source = new HttpRangeSource(server.Uri, Tag);
        var output = new byte[5];
        await Assert.ThrowsAsync<InvalidDataException>(() => GetPairAsync(source, output));
        Assert.Equal(new byte[5], output);
        Assert.Equal(1, source.Requests);
        Assert.Null(source.MultipartAvailable);
    }

    [Fact]
    public async Task RetryAndRenewKeepThePinAndTheRangeSet()
    {
        const string forbidden = "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n";
        const string throttle = "HTTP/1.1 429 Too Many Requests\r\nContent-Length: 0\r\nRetry-After: 0\r\n\r\n";
        List<HttpRangeAttempt> attempts = [];
        await using var server = new RangeLoopback(async (request, stream, ct) =>
        {
            Assert.Equal(Tag, request.Headers["If-Match"]);
            Assert.Equal("bytes=0-1, 5-7", request.Headers["Range"]);
            Assert.Equal(request.Number == 1 ? "GET /pack HTTP/1.1" : "GET /pack?renewed HTTP/1.1", request.Line);
            await SendAsync(stream, request.Number switch { 1 => forbidden, 2 => throttle, _ => Response(GoodParts) }, ct);
        });
        int renewals = 0;
        using var source = new HttpRangeSource(server.Uri, Tag, renew: (uri, _) =>
        {
            renewals++;
            return ValueTask.FromResult<Uri?>(new(uri, "?renewed"));
        }, observe: attempts.Add);
        var output = new byte[5];
        await GetPairAsync(source, output);
        Assert.Equal("abfgh"u8.ToArray(), output);
        Assert.Equal(3, source.Requests);
        Assert.Equal(2, source.Retries);
        Assert.Equal(1, renewals);
        Assert.Equal(RangeOutcome.RefreshAuthorization, attempts[0].Outcome);
        Assert.Equal(RangeOutcome.Throttle, attempts[1].Outcome);
        Assert.Equal(2, attempts[1].Limit);
        Assert.Equal(RangeOutcome.Success, attempts[2].Outcome);
        Assert.True(source.MultipartAvailable);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(2)]
    public async Task AuthorizationErrorsDoNotExposeSignedUrls(int mode)
    {
        const string query = "?signature=sentinel";
        await using var server = new RangeLoopback((_, stream, ct) => SendAsync(stream,
            "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n", ct));
        using var source = new HttpRangeSource(new Uri(server.Uri, query), Tag, renew: (uri, _) =>
            ValueTask.FromException<Uri?>(mode switch
            {
                0 => new TimeoutException(uri.ToString()),
                1 => new OperationCanceledException(uri.ToString()),
                _ => new FormatException(uri.ToString())
            }));
        var error = await Assert.ThrowsAsync<HttpRequestException>(() => GetPairAsync(source, new byte[5]));
        Assert.Equal(HttpStatusCode.Forbidden, error.StatusCode);
        Assert.DoesNotContain("sentinel", error.ToString(), StringComparison.Ordinal);
        Assert.Equal(1, source.Requests);
    }

    [Theory]
    [InlineData("/changed", 1)]
    [InlineData("https://example.org/pack", 1)]
    [InlineData("?retry", 2)]
    public async Task AuthorizationIsRenewedAtMostOnceAndOnlyForThePinnedPath(string value, int expected)
    {
        await using var server = new RangeLoopback((_, stream, ct) => SendAsync(stream,
            "HTTP/1.1 403 secret\r\nContent-Length: 0\r\n\r\n", ct));
        using var source = new HttpRangeSource(new Uri(server.Uri, "?sig=private"), Tag,
            renew: (uri, _) => ValueTask.FromResult<Uri?>(new(uri, value)));
        var error = await Assert.ThrowsAsync<HttpRequestException>(() => GetPairAsync(source, new byte[5]));
        Assert.Equal(HttpStatusCode.Forbidden, error.StatusCode);
        Assert.DoesNotContain("private", error.ToString(), StringComparison.Ordinal);
        Assert.Equal(expected, server.Requests);
    }

    [Fact]
    public async Task MultipartCancellationDoesNotRetryOrCacheACapability()
    {
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = new RangeLoopback(async (_, stream, ct) =>
        {
            await SendAsync(stream, Response(GoodParts)[..^6], ct);
            started.SetResult();
            await Task.Delay(Timeout.Infinite, ct);
        });
        using var source = new HttpRangeSource(server.Uri, Tag);
        using var stop = new CancellationTokenSource();
        var read = GetPairAsync(source, new byte[5], stop.Token);
        await started.Task.WaitAsync(TimeSpan.FromSeconds(10));
        stop.Cancel();
        var error = await Assert.ThrowsAnyAsync<OperationCanceledException>(() => read);
        Assert.Equal(stop.Token, error.CancellationToken);
        Assert.Equal(1, server.Requests);
        Assert.Null(source.MultipartAvailable);
    }

    [Fact]
    public async Task MultipartBoundsAreCheckedBeforeRequests()
    {
        await using var server = new RangeLoopback(Alphabet);
        using var source = new HttpRangeSource(server.Uri, Tag);
        var read = source.Endpoint(default, multipart: true).Batch!;
        var two = new byte[2];
        foreach (TransferPart[] parts in new TransferPart[][]
        {
            [new(2, two)], [new(-1, two), new(4, two)], [new(0, two), new(1, two)],
            [new(0, two), new(long.MaxValue, two)], [new(0, two), new(7, two)],
            [new(1, default), new(4, two)], new TransferPart[9]
        }) await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => read(8, parts, default).AsTask());
        TransferPart[] overlap = [new(0, two), new(4, two.AsMemory(1))];
        await Assert.ThrowsAsync<ArgumentException>(() => read(8, overlap, default).AsTask());
        TransferPart[] large = [new(0, new byte[FetchPolicy.MaximumRequest]), new(FetchPolicy.MaximumRequest, two)];
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => read(long.MaxValue, large, default).AsTask());
        Assert.Equal(0, source.Requests);
    }

    [Theory]
    [InlineData(true, 2, 6)]
    [InlineData(false, 1, 12)]
    public async Task LocalPreferencePrecedesCoverageRegardlessOfSourceOrder(bool prefer, int packs, int bytes)
    {
        var local = await WriteAsync(A);
        var full = await WriteAsync(A, B);
        await using var server = new RangeLoopback(full.Bytes);
        using var remote = new HttpRangeSource(server.Uri, "\"test-v1\"");
        using var reader = VerifiedRangeReader.FromRaw(Generation,
            [(full.Index, remote.Endpoint(full.Identity)), (local.Index, new(local.Identity, local.Read))],
            new(PreferLocal: prefer));
        using var output = new MemoryStream();
        var result = await reader.RestoreAsync(new[] { Slice(B), Slice(A, 6) }, output);
        Assert.Equal((byte[])[.. B, .. A], output.ToArray());
        Assert.Equal(packs, result.Packs);
        Assert.Equal(1, server.Requests);
        Assert.Equal(bytes, remote.ReceivedBytes);
    }

    [Fact]
    public async Task EndpointSplitsSinglesAndFallbackToItsOwnLowerRequestLimit()
    {
        await using var server = new RangeLoopback(Alphabet);
        using var source = new HttpRangeSource(server.Uri, "\"test-v1\"", maxRangeBytes: 2);
        byte[] output = new byte[5];
        await GetPairAsync(source, output);
        Assert.Equal("abfgh"u8.ToArray(), output);
        Assert.Null(source.MultipartAvailable);
        Assert.Equal(3, source.Requests);
        var read = source.Endpoint(default).Read;
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => read(4, 8, output, default).AsTask());
        Assert.Equal(3, source.Requests);
        await read(2, 8, output, default);
        Assert.Equal("cdefg"u8.ToArray(), output);
        Assert.Equal(6, source.Requests);
    }

    [Fact]
    public async Task AnObserverFailureCannotSelectAnotherPack()
    {
        var first = await WriteAsync(A);
        var next = await WriteAsync(A, B);
        if (string.CompareOrdinal(first.Identity.Id.ToHexLower(), next.Identity.Id.ToHexLower()) > 0)
            (first, next) = (next, first);
        await using var server = new RangeLoopback(first.Bytes, Tag);
        using var remote = new HttpRangeSource(server.Uri, Tag, observe: _ => throw new InvalidDataException("private"));
        using var reader = VerifiedRangeReader.FromRaw(Generation,
            [(first.Index, remote.Endpoint(first.Identity)), (next.Index, new(next.Identity, next.Read))],
            new(Alternates: 1));
        using var output = new MemoryStream();
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() =>
            reader.RestoreAsync(new[] { Slice(A) }, output));
        Assert.DoesNotContain("private", error.ToString(), StringComparison.Ordinal);
        Assert.Empty(output.ToArray());
        Assert.Equal(1, server.Requests);
    }

    [Theory]
    [InlineData(1, (1 << 20) - 1, 16 << 10, 4 << 20, 2)]
    [InlineData(16 << 10, 1, 16 << 10, 4 << 20, 2)]
    [InlineData(1, 16 << 10, 16 << 10, 4 << 20, 2)]
    [InlineData(1, (16 << 10) - 2, 16 << 10, 4 << 20, 1)]
    [InlineData(6, 6, 4 << 20, 6, 2)]
    [InlineData(6, 6, 4 << 20, 18, 1)]
    public async Task GapMustSaveARequestAtTheEffectiveReadLimit(int size, int gap, int limit, int cap, int expected)
    {
        byte[] left = new byte[size], right = new byte[size];
        right[0] = 1;
        var filler = new byte[gap];
        filler[0] = 2;
        var pack = await WriteAsync(left, filler, right);
        await using var server = new RangeLoopback(pack.Bytes);
        using var remote = new HttpRangeSource(server.Uri, "\"test-v1\"", maxRangeBytes: cap);
        using var reader = VerifiedRangeReader.FromRaw(Generation, [(pack.Index, remote.Endpoint(pack.Identity))],
            new(GapBytes: 1 << 20, RequestBytes: limit));
        using var output = new MemoryStream();
        var result = await reader.RestoreAsync(new[] { Slice(left), Slice(right, size) }, output);
        Assert.Equal((byte[])[.. left, .. right], output.ToArray());
        Assert.Equal(expected, result.Ranges);
        Assert.Equal(expected, server.Requests);
        Assert.Equal(2L * size + (expected == 1 ? gap : 0), remote.ReceivedBytes);
    }

    [Fact]
    public async Task GroupingCapsBothCountAndBytesAndPreservesOrderedRanges()
    {
        var pack = await WriteAsync(A, B, C);
        var endpoint = new RangeEndpoint(pack.Identity, pack.Read)
        {
            Batch = (_, _, _) => throw new InvalidOperationException()
        };
        var ranges = Enumerable.Range(0, 17).Select(i => new FetchRange(i * 3, 2, [])).ToArray();
        Dictionary<ChunkShift.Primitives.Hash256, RangeEndpoint> byPack = new() { [pack.Identity.Id] = endpoint };
        foreach (var (budget, counts) in new[] { (16, new[] { 8, 8, 1 }), (9, new[] { 4, 4, 4, 4, 1 }) })
        {
            var jobs = FetchJob.Group([new(pack.Identity, ranges)], byPack, budget).ToArray();
            Assert.Equal(counts, jobs.Select(job => job.Count));
            Assert.Equal(ranges, jobs.SelectMany(j => j.Ranges.Skip(j.Start).Take(j.Count)));
        }
    }

    [Fact]
    public async Task ACorruptSecondIntervalNeverCommitsForwardOutput()
    {
        var pack = await WriteAsync(A, B, C);
        var endpoint = new RangeEndpoint(pack.Identity, pack.Read)
        {
            Batch = async (total, requested, ct) =>
            {
                var parts = requested.ToArray();
                Assert.Equal(2, parts.Length);
                foreach (var item in parts)
                    await pack.Read(item.Offset, total, item.Bytes, ct);
                parts[1].Bytes.Span[0] ^= 1;
            }
        };
        using var reader = VerifiedRangeReader.FromRaw(Generation, [(pack.Index, endpoint)]);
        using var output = new MemoryStream();
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            reader.RestoreAsync(new[] { Slice(A), Slice(C, 6) }, output));
        Assert.Empty(output.ToArray());
    }
}
