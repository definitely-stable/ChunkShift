using System.Net;
using System.Net.Sockets;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.Tests.Remote;

public sealed partial class RemoteMetadataTests
{
    [Theory]
    [InlineData(".gen")]
    [InlineData(".root")]
    [InlineData(".gic")]
    [InlineData(".gix")]
    [InlineData(".csm")]
    public async Task CorruptDownloadsAreNeverInstalledAndCorruptHitsAreNotMisses(string suffix)
    {
        var (head, _) = await PublishAsync([1, 2, 3]);
        int changes = 0;
        await using var server = Serve((name, data, _, _) =>
        {
            if (name.EndsWith(suffix, StringComparison.Ordinal) && Interlocked.Increment(ref changes) == 1)
                data[^1] ^= 1;
            return Task.FromResult(false);
        });
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinAsync("main", head));
        AssertNoStaging();
        Assert.Empty(Directory.GetFiles(_cache, "*" + suffix, SearchOption.AllDirectories));

        using (var pin = await cache.PinAsync("main", head)) Assert.Equal(head, pin.Head);
        string cached = Assert.Single(Directory.GetFiles(_cache, "*" + suffix, SearchOption.AllDirectories));
        byte[] bytes = File.ReadAllBytes(cached);
        bytes[^1] ^= 1;
        File.WriteAllBytes(cached, bytes);
        int before = server.Requests;
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinAsync("main", head));
        Assert.Equal(before + 1, server.Requests);
        Assert.True(File.Exists(cached));
        cache.Clear();
        using var repaired = await cache.PinAsync("main", head);
        Assert.Equal(5, repaired.ImmutableDownloads);
        AssertNoStaging();
    }

    [Theory]
    [InlineData("changed-id")]
    [InlineData("changed-sequence")]
    [InlineData("changed-version")]
    [InlineData("wrong-ref")]
    [InlineData("missing-tag")]
    [InlineData("duplicate-tag")]
    [InlineData("weak-tag")]
    [InlineData("precondition")]
    public async Task ChangedSelectorCannotEscapeTheFinalFence(string fault)
    {
        var (head, _) = await PublishAsync([4, 5]);
        int refs = 0;
        await using var server = Serve(async (key, body, stream, ct) =>
        {
            if (key != "ref-main.head" || Interlocked.Increment(ref refs) != 4) return false;
            byte[] data = fault switch
            {
                "changed-id" => CatalogGeneration.EncodeRef("main", head with { Id = default }),
                "changed-sequence" => CatalogGeneration.EncodeRef("main", head with { Sequence = 2 }),
                "wrong-ref" => CatalogGeneration.EncodeRef("other", head),
                _ => body
            };
            string? version = fault switch
            {
                "changed-version" => "\"v2\"",
                "missing-tag" => null,
                "weak-tag" => "W/" + Tag,
                _ => Tag
            };
            await SendAsync(stream, data, ct,
                status: fault == "precondition" ? "412 Precondition Failed" : "200 OK",
                extra: fault == "duplicate-tag" ? "ETag: \"v1\"\r\n" : "", tag: version);
            return true;
        });
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        using (var pin = await cache.PinAsync("main", head, Tag)) Assert.Equal(head, pin.Head);
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinAsync("main", head, Tag));
        Assert.Equal(9, server.Requests);
        AssertNoStaging();
        cache.Clear();
    }

    [Theory]
    [InlineData("partial")]
    [InlineData("encoding")]
    [InlineData("content-range")]
    [InlineData("length")]
    [InlineData("redirect")]
    [InlineData("forbidden")]
    [InlineData("truncated")]
    public async Task RequiresOneCompleteBoundedResponse(string fault)
    {
        var (head, _) = await PublishAsync([1, 2, 3]);
        await using var server = Serve(async (key, data, stream, ct) =>
        {
            if (!key.EndsWith(".gen", StringComparison.Ordinal)) return false;
            string status = fault switch
            {
                "partial" => "206 Partial Content",
                "redirect" => "302 Found",
                "forbidden" => "403 Forbidden",
                _ => "200 OK"
            };
            string extra = fault switch
            {
                "content-range" => "Content-Range: bytes 0-191/192\r\n",
                "encoding" => "Content-Encoding: gzip\r\n",
                "redirect" => "Location: /objects/ref-main.head\r\n",
                _ => ""
            };
            await SendAsync(stream, fault == "truncated" ? data[..10] : data, ct, status, extra,
                fault == "length" ? data.Length + 1 : data.Length);
            if (fault == "truncated") stream.Socket.Shutdown(SocketShutdown.Send);
            return true;
        });
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        Task Open() => cache.PinAsync("main", head);
        if (fault is "redirect" or "forbidden")
        {
            var error = await Assert.ThrowsAsync<HttpRequestException>(Open);
            Assert.Equal(fault == "redirect" ? HttpStatusCode.Found : HttpStatusCode.Forbidden, error.StatusCode);
        }
        else if (fault == "truncated") await Assert.ThrowsAnyAsync<IOException>(Open);
        else await Assert.ThrowsAsync<InvalidDataException>(Open);
        Assert.Equal(2, server.Requests);
        Assert.Empty(Directory.GetFiles(_cache, "*.gen"));
        AssertNoStaging();
    }

    [Fact]
    public async Task OversizedRootAndUntrustedSequenceAreRejectedBeforeMoreDownloads()
    {
        var (head, _) = await PublishAsync([4, 5]);
        await using var server = Serve();
        using var cache = new RemoteMetadataCache(_cache, Origin(server),
            limits: new() { MaxRootBytes = IndexWire.Header + IndexWire.Footer });
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            cache.PinAsync("main", head with { Sequence = head.Sequence + 1 }));
        Assert.Equal(1, server.Requests);
        await Assert.ThrowsAsync<IndexLimitException>(() => cache.PinAsync("main", head));
        Assert.Equal(4, server.Requests);
        Assert.Empty(Directory.GetFiles(_cache, "*.root"));
        AssertNoStaging();
    }

    [Fact]
    public async Task UnsafeOriginsSelectorsAndValidatorsNeverReachTheNetwork()
    {
        var expected = new RepositoryHead(default, 1);
        await using var server = Serve();
        foreach (var value in new[] { "http://example.test/", "http://localhost/", "https://a:b@example.test/",
                     "https://example.test/?x=1", "https://example.test/#item", "https://example.test/path", "relative" })
        {
            var uri = new Uri(value, UriKind.RelativeOrAbsolute);
            Assert.Throws<ArgumentException>(() => new RemoteMetadataCache(_cache, uri));
        }
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        foreach (string value in new[] { "", "../ref", "/absolute", "Main", "main?x", "main\n" })
            await Assert.ThrowsAsync<ArgumentException>(() => cache.PinAsync(value, expected));
        foreach (string tag in new[] { "", "*", "v1", "W/\"v1\"", "\"a\",\"b\"", "\"v1\"\r\n" })
            await Assert.ThrowsAsync<ArgumentException>(() => cache.PinAsync("main", expected, tag));
        using var source = new MetadataHttpSource(Origin(server), TimeSpan.FromSeconds(5));
        foreach (string escape in new[] { "../elsewhere", "/elsewhere", "http://example.test/x", "key?query", "key#part" })
            await Assert.ThrowsAsync<ArgumentException>(() => source.GetAsync(escape, 128, null, null, false,
                _ => throw new InvalidOperationException("No body expected."), default));
        Assert.Equal(0, server.Requests);
    }

    [Theory]
    [InlineData(".gix")]
    [InlineData(".csm")]
    public async Task CorruptionAfterAdmissionCannotReachTheDestination(string extension)
    {
        var (head, _) = await PublishAsync([2, 4, 6]);
        await using var server = Serve();
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        using var pin = await cache.PinAsync("main", head);
        string cached = Assert.Single(Directory.GetFiles(_cache, "*" + extension, SearchOption.AllDirectories));
        byte[] bytes = File.ReadAllBytes(cached);
        bytes[^1] ^= 1;
        File.WriteAllBytes(cached, bytes);
        string destination = Path.Combine(_origin, "absent.bin");
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            pin.ToNewFileAsync(0, 0, 3, destination, _ => throw new InvalidOperationException("No binding expected.")));
        Assert.False(File.Exists(destination));
        Assert.Empty(Directory.GetFiles(_origin, "restore-*.tmp"));
        Assert.Equal(7, server.Requests);
        File.Delete(cached);
        await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinAsync("main", head));
        Assert.Equal(8, server.Requests);
    }
}
