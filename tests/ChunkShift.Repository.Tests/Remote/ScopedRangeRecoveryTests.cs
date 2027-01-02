using System.Net.Http.Headers;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.Tests.Remote;

public sealed partial class RemoteMetadataTests
{
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ReopeningAScopedCacheStillRequiresFullAdmissionOfOmittedSegments(bool indexed)
    {
        await using var target = new CommitOrigin();
        var (publication, payload) = await PublishSplitAsync(target, indexed);
        const int start = 13, length = 7;
        using (var cache = new RemoteMetadataCache(_cache, target.Origin, maxFiles: 5))
        using (var pin = await cache.PinRangeAsync("main", publication, 0, start, length))
            Assert.Equal(5, pin.ImmutableDownloads);

        // Only one GIX was needed. Damage a different segment on the origin.
        var selected = Assert.Single(target.Calls, p => Path.GetExtension(p.Key) == ".gix").Key;
        var omitted = target.Files.Keys.Order(StringComparer.Ordinal).First(k => k != selected && Path.GetExtension(k) == ".gix");
        var original = target.Files[omitted];
        var damaged = original.ToArray();
        damaged[^1] ^= 1;
        target.Files[omitted] = damaged;
        target.Calls.Clear();

        using var reopened = new RemoteMetadataCache(_cache, target.Origin);
        await Assert.ThrowsAsync<ArgumentException>(() =>
            reopened.PinRangeAsync("main", publication with { Receipt = null }, 0, start, length));
        Assert.Empty(target.Calls);
        using var scoped = await reopened.PinRangeAsync("main", publication, 0, start, length);
        Assert.Equal(5, scoped.CacheHits);
        Assert.Equal(0, scoped.ImmutableDownloads);
        Assert.Equal(2, target.Calls.Count);
        Assert.All(target.Calls, p => Assert.Equal(RefKey, p.Key));

        // A failed full admission must neither install the bad GIX nor revoke
        // the independent positive scope. The next full attempt must refetch it.
        await Assert.ThrowsAsync<InvalidDataException>(() => reopened.PinAsync("main", publication.Head));
        Assert.Single(target.Calls, p => p.Key == omitted);
        Assert.False(File.Exists(Path.Combine(_cache, omitted)));
        AssertNoStaging();
        using var output = new MemoryStream();
        await scoped.ToStreamAsync(0, start, length, output, p => RangeOf(target, p));
        Assert.Equal(payload[start..(start + length)], output.ToArray());

        target.Files[omitted] = original;
        using var full = await reopened.PinAsync("main", publication.Head);
        Assert.Equal(2, target.Calls.Count(p => p.Key == omitted));
        Assert.All(target.Calls, p => Assert.Equal("GET", p.Verb));
        using var restored = new MemoryStream();
        await full.ToStreamAsync(0, 0, payload.Length, restored, p => RangeOf(target, p));
        Assert.True(restored.ToArray().AsSpan().SequenceEqual(payload));
    }

    [Fact]
    public async Task ScopedRestoreRechecksTheWholeFrameAfterCancellationAndRetry()
    {
        await using var target = new CommitOrigin();
        var (publication, payload) = await PublishSplitAsync(target);
        using var cache = new RemoteMetadataCache(_cache, target.Origin, maxFiles: 5);
        const int start = 13, length = 7;
        using var pin = await cache.PinRangeAsync("main", publication, 0, start, length);
        await using var mirror = new RangeLoopback(async (request, stream, ct) =>
        {
            _requests.Enqueue(request);
            var data = target.Files[Key(request)];
            if (request.Number <= 2)
            {
                await SendAsync(stream, [], ct, "503 Busy");
                return;
            }

            var range = RangeHeaderValue.Parse(request.Headers["Range"]).Ranges.Single();
            int left = checked((int)range.From!.Value);
            int right = checked((int)range.To!.Value);
            var part = data[left..(right + 1)];
            // After a successful retry, change only a byte outside the logical slice.
            if (request.Number == 4) part[^1] ^= 1;
            await SendAsync(stream, part, ct, "206 Partial Content",
                FormattableString.Invariant($"Content-Range: bytes {left}-{right}/{data.Length}\r\n"));
        });

        using var cancel = new CancellationTokenSource();
        var attempts = new List<RangeOutcome>();
        using var remote = HttpRangeSource.ForRepository(Origin(mirror), maxConcurrency: 1, maxAttempts: 2,
            observe: row =>
            {
                attempts.Add(row.Outcome);
                if (attempts.Count == 1) cancel.Cancel();
            });
        RangeEndpoint Bind(RangePack pack) => remote.BindRepositoryPack(pack);
        using var output = new MemoryStream();
        var error = await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            pin.ToStreamAsync(0, start, length, output, Bind, ct: cancel.Token));
        Assert.Equal(cancel.Token, error.CancellationToken);
        Assert.Equal(RangeOutcome.Throttle, Assert.Single(attempts));
        Assert.Equal(1, mirror.Requests);
        Assert.Equal(0, remote.Retries);
        Assert.Empty(output.ToArray());

        var summary = await pin.ToStreamAsync(0, start, length, output, Bind);
        Assert.Equal(RangeOutcome.Throttle, attempts[1]);
        Assert.Equal(RangeOutcome.Success, attempts[2]);
        Assert.Equal(payload[start..(start + length)], output.ToArray());
        Assert.True(summary.Fetched > start + length);
        Assert.Equal(3, mirror.Requests);
        Assert.Equal(1, remote.Retries);

        string path = Path.Combine(_origin, "partial.output");
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            pin.ToNewFileAsync(0, start, length, path, Bind));
        Assert.False(File.Exists(path));
        Assert.Empty(Directory.GetFiles(_origin, "restore-*.tmp"));
        Assert.Equal(4, mirror.Requests);
        Assert.Equal(RangeOutcome.Success, attempts[^1]);
        await pin.ToNewFileAsync(0, start, length, path, Bind);
        Assert.Equal(payload[start..(start + length)], File.ReadAllBytes(path));
        Assert.Equal(5, mirror.Requests);
        Assert.Equal(1, remote.Retries);
        Assert.Single(_requests.Select(r => r.Headers["Range"]).Distinct());
    }
}
