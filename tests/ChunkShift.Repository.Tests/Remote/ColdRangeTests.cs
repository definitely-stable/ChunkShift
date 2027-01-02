using System.Collections.Concurrent;
using System.Net.Http.Headers;
using ChunkShift.Primitives;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.Tests.Remote;

public sealed partial class RemoteMetadataTests
{
    // One static origin, no object listing, writer-side endpoint list,
    // uploaded tag database, HEAD or preliminary one-byte probe.
    private RangeLoopback ColdOrigin(Func<int, string?> validator)
    {
        int calls = 0;
        return new(async (request, stream, ct) =>
        {
            _requests.Enqueue(request);
            string key = Key(request).Split('?')[0];
            if (key.Contains("..", StringComparison.Ordinal) || key.Contains('\\') || Path.IsPathRooted(key))
                throw new InvalidOperationException("Unexpected test origin path.");
            byte[] data = File.ReadAllBytes(Path.Combine(_origin, key));
            if (!key.EndsWith(".pack", StringComparison.Ordinal))
            {
                await SendAsync(stream, data, ct);
                return;
            }

            var range = RangeHeaderValue.Parse(request.Headers["Range"]).Ranges.Single();
            int left = checked((int)range.From!.Value);
            int right = checked((int)range.To!.Value);
            string? tag = validator(Interlocked.Increment(ref calls));
            if (tag == "expired")
            {
                await SendAsync(stream, [], ct, "403 Denied");
                return;
            }
            // Deliberately allow mismatched If-Match here to test client
            // validation of a nonconforming response, including concurrent GETs.
            await SendAsync(stream, data[left..(right + 1)], ct, "206 Partial Content",
                FormattableString.Invariant($"Content-Range: bytes {left}-{right}/{data.Length}\r\n"), tag: tag);
        });
    }

