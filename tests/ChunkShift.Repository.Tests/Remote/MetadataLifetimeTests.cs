using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.Tests.Remote;

public sealed partial class RemoteMetadataTests
{
    [Fact]
    public async Task QuotaCannotEvictAPinnedGenerationOrAdvanceItsReader()
    {
        byte[] image = [4, 3, 2, 1];
        var (head, pack) = await PublishAsync(image);
        await using var server = Serve();
        var origin = Origin(server);
        using var cache = new RemoteMetadataCache(_cache, origin, maxFiles: 5);
        using var before = await cache.PinAsync("main", head);
        var next = await new RepositoryStore(_origin).RebuildAsync("main", head);
        Assert.NotEqual(head, next.Head);
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinAsync("main", head));
        await Assert.ThrowsAsync<IndexLimitException>(() => cache.PinAsync("main", next.Head));
        AssertNoStaging();
        Assert.Throws<InvalidOperationException>(cache.Clear);
        Assert.Throws<InvalidOperationException>(cache.Dispose);

        using var http = new HttpRangeSource(new Uri(origin, pack.PackId.Value.ToHexLower() + ".pack"), Tag);
        using var output = new MemoryStream();
        await before.ToStreamAsync(0, 0, image.Length, output, location =>
        {
            Assert.Equal(head.Id.Value, location.Generation);
            return new(location, http.ReadAsync);
        });
        Assert.Equal(image, output.ToArray());
        before.Dispose();
        using var after = await cache.PinAsync("main", next.Head);
        Assert.Equal(next.Head, after.Head);
        Assert.Equal(5, after.CacheHits + after.ImmutableDownloads);
        Assert.False(File.Exists(Path.Combine(_cache, head.Id.Value.ToHexLower() + ".gen")));
        AssertNoStaging();
    }

    [Fact]
    public async Task ExactByteAndObjectCeilingsIncludeTheSyntheticSelector()
    {
        var (head, _) = await PublishAsync([9, 8, 7]);
        await using var server = Serve();
        var origin = Origin(server);
        long bytes;
        using (var cold = new RemoteMetadataCache(_cache, origin))
        using (var pin = await cold.PinAsync("main", head))
            bytes = pin.MetadataBytesDownloaded - MetadataHttpSource.RefBytes;
        Assert.Equal(bytes, Directory.EnumerateFiles(_cache, "*", SearchOption.AllDirectories)
            .Sum(name => new FileInfo(name).Length) + MetadataHttpSource.RefBytes);
        using (var exact = new RemoteMetadataCache(_cache, origin, bytes, 5))
        {
            using (var pin = await exact.PinAsync("main", head)) Assert.Equal(5, pin.CacheHits);
            exact.Clear();
        }
        using (var tooSmall = new RemoteMetadataCache(_cache, origin, bytes - 1, 5))
        {
            await Assert.ThrowsAsync<IndexLimitException>(() => tooSmall.PinAsync("main", head));
            Assert.True(Directory.EnumerateFiles(_cache, "*", SearchOption.AllDirectories)
                .Sum(name => new FileInfo(name).Length) <= bytes - 1);
            AssertNoStaging();
        }
        using var tooFew = new RemoteMetadataCache(_cache, origin, bytes, 4);
        await Assert.ThrowsAsync<IndexLimitException>(() => tooFew.PinAsync("main", head));
        AssertNoStaging();
    }

    [Fact]
    public async Task SimultaneousPinsShareDownloadsButEachRequiresItsOwnFreshRef()
    {
        var (head, _) = await PublishAsync([1, 2]);
        await using var server = Serve();
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        var pins = await Task.WhenAll(cache.PinAsync("main", head), cache.PinAsync("main", head));
        using var first = pins[0];
        using var second = pins[1];
        Assert.Equal(5, first.ImmutableDownloads + second.ImmutableDownloads);
        Assert.Equal(5, first.CacheHits + second.CacheHits);
        Assert.Equal(9, server.Requests);
        await Assert.ThrowsAsync<IndexLimitException>(() => cache.PinAsync("main", head));
        Assert.Equal(9, server.Requests);
        Assert.Throws<InvalidOperationException>(cache.Dispose);
        first.Dispose();
        first.Dispose();
        Assert.Throws<InvalidOperationException>(cache.Dispose);
        second.Dispose();
        cache.Dispose();
        await Assert.ThrowsAsync<ObjectDisposedException>(() => cache.PinAsync("main", head));
    }

    [Fact]
    public async Task CancellationReleasesAnAdmissionAndItsQueuedWaiter()
    {
        var (head, _) = await PublishAsync([9, 8, 7]);
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        int attempts = 0;
        await using var server = Serve(async (key, _, stream, ct) =>
        {
            if (!key.EndsWith(".gen", StringComparison.Ordinal) || Interlocked.Increment(ref attempts) != 1)
                return false;
            await SendAsync(stream, [1], ct, length: CatalogGeneration.ImageBytes);
            while (!File.Exists(Path.Combine(_cache, "download.tmp"))) await Task.Delay(10, ct);
            entered.SetResult();
            await Task.Delay(Timeout.Infinite, ct);
            return true;
        });
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        using var first = new CancellationTokenSource();
        using var second = new CancellationTokenSource();
        var inflight = cache.PinAsync("main", head, ct: first.Token);
        await entered.Task.WaitAsync(TimeSpan.FromSeconds(30));
        var waiting = cache.PinAsync("main", head, ct: second.Token);
        Assert.Throws<InvalidOperationException>(cache.Dispose);
        second.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => waiting);
        first.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => inflight);
        Assert.Equal(2, server.Requests);
        AssertNoStaging();
        Assert.Empty(Directory.GetFiles(_cache, "*.gen"));
        using var accepted = await cache.PinAsync("main", head);
        Assert.Equal(head, accepted.Head);
    }

    [Fact]
    public async Task RequestDeadlineCoversTheBodyAfterHeaders()
    {
        var (head, _) = await PublishAsync([7]);
        await using var server = Serve(async (_, body, stream, ct) =>
        {
            await SendAsync(stream, [1], ct, length: body.Length);
            await Task.Delay(Timeout.Infinite, ct);
            return true;
        });
        using var cache = new RemoteMetadataCache(_cache, Origin(server), requestTimeout: TimeSpan.FromSeconds(1));
        await Assert.ThrowsAsync<TimeoutException>(() => cache.PinAsync("main", head));
        AssertNoStaging();
    }

    [Fact]
    public async Task ActiveRestoreKeepsThePinUntilItsBorrowedReaderCloses()
    {
        var (head, _) = await PublishAsync([7, 8, 9]);
        await using var server = Serve();
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        using var pin = await cache.PinAsync("main", head);
        await Assert.ThrowsAsync<ArgumentException>(() =>
            pin.ToNewFileAsync(0, 0, 3, Path.Combine(_cache, "outside-quota"), _ => null));
        using var cancel = new CancellationTokenSource();
        using var output = new MemoryStream();
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var restore = pin.ToStreamAsync(0, 0, 3, output, pack => new(pack, async (_, _, _, ct) =>
        {
            entered.SetResult();
            await Task.Delay(Timeout.Infinite, ct);
        }), ct: cancel.Token);
        await entered.Task.WaitAsync(TimeSpan.FromSeconds(30));
        Assert.Throws<InvalidOperationException>(pin.Dispose);
        Assert.Throws<InvalidOperationException>(cache.Dispose);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            pin.ToStreamAsync(0, 0, 3, output, _ => null));
        cancel.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => restore);
        Assert.Equal(0, output.Length);
        pin.Dispose();
        await Assert.ThrowsAsync<ObjectDisposedException>(() => pin.ToStreamAsync(0, 0, 3, output, _ => null));
        cache.Clear();
    }

    [Fact]
    public async Task ExclusiveOwnerRecoversInterruptedStagingAndTruncatedCacheFailsClosed()
    {
        var (head, _) = await PublishAsync([7, 8, 9]);
        await using var server = Serve();
        var origin = Origin(server);
        using (var cache = new RemoteMetadataCache(_cache, origin))
        {
            Assert.ThrowsAny<IOException>(() => new RemoteMetadataCache(_cache, origin));
            using var pin = await cache.PinAsync("main", head);
            Assert.Equal(head, pin.Head);
        }
        File.WriteAllBytes(Path.Combine(_cache, "download.tmp"), [1, 2]);
        File.WriteAllBytes(Path.Combine(_cache, "ref-pinned.head"), [3, 4]);
        File.WriteAllBytes(Assert.Single(Directory.GetFiles(_cache, "*.gen")), [5]);
        using var recovered = new RemoteMetadataCache(_cache, origin);
        AssertNoStaging();
        await Assert.ThrowsAsync<InvalidDataException>(() => recovered.PinAsync("main", head));
        recovered.Clear();
        using var repaired = await recovered.PinAsync("main", head);
        Assert.Equal(5, repaired.ImmutableDownloads);
    }

    [Fact]
    public async Task RefusesUnownedFoldersAndUnexpectedPathsWithoutDeletingThem()
    {
        await using var server = Serve();
        var origin = Origin(server);
        string file = Path.Combine(_cache, "download.tmp");
        File.WriteAllBytes(file, [7]);
        Assert.ThrowsAny<IOException>(() => new RemoteMetadataCache(_cache, origin));
        Assert.Equal(new byte[] { 7 }, File.ReadAllBytes(file));
        File.Delete(file);
        using (var initialized = new RemoteMetadataCache(_cache, origin)) initialized.Clear();
        string unknown = Path.Combine(_cache, "unrelated");
        File.WriteAllBytes(unknown, [4, 5]);
        Assert.Throws<InvalidDataException>(() => new RemoteMetadataCache(_cache, origin));
        Assert.Equal(new byte[] { 4, 5 }, File.ReadAllBytes(unknown));
        if (OperatingSystem.IsWindows()) return;
        File.Delete(unknown);
        string outside = Path.Combine(_origin, "outside");
        File.WriteAllBytes(outside, [1, 2, 3]);
        File.CreateSymbolicLink(file, outside);
        Assert.Throws<InvalidDataException>(() => new RemoteMetadataCache(_cache, origin));
        Assert.Equal(new byte[] { 1, 2, 3 }, File.ReadAllBytes(outside));
    }
}
