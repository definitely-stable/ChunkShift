using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.Tests.Remote;

public sealed partial class RemoteMetadataTests
{
    private static readonly RepositoryLimits Split = new() { Index = new() { MaxSegmentLocations = 1 } };

    private async Task<(RemotePublication Publication, byte[] Payload)> PublishSplitAsync(CommitOrigin target,
        bool indexed = true)
    {
        byte[] image = new byte[(1 << 20) + 77];
        new Random(148).NextBytes(image);
        var (batch, manifest) = await StageAsync(_origin, "input", image, indexed);
        var pack = Assert.Single(batch.Packs);
        var repo = new RepositoryStore(_origin, Split);
        var head = (await repo.PublishAsync("main", null, [pack], [manifest])).Head;
        using var remote = new RemotePublisher(target.Origin, Qualified, limits: Split);
        var result = await remote.PublishAsync(_origin, "main", head, null);
        Assert.True(target.Files.Keys.Count(path => Path.GetExtension(path) == ".gix") > 5);
        target.Calls.Clear();
        return (result, image);
    }

    private static RangeEndpoint RangeOf(CommitOrigin target, RangePack pack) =>
        new(pack, (offset, total, buffer, _) =>
        {
            var bytes = target.Files[pack.Id.ToHexLower() + ".pack"];
            Assert.Equal(total, bytes.Length);
            bytes.AsMemory((int)offset, buffer.Length).CopyTo(buffer);
            return ValueTask.CompletedTask;
        });

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task SingleByteFetchesOneSegmentAndBothRefsUnderExactDiskBudget(bool indexed)
    {
        await using var target = new CommitOrigin();
        var (publication, payload) = await PublishSplitAsync(target, indexed);
        long capacity = target.Files.Where(p => Path.GetExtension(p.Key) is not (".gix" or ".pack"))
            .Sum(p => p.Value.Length) + target.Files.First(p => Path.GetExtension(p.Key) == ".gix").Value.Length;
        using (var cache = new RemoteMetadataCache(_cache, target.Origin, maxBytes: capacity, maxFiles: 5))
        {
            await Assert.ThrowsAsync<IndexLimitException>(() => cache.PinAsync("main", publication.Head));
            cache.Clear(); // The failed full admission may have cached the generation and root.
            target.Calls.Clear();
            using var pin = await cache.PinRangeAsync("main", publication, 0, 0, 1);
            Assert.Equal(5, pin.ImmutableDownloads);
            Assert.Equal(0, pin.CacheHits);
            Assert.Equal(capacity + MetadataHttpSource.RefBytes, pin.MetadataBytesDownloaded);
            var calls = target.Calls.ToArray();
            Assert.Equal(7, calls.Length);
            Assert.All(calls, c => Assert.Equal("GET", c.Verb));
            Assert.Equal(RefKey, calls[0].Key);
            Assert.Equal(publication.StrongETag, calls[0].Match);
            Assert.Equal(RefKey, calls[^1].Key);
            Assert.Equal(publication.StrongETag, calls[^1].Match);
            var selected = Assert.Single(calls, c => Path.GetExtension(c.Key) == ".gix");
            await Assert.ThrowsAsync<IndexLimitException>(() => cache.PinAsync("main", publication.Head));
            using var output = new MemoryStream();
            await pin.ToStreamAsync(0, 0, 1, output, pack => RangeOf(target, pack));
            Assert.Equal(payload[..1], output.ToArray());
            target.Calls.Clear();
            using (var warm = await cache.PinRangeAsync("main", publication, 0, 0, 1))
            {
                Assert.Equal(5, warm.CacheHits);
                Assert.Equal(0, warm.ImmutableDownloads);
                Assert.Equal(2, target.Calls.Count);
                Assert.Equal(256, warm.MetadataBytesDownloaded);
            }

            // The final byte needs a different slot. It cannot evict this live pin.
            await Assert.ThrowsAsync<IndexLimitException>(() =>
                cache.PinRangeAsync("main", publication, 0, payload.Length - 1, 1));
            Assert.True(File.Exists(Path.Combine(_cache, selected.Key)));
            Assert.False(File.Exists(Path.Combine(_cache, "download.tmp")));
            pin.Dispose();
            target.Calls.Clear();
            using var other = await cache.PinRangeAsync("main", publication, 0, payload.Length - 1, 1);
            Assert.False(File.Exists(Path.Combine(_cache, selected.Key)));
            Assert.Equal(4, other.CacheHits);
            Assert.Equal(1, other.ImmutableDownloads);
            Assert.Equal(3, target.Calls.Count);
            using var end = new MemoryStream();
            await other.ToStreamAsync(0, payload.Length - 1, 1, end, pack => RangeOf(target, pack));
            Assert.Equal(payload[^1..], end.ToArray());
        }
        using var smaller = new RemoteMetadataCache(_cache, target.Origin, maxBytes: capacity - 1);
        await Assert.ThrowsAsync<IndexLimitException>(() => smaller.PinRangeAsync("main", publication, 0, 0, 1));
        smaller.Clear();
    }