    [Fact]
    public async Task ColdValidatorsScopeToAnEndpointAndRevalidateEveryWindow()
    {
        byte[] image = new byte[(9 << 20) + 71];
        var (head, pack) = await PublishAsync(image);
        int windows = 0;
        await using var server = ColdOrigin(_ => Volatile.Read(ref windows) == 1 ? Tag : "\"v2\"");
        var origin = Origin(server);
        using var remote = HttpRangeSource.ForRepository(origin, maxConcurrency: 1);
        using var cache = new RemoteMetadataCache(_cache, origin);
        using var pin = await cache.PinAsync("main", head);
        using var output = new MemoryStream();
        int metadata = server.Requests;
        var summary = await pin.ToStreamAsync(0, 0, image.Length, output, descriptor =>
        {
            Assert.Equal(pack.PackId.Value, descriptor.Id);
            Interlocked.Increment(ref windows);
            return remote.BindRepositoryPack(descriptor);
        }, new(Parallelism: 1));
        Assert.True(windows >= 2);
        Assert.Equal(windows, summary.Windows);
        Assert.Equal(image, output.ToArray());
        var requests = _requests.Skip(metadata).ToArray();
        Assert.Equal(windows, requests.Count(r => !r.Headers.ContainsKey("If-Match")));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ColdRestoreLearnsAValidatorFromTheFirstUsefulRange(bool indexed)
    {
        byte[] image = new byte[400_007];
        new Random(87).NextBytes(image);
        var (head, _) = await PublishAsync(image, indexed);
        await using var server = ColdOrigin(_ => Tag);
        var origin = Origin(server);
        using var remote = HttpRangeSource.ForRepository(origin, maxConcurrency: 1, maxRangeBytes: 32 << 10);
        using var cache = new RemoteMetadataCache(_cache, origin);
        using var pin = await cache.PinAsync("main", head);
        Assert.Equal(0, remote.Requests);
        int metadata = server.Requests;
        using var output = new MemoryStream();
        var summary = await pin.ToStreamAsync(0, 0, image.Length, output, pack => remote.BindRepositoryPack(pack),
            new(Parallelism: 1));
        Assert.Equal(image, output.ToArray());
        var requests = _requests.Skip(metadata).ToArray();
        Assert.True(requests.Length > 2);
        Assert.Equal(remote.Requests, requests.Length);
        Assert.Equal(summary.Fetched, remote.ReceivedBytes);
        Assert.Equal(image.LongLength, remote.ReceivedBytes);
        Assert.DoesNotContain("If-Match", requests[0].Headers.Keys);
        Assert.All(requests.Skip(1), req => Assert.Equal(Tag, req.Headers["If-Match"]));
        Assert.All(requests, req =>
        {
            Assert.EndsWith(".pack", Key(req), StringComparison.Ordinal);
            Assert.Contains("Range", req.Headers.Keys);
        });
    }

    [Theory]
    [InlineData(null)]
    [InlineData("*")]
    [InlineData("W/\"weak\"")]
    [InlineData("\"one\", \"two\"")]
    [InlineData("oversized")]
    [InlineData("changed")]
    [InlineData("parallel")]
    public async Task ColdReadsRejectMissingWeakOrInconsistentValidatorsBeforeOutput(string? tag)
    {
        var (head, _) = await PublishAsync(new byte[400_007]);
        await using var server = ColdOrigin(i => tag switch
        {
            "oversized" => "\"" + new string('x', 511) + "\"",
            "changed" or "parallel" => i == 1 ? Tag : "\"v2\"",
            _ => tag
        });
        var origin = Origin(server);
        using var remote = HttpRangeSource.ForRepository(origin, maxRangeBytes: 16 << 10);
        using var cache = new RemoteMetadataCache(_cache, origin);
        using var pin = await cache.PinAsync("main", head);
        using var output = new MemoryStream();
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            pin.ToStreamAsync(0, 0, 400_007, output, pack => remote.BindRepositoryPack(pack),
                new(Parallelism: tag == "parallel" ? 4 : 1)));
        Assert.Equal(0, remote.Retries);
        Assert.Empty(output.ToArray());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ConcurrentInitialResponsesMustSelectTheSameTransportIdentity(bool consistent)
    {
        var both = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var server = new RangeLoopback(async (request, stream, ct) =>
        {
            _requests.Enqueue(request);
            if (_requests.Count == 2) both.TrySetResult();
            await both.Task.WaitAsync(ct);
            int i = checked((int)RangeHeaderValue.Parse(request.Headers["Range"]).Ranges.Single().From!.Value);
            await SendAsync(stream, [(byte)i], ct, "206 Partial Content",
                FormattableString.Invariant($"Content-Range: bytes {i}-{i}/2\r\n"),
                tag: i == 0 || consistent ? Tag : "\"second\"");
        });
        using var remote = HttpRangeSource.ForRepository(Origin(server), maxConcurrency: 2);
        var pack = new RangePack(default, default, default, HashSuiteIds.Sha256V1, 2, 1);
        var endpoint = remote.BindRepositoryPack(pack);
        byte[] output = [7, 7];
        var reads = new[]
        {
            endpoint.Read(0, 2, output.AsMemory(0, 1), default).AsTask(),
            endpoint.Read(1, 2, output.AsMemory(1, 1), default).AsTask()
        };
        if (consistent)
        {
            await Task.WhenAll(reads);
            Assert.Equal(new byte[] { 0, 1 }, output);
        }
        else
        {
            await Assert.ThrowsAsync<InvalidDataException>(() => Task.WhenAll(reads));
            await Assert.Single(reads, read => read.IsCompletedSuccessfully);
            Assert.Single(output, b => b == 7);
        }
        Assert.Equal(2, remote.PeakConcurrency);
        Assert.Equal(2, _requests.Count);
        Assert.All(_requests, req => Assert.DoesNotContain("If-Match", req.Headers.Keys));
    }

    [Fact]
    public async Task ColdRequestsRefreshOnlyForTheExactPackAndKeepTheirValidator()
    {
        var (head, _) = await PublishAsync(new byte[100_000]);
        await using var server = ColdOrigin(i => i == 2 ? "expired" : Tag);
        var origin = Origin(server);
        ConcurrentQueue<string> signed = [];
        ValueTask<Uri> Sign(string key, string? condition, CancellationToken ct)
        {
            ct.ThrowIfCancellationRequested();
            if (condition != null) throw new InvalidOperationException();
            signed.Enqueue(key);
            return ValueTask.FromResult(new Uri(origin, key + "?generation=" + signed.Count));
        }
        using var remote = HttpRangeSource.ForRepository(origin, Sign, maxConcurrency: 1, maxRangeBytes: 16 << 10);
        using var cache = new RemoteMetadataCache(_cache, origin);
        using var pin = await cache.PinAsync("main", head);
        int count = server.Requests;
        using var output = new MemoryStream();
        await pin.ToStreamAsync(0, 0, 100_000, output, pack => remote.BindRepositoryPack(pack), new(Parallelism: 1));
        Assert.Equal(new byte[100_000], output.ToArray());
        Assert.Equal(1, remote.Retries);
        Assert.Equal(remote.Requests, signed.Count);
        Assert.Single(signed.Distinct());
        var calls = _requests.Skip(count).ToArray();
        Assert.Equal(calls[1].Headers["Range"], calls[2].Headers["Range"]);
        Assert.NotEqual(calls[1].Line, calls[2].Line);
        Assert.All(calls.Skip(1), request => Assert.Equal(Tag, request.Headers["If-Match"]));
    }

    [Fact]
    public async Task ColdGrantCannotRedirectOrCauseARequestForAnUnselectedPack()
    {
        var (head, _) = await PublishAsync([2, 8, 3]);
        await using var server = ColdOrigin(_ => Tag);
        var origin = Origin(server);
        int grants = 0;
        using var remote = HttpRangeSource.ForRepository(origin, (_, _, _) =>
        {
            ++grants;
            return ValueTask.FromResult(new Uri(origin, "wrong.pack?secret"));
        });
        using var cache = new RemoteMetadataCache(_cache, origin);
        using var pin = await cache.PinAsync("main", head);
        using var output = new MemoryStream();
        await pin.ToStreamAsync(0, 1, 0, output, pack => remote.BindRepositoryPack(pack));
        Assert.Equal(0, grants);
        var failure = await Assert.ThrowsAsync<UnauthorizedAccessException>(() =>
            pin.ToStreamAsync(0, 0, 3, output, pack => remote.BindRepositoryPack(pack)));
        Assert.DoesNotContain("secret", failure.ToString(), StringComparison.Ordinal);
        Assert.Equal(1, grants);
        Assert.Equal(0, remote.Requests);
        Assert.Empty(output.ToArray());
    }

    [Fact]
    public async Task CancellationAtBindingPreventsDispatchAndReleasesTheMetadataPin()
    {
        byte[] image = new byte[65_537];
        new Random(114).NextBytes(image);
        var (head, _) = await PublishAsync(image, true);
        await using var server = ColdOrigin(_ => Tag);
        var origin = Origin(server);
        using var remote = HttpRangeSource.ForRepository(origin);
        using var cache = new RemoteMetadataCache(_cache, origin);
        using var output = new MemoryStream();
        using var cancel = new CancellationTokenSource();
        int bindings = 0;
        using (var pin = await cache.PinAsync("main", head))
        {
            int metadata = server.Requests;
            var failure = await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
                pin.ToStreamAsync(0, 0, image.Length, output, pack =>
                {
                    bindings++;
                    cancel.Cancel();
                    return remote.BindRepositoryPack(pack);
                }, ct: cancel.Token));
            Assert.Equal(cancel.Token, failure.CancellationToken);
            Assert.Equal(1, bindings);
            Assert.Equal(metadata, server.Requests);
            Assert.Equal(0, remote.Requests);
            Assert.Empty(output.ToArray());
        }

        using var next = await cache.PinAsync("main", head);
        await next.ToStreamAsync(0, 0, image.Length, output, pack => remote.BindRepositoryPack(pack));
        Assert.Equal(image, output.ToArray());
        Assert.True(remote.Requests > 0);
    }
}
