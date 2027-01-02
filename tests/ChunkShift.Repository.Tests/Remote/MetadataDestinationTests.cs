using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.Tests.Remote;

public sealed partial class RemoteMetadataTests
{
    [Theory]
    [InlineData("direct")]
    [InlineData("sibling-link")]
    [InlineData("linked-ancestor")]
    public async Task RestoreDestinationMustStayOutsideTheMetadataCache(string kind)
    {
        byte[] image = [7, 8, 9];
        var (head, pack) = await PublishAsync(image);
        await using var server = Serve();
        var origin = Origin(server);
        string? link = null;
        try
        {
            using (var cache = new RemoteMetadataCache(_cache, origin, maxFiles: 5))
            using (var pin = await cache.PinAsync("main", head))
            using (var http = new HttpRangeSource(new Uri(origin, pack.PackId.Value.ToHexLower() + ".pack"), Tag))
            {
                string parent = _cache;
                if (kind != "direct")
                {
                    string alias = Path.Combine(_origin, "cache-alias");
                    // Local symlink creation is required on the qualification hosts,
                    // just as for the existing CLI alias fixtures.
                    Directory.CreateSymbolicLink(alias, _cache);
                    link = alias;
                    parent = link;
                    if (kind == "linked-ancestor")
                    {
                        string index = Assert.Single(Directory.GetDirectories(_cache, "idx-*"));
                        parent = Path.Combine(link, Path.GetFileName(index));
                    }
                }
                string destination = Path.Combine(parent, "unexpected.bin");
                string[] before = Inventory();
                int binds = 0;
                int requests = server.Requests;
                await Assert.ThrowsAsync<ArgumentException>(() =>
                    pin.ToNewFileAsync(0, 0, image.Length, destination, location =>
                    {
                        ++binds;
                        return new(location, http.ReadAsync);
                    }));
                Assert.Equal(0, binds);
                Assert.Equal(requests, server.Requests);
                Assert.False(File.Exists(destination));
                Assert.Equal(before, Inventory());
                AssertNoStaging();
            }
            using var reopened = new RemoteMetadataCache(_cache, origin, maxFiles: 5);
            using var warm = await reopened.PinAsync("main", head);
            Assert.Equal(5, warm.CacheHits);
            Assert.Equal(0, warm.ImmutableDownloads);
        }
        finally
        {
            // Remove the link itself, never traverse its cache target.
            if (link != null) Directory.Delete(link);
        }
    }

    [Fact]
    public async Task CacheRootCannotHaveALinkedAncestor()
    {
        var (head, _) = await PublishAsync([7, 8, 9]);
        await using var server = Serve();
        var origin = Origin(server);
        string alias = Path.Combine(_origin, "cache-parent-alias");
        Directory.CreateSymbolicLink(alias, Path.GetDirectoryName(_cache)!);
        try
        {
            Assert.Throws<InvalidDataException>(() =>
            {
                using var cache = new RemoteMetadataCache(Path.Combine(alias, Path.GetFileName(_cache)), origin);
            });
            Assert.Empty(Directory.GetFileSystemEntries(_cache));
            using var normal = new RemoteMetadataCache(_cache, origin);
            using var pin = await normal.PinAsync("main", head);
            Assert.Equal(5, pin.ImmutableDownloads);
        }
        finally
        {
            Directory.Delete(alias);
        }
    }

    [Fact]
    public async Task PreCanceledFileRestoreDoesNotInspectTheDestinationParent()
    {
        var (head, _) = await PublishAsync([7, 8, 9]);
        await using var server = Serve();
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        using var pin = await cache.PinAsync("main", head);
        string parent = Path.Combine(_origin, "absent");
        var token = new CancellationToken(canceled: true);
        int requests = server.Requests;

        Task<RestoreSummary> restore = pin.ToNewFileAsync(0, 0, 3,
            Path.Combine(parent, "restored.bin"), _ => throw new InvalidOperationException("Unexpected bind."),
            ct: token);
        var error = await Assert.ThrowsAnyAsync<OperationCanceledException>(() => restore);
        Assert.Equal(token, error.CancellationToken);
        Assert.Equal(requests, server.Requests);
        Assert.False(Directory.Exists(parent));
        AssertNoStaging();
    }

    [Fact]
    public async Task RestoreMayWriteToAnOrdinaryDirectoryWithASimilarPrefix()
    {
        byte[] image = [7, 8, 9];
        var (head, pack) = await PublishAsync(image);
        await using var server = Serve();
        var origin = Origin(server);
        string outside = _cache + "-outside";
        Directory.CreateDirectory(outside);
        try
        {
            using (var cache = new RemoteMetadataCache(_cache, origin, maxFiles: 5))
            using (var pin = await cache.PinAsync("main", head))
            using (var http = new HttpRangeSource(new Uri(origin, pack.PackId.Value.ToHexLower() + ".pack"), Tag))
            {
                string[] before = Inventory();
                foreach (string directory in new[] { _origin, outside })
                {
                    string destination = Path.Combine(directory, "restored.bin");
                    var result = await pin.ToNewFileAsync(0, 0, image.Length, destination,
                        location => new(location, http.ReadAsync));
                    Assert.Equal(image.Length, result.OutputBytes);
                    Assert.Equal(image, File.ReadAllBytes(destination));
                    Assert.Equal(before, Inventory());
                    Assert.Single(Directory.EnumerateFiles(directory, "restored.bin"));
                    Assert.Empty(Directory.EnumerateFiles(directory, "restore-*.tmp"));
                }
                AssertNoStaging();
            }
            using var reopened = new RemoteMetadataCache(_cache, origin, maxFiles: 5);
            using var warm = await reopened.PinAsync("main", head);
            Assert.Equal(5, warm.CacheHits);
            Assert.Equal(0, warm.ImmutableDownloads);
        }
        finally
        {
            Directory.Delete(outside, recursive: true);
        }
    }

    private string[] Inventory() => Directory.GetFileSystemEntries(_cache, "*", SearchOption.AllDirectories)
        .Order(StringComparer.Ordinal).ToArray();
}
