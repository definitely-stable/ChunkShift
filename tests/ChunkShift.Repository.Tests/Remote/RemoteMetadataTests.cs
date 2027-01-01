using System.Collections.Concurrent;
using System.Globalization;
using System.Net.Sockets;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.Tests.Remote;

public sealed partial class RemoteMetadataTests : IDisposable
{
    private const string Tag = "\"v1\"";
    private readonly string _origin = Directory.CreateTempSubdirectory("metadata-origin-").FullName;
    private readonly string _cache = Directory.CreateTempSubdirectory("metadata-cache-").FullName;
    private readonly ConcurrentQueue<RangeLoopback.Request> _requests = new();

    public void Dispose()
    {
        Directory.Delete(_cache, recursive: true);
        Directory.Delete(_origin, recursive: true);
    }

    private delegate Task<bool> Intercept(string key, byte[] body, NetworkStream stream, CancellationToken ct);

    private RangeLoopback Serve(Intercept? intercept = null) =>
        new(async (request, stream, ct) =>
        {
            _requests.Enqueue(request);
            string key = Key(request);
            if (key.Contains("..", StringComparison.Ordinal) || key.Contains('\\') || Path.IsPathRooted(key))
                throw new InvalidOperationException("Unexpected test origin path.");
            byte[] data = File.ReadAllBytes(Path.Combine(_origin, key));
            if (key.EndsWith(".pack", StringComparison.Ordinal))
            {
                await RangeLoopback.RespondAsync(request, stream, data, Tag, null, ct);
                return;
            }
            if (intercept != null && await intercept(key, data, stream, ct)) return;
            await SendAsync(stream, data, ct);
        });

    private static Uri Origin(RangeLoopback server) => new(server.Uri, "/objects/");
    private static string Key(RangeLoopback.Request request)
    {
        Assert.StartsWith("GET /objects/", request.Line, StringComparison.Ordinal);
        return request.Line.Split(' ')[1]["/objects/".Length..];
    }

    private static async Task SendAsync(NetworkStream stream, byte[] data, CancellationToken ct,
        string status = "200 OK", string extra = "", long? length = null, string? tag = Tag)
    {
        string validator = tag == null ? "" : $"ETag: {tag}\r\n";
        string header = string.Create(CultureInfo.InvariantCulture,
            $"HTTP/1.1 {status}\r\nContent-Length: {length ?? data.Length}\r\n{validator}{extra}\r\n");
        await stream.WriteAsync(Encoding.ASCII.GetBytes(header), ct);
        await stream.WriteAsync(data, ct);
    }

    private async Task<(RepositoryHead Head, PackDescriptor Pack)> PublishAsync(byte[] data,
        bool indexed = true, string name = "main")
    {
        var (batch, manifest) = await StageAsync(_origin, name, data, indexed);
        var pack = Assert.Single(batch.Packs);
        var published = await new RepositoryStore(_origin).PublishAsync(name, null, [pack], [manifest]);
        return (published.Head, pack);
    }