    [Fact]
    public async Task RangePinDoesNotAuthorizeAnotherRangeEvenForTheSameFrame()
    {
        await using var target = new CommitOrigin();
        var (publication, payload) = await PublishSplitAsync(target);
        using var cache = new RemoteMetadataCache(_cache, target.Origin);
        using var pin = await cache.PinRangeAsync("main", publication, 0, 1, 11);
        using var output = new MemoryStream();
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            pin.ToStreamAsync(0, 0, 11, output, _ => throw new InvalidDataException()));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            pin.ToStreamAsync(1, 1, 11, output, _ => throw new InvalidDataException()));
        string destination = Path.Combine(_origin, "scoped.output");
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            pin.ToNewFileAsync(0, 1, 12, destination, _ => throw new InvalidDataException()));
        Assert.False(File.Exists(destination));
        Assert.Empty(output.ToArray());
        await pin.ToNewFileAsync(0, 1, 11, destination, p => RangeOf(target, p));
        Assert.Equal(payload[1..12], await File.ReadAllBytesAsync(destination));
        pin.Dispose();
        target.Calls.Clear();
        using var empty = await cache.PinRangeAsync("main", publication, 0, payload.Length, 0);
        await empty.ToStreamAsync(0, payload.Length, 0, output, _ => throw new InvalidDataException());
        Assert.Empty(output.ToArray());
        Assert.Equal(4, empty.CacheHits);
        Assert.Equal(2, target.Calls.Count);
    }

    [Fact]
    public async Task RangeReceiptBindsTheExactVerifiedOriginNameHeadAndVersion()
    {
        await using var target = new CommitOrigin();
        var (publication, payload) = await PublishSplitAsync(target);
        using var cache = new RemoteMetadataCache(_cache, target.Origin);
        foreach (var other in new[]
        {
            publication with { Receipt = null }, publication with { StrongETag = Tag },
            publication with { Head = default }, default
        })
            await Assert.ThrowsAsync<ArgumentException>(() => cache.PinRangeAsync("main", other, 0, 0, 1));
        await Assert.ThrowsAsync<ArgumentException>(() => cache.PinRangeAsync("next", publication, 0, 0, 1));
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() =>
            cache.PinRangeAsync("main", publication, 0, long.MaxValue, 1));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            cache.PinRangeAsync("main", publication, 0, 0, 1, new(true)));
        Assert.Empty(target.Calls);
        foreach (var altered in new[]
        {
            publication with { Verified = publication.Verified - 1 },
            publication with { VerifiedBytes = publication.VerifiedBytes - 1 },
            publication with { VerifiedBytes = publication.VerifiedBytes + 1 },
            publication with { VerifiedBytes = long.MinValue }
        })
            await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinRangeAsync("main", altered, 0, 0, 1));
        Assert.DoesNotContain(target.Calls, p => Path.GetExtension(p.Key) == ".gix");
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() =>
            cache.PinRangeAsync("main", publication, 1, 0, 0));
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() =>
            cache.PinRangeAsync("main", publication, 0, payload.Length, 1));
        cache.Clear();
        cache.Dispose();

        await using var second = new CommitOrigin();
        using var otherCache = new RemoteMetadataCache(_cache, second.Origin);
        await Assert.ThrowsAsync<ArgumentException>(() => otherCache.PinRangeAsync("main", publication, 0, 0, 1));
        Assert.Empty(second.Calls);
    }

    [Theory]
    [InlineData(".csm")]
    [InlineData(".gix")]
    public async Task SelectedFilesAreRecheckedOnHitsAndAfterFailedDownloads(string extension)
    {
        await using var target = new CommitOrigin();
        var (publication, _) = await PublishSplitAsync(target);
        using var cache = new RemoteMetadataCache(_cache, target.Origin);
        using (await cache.PinRangeAsync("main", publication, 0, 0, 1)) { }
        var selected = Assert.Single(target.Calls, c => Path.GetExtension(c.Key) == extension).Key;
        string local = Path.Combine(_cache, selected);
        var changed = await File.ReadAllBytesAsync(local);
        changed[^1] ^= 0x80;
        await File.WriteAllBytesAsync(local, changed);
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinRangeAsync("main", publication, 0, 0, 1));
        cache.Clear();

        byte[] original = target.Files[selected];
        target.Files[selected] = changed;
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinRangeAsync("main", publication, 0, 0, 1));
        Assert.False(File.Exists(local));
        Assert.False(File.Exists(Path.Combine(_cache, "download.tmp")));
        target.Files[selected] = original;
        using var repaired = await cache.PinRangeAsync("main", publication, 0, 0, 1);
        Assert.True(File.Exists(local));
    }

    [Fact]
    public async Task RefChangeBeforeFinalAdmissionReleasesEveryPartialPin()
    {
        await using var target = new CommitOrigin();
        var (publication, _) = await PublishSplitAsync(target);
        using var cache = new RemoteMetadataCache(_cache, target.Origin);
        int reads = 0;
        target.After = (call, response) => call.Key == RefKey && ++reads == 2 ? response with { Tag = Tag } : response;
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinRangeAsync("main", publication, 0, 0, 1));
        cache.Clear();
        target.After = null;
        using var verified = await cache.PinRangeAsync("main", publication, 0, 0, 1);
        Assert.Equal(5, verified.ImmutableDownloads);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RangePinHonorsTheVerifiedDecodedBudgetAcrossUnselectedSegments(bool total)
    {
        await using var target = new CommitOrigin();
        var (publication, payload) = await PublishSplitAsync(target);
        long bound = payload.LongLength;
        RepositoryLimits Budget(long cap) => Split with
        {
            Index = total ? Split.Index with { MaxDecodedBytes = cap } :
                Split.Index with { Pack = Split.Index.Pack with { MaxDecodedBytes = cap } }
        };
        using (var restricted = new RemoteMetadataCache(_cache, target.Origin, limits: Budget(bound - 1)))
        {
            await Assert.ThrowsAsync<IndexLimitException>(() => restricted.PinAsync("main", publication.Head));
            restricted.Clear();
            await Assert.ThrowsAsync<IndexLimitException>(() => restricted.PinRangeAsync("main", publication, 0, 0, 1));
            restricted.Clear();
        }
        using var exact = new RemoteMetadataCache(_cache, target.Origin, limits: Budget(bound));
        using var pin = await exact.PinRangeAsync("main", publication, 0, 0, 1);
        Assert.Equal(5, pin.ImmutableDownloads);
    }

    [Fact]
    public async Task VerifiedTotalsDistinguishAggregateLargestPackAndCopiesAcrossGenerations()
    {
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        var repo = new RepositoryStore(_origin);
        var first = await StageAsync(_origin, "one", [1], true);
        var one = Assert.Single(first.Batch.Packs);
        var g1 = (await repo.PublishAsync("main", null, [one], [first.Manifest])).Head;
        var firstReceipt = await remote.PublishAsync(_origin, "main", g1, null);
        var other = await StageAsync(_origin, "two", [2, 3, 4], false);
        var second = Assert.Single(other.Batch.Packs);
        var alternate = Assert.Single((await StageAsync(_origin, "three", [1], true)).Batch.Packs);
        var g2 = (await repo.PublishAsync("main", g1, [second, alternate], [other.Manifest])).Head;
        var receipt = await remote.PublishAsync(_origin, "main", g2, g1);
        using var view = repo.Open(g2);
        int requested = view.Root.Manifests.ToList().FindIndex(m => m.Suite == HashSuiteIds.Sha256V1);
        Assert.InRange(requested, 0, 1);
        var exact = new IndexLimits
        {
            MaxDecodedBytes = 5, MaxCopiesPerKey = 2,
            Pack = new() { MaxDecodedBytes = 3, MaxRawBytes = 3, MaxStoredBytes = 3 }
        };
        target.Calls.Clear();
        foreach (var limit in new[]
        {
            exact with { MaxDecodedBytes = 4 }, exact with { MaxCopiesPerKey = 1 },
            exact with { Pack = exact.Pack with { MaxDecodedBytes = 2 } },
            exact with { Pack = exact.Pack with { MaxRawBytes = 2 } },
            exact with { Pack = exact.Pack with { MaxStoredBytes = 2 } }
        })
        {
            using var refused = new RemoteMetadataCache(_cache, target.Origin, limits: new() { Index = limit });
            await Assert.ThrowsAsync<IndexLimitException>(() =>
                refused.PinRangeAsync("main", receipt, requested, 0, 1));
        }
        Assert.Empty(target.Calls);
        using var cache = new RemoteMetadataCache(_cache, target.Origin, limits: new() { Index = exact });
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinRangeAsync("main", firstReceipt, 0, 0, 1));
        target.Calls.Clear();
        using var pin = await cache.PinRangeAsync("main", receipt, requested, 0, 1);
        Assert.Single(target.Calls, p => Path.GetExtension(p.Key) == ".csm");
        Assert.Single(target.Calls, p => Path.GetExtension(p.Key) == ".gix");
        using var output = new MemoryStream();
        await pin.ToStreamAsync(requested, 0, 1, output, pack => RangeOf(target, pack));
        Assert.Equal(new byte[] { 2 }, output.ToArray());
        target.Calls.Clear();
        using var otherPin = await cache.PinRangeAsync("main", receipt, 1 - requested, 0, 1);
        var bound = new HashSet<Hash256>();
        using var otherOutput = new MemoryStream();
        await otherPin.ToStreamAsync(1 - requested, 0, 1, otherOutput, pack =>
        {
            bound.Add(pack.Id);
            return RangeOf(target, pack);
        });
        Assert.Equal(new byte[] { 1 }, otherOutput.ToArray());
        Assert.True(bound.SetEquals([one.PackId.Value, alternate.PackId.Value]));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RepeatedChunksAcrossWindowsKeepOnePinPerSegment(bool indexed)
    {
        byte[] expected = new byte[(9 << 20) + 71];
        var (head, _) = await PublishAsync(expected, indexed);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        var publication = await remote.PublishAsync(_origin, "main", head, null);
        target.Calls.Clear();
        using var cache = new RemoteMetadataCache(_cache, target.Origin, maxFiles: 5);
        using var pin = await cache.PinRangeAsync("main", publication, 0, 0, expected.Length);
        Assert.Single(target.Calls, p => Path.GetExtension(p.Key) == ".gix");
        Assert.Equal(5, pin.ImmutableDownloads);
        Assert.Equal(0, pin.CacheHits);
        string destination = Path.Combine(_origin, "restored");
        var result = await pin.ToNewFileAsync(0, 0, expected.Length, destination, p => RangeOf(target, p));
        Assert.True(result.Windows > 1);
        Assert.True((await File.ReadAllBytesAsync(destination)).AsSpan().SequenceEqual(expected));
        pin.Dispose();
        cache.Clear();
    }

    [Fact]
    public async Task CancellationWhileAcquiringAnotherSegmentReleasesAllPins()
    {
        await using var target = new CommitOrigin();
        var (publication, payload) = await PublishSplitAsync(target);
        using var cts = new CancellationTokenSource();
        int opened = 0;
        ValueTask<Uri> Allow(string key, string? _, CancellationToken ct)
        {
            if (Path.GetExtension(key) == ".gix" && ++opened == 2) cts.Cancel();
            ct.ThrowIfCancellationRequested();
            return ValueTask.FromResult(new Uri(target.Origin, key));
        }
        using var cache = new RemoteMetadataCache(_cache, target.Origin, grant: Allow);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            cache.PinRangeAsync("main", publication, 0, 0, payload.Length, cts.Token));
        Assert.Equal(2, opened);
        Assert.False(File.Exists(Path.Combine(_cache, "download.tmp")));
        cache.Clear();
        using var pin = await cache.PinRangeAsync("main", publication, 0, 0, payload.Length);
        using var output = new MemoryStream();
        await pin.ToStreamAsync(0, 0, payload.Length, output, p => RangeOf(target, p));
        Assert.True(output.GetBuffer().AsSpan(0, (int)output.Length).SequenceEqual(payload));
    }
}