    private static async Task<(PackIngestResult Batch, string Manifest)> StageAsync(
        string root, string inputName, byte[] data, bool indexed)
    {
        var suite = indexed ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        string manifest = Path.Combine(root, inputName + ".input");
        using var source = new MemoryStream(data);
        using (var output = File.Create(manifest))
            await ChunkManifest.CreateAsync(source, output, new() { HashSuite = suite, IncludeBlockIndex = indexed });
        source.Position = 0;
        using var ingest = new PackIngest(root, new());
        var seen = new HashSet<ChunkObjectKey>();
        await ChunkScanner.ScanAsync(source, (chunk, bytes, ct) =>
        {
            var key = new ChunkObjectKey(suite, chunk.Id);
            return seen.Add(key) ? ingest.AppendAsync(bytes, key, ct) : ValueTask.CompletedTask;
        }, new ChunkScanOptions { HashSuite = suite });
        return (await ingest.CompleteAsync(), manifest);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task WholeClosureFeedsVerifiedHttpRangesAndReopensWithoutImmutableRequests(bool indexed)
    {
        byte[] image = new byte[(1 << 20) + 77];
        image[^11] = 4;
        var (head, pack) = await PublishAsync(image, indexed);
        using (var view = new RepositoryStore(_origin).Open(head))
        using (var windows = await ManifestWindows.OpenAsync(view, 0))
            Assert.True(windows.Manifest.ChunkCount > view.Root.Locations);
        await using var server = Serve();
        var origin = Origin(server);
        using var http = new HttpRangeSource(new Uri(origin, pack.PackId.Value.ToHexLower() + ".pack"), Tag);
        int binds = 0;
        RangeEndpoint Bind(RangePack descriptor)
        {
            ++binds;
            Assert.Equal(head.Id.Value, descriptor.Generation);
            Assert.Equal(pack.PackId.Value, descriptor.Id);
            Assert.Equal(pack.PackDigest.Value, descriptor.Digest);
            return new(descriptor, http.ReadAsync);
        }

        long initial;
        using (var cache = new RemoteMetadataCache(_cache, origin))
        using (var pin = await cache.PinAsync("main", head, Tag))
        {
            Assert.Equal(head, pin.Head);
            Assert.Single(pin.Manifests);
            Assert.Equal(0, pin.CacheHits);
            Assert.Equal(5, pin.ImmutableDownloads);
            initial = pin.MetadataBytesDownloaded;
            Assert.Equal(7, server.Requests);
            Assert.Equal(initial, _requests.Sum(request => new FileInfo(Path.Combine(_origin, Key(request))).Length));
            Assert.All(_requests, request =>
            {
                Assert.Equal("identity", request.Headers["Accept-Encoding"]);
                Assert.False(request.Headers.ContainsKey("Range"));
                if (Key(request) != "ref-main.head") return;
                Assert.Equal(Tag, request.Headers["If-Match"]);
                Assert.Contains("no-cache", request.Headers["Cache-Control"], StringComparison.Ordinal);
            });

            using var output = new MemoryStream();
            var restored = await pin.ToStreamAsync(0, 7, image.Length - 10, output, Bind);
            Assert.Equal(image.AsSpan(7, image.Length - 10).ToArray(), output.ToArray());
            Assert.True(restored.Occurrences > restored.WindowKeys);
            Assert.Equal(1, binds);
            Assert.Equal(restored.Ranges + 7, server.Requests);
            Assert.All(_requests.Skip(7), request => Assert.Contains("Range", request.Headers.Keys));

            string target = Path.Combine(_origin, "verified.bin");
            await pin.ToNewFileAsync(0, 0, image.Length, target, Bind);
            Assert.Equal(image, File.ReadAllBytes(target));
            Assert.Equal(2, binds);
        }

        int requests = server.Requests;
        using var reopened = new RemoteMetadataCache(_cache, origin);
        using var warm = await reopened.PinAsync("main", head, Tag);
        Assert.Equal(5, warm.CacheHits);
        Assert.Equal(0, warm.ImmutableDownloads);
        Assert.Equal(2L * MetadataHttpSource.RefBytes, warm.MetadataBytesDownloaded);
        Assert.True(warm.MetadataBytesDownloaded < initial);
        Assert.Equal(requests + 2, server.Requests);
        Assert.All(_requests.Skip(requests), request => Assert.Equal("ref-main.head", Key(request)));
        AssertNoStaging();
    }

    private void AssertNoStaging()
    {
        Assert.False(File.Exists(Path.Combine(_cache, "download.tmp")));
        Assert.False(File.Exists(Path.Combine(_cache, "ref-pinned.head")));
    }

    [Fact]
    public async Task EqualLocationCountsCannotSubstituteUnrelatedPacksOrManifests()
    {
        var (head, _) = await PublishAsync([1, 2, 3]);
        var (other, _) = await PublishAsync([3, 2, 1], name: "other");
        var files = new PublicationFiles(_origin, new(), null);
        var left = files.Generation(head);
        var right = files.Generation(other);
        var original = files.Root(left.Root, default);
        var unrelated = files.Root(right.Root, default);
        Assert.Equal(original.Locations, unrelated.Locations);
        var mixed = RepositoryRoot.Create(original.Packs, unrelated.Manifests, files.Limits, default);
        using (var stream = PublicationFiles.Create(files.RootPath(mixed.Id))) mixed.WriteTo(stream);

        await using var server = Serve();
        using var cache = new RemoteMetadataCache(_cache, Origin(server));
        foreach (var (root, index) in new[] { (left.Root, right), (mixed.Id, left) })
        {
            byte[] bytes = CatalogGeneration.Encode(null, root, index.IndexSpace, index.Catalog);
            var expected = new RepositoryHead(new(Hash256.FromBytes(bytes.AsSpan(^32))), 1);
            File.WriteAllBytes(files.GenerationPath(expected.Id), bytes);
            File.WriteAllBytes(Path.Combine(_origin, "ref-main.head"), CatalogGeneration.EncodeRef("main", expected));
            await Assert.ThrowsAsync<InvalidDataException>(() => cache.PinAsync("main", expected));
            AssertNoStaging();
        }
    }
}
