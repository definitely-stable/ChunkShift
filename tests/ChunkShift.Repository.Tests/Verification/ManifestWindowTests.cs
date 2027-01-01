using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Tests;

public sealed class ManifestWindowTests : IDisposable
{
    private readonly string _directory = Directory.CreateTempSubdirectory("logical-windows-").FullName;

    public void Dispose() => Directory.Delete(_directory, recursive: true);

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RepeatedChunksRestoreThroughBatchLocateOnTheOriginalGeneration(bool bidx)
    {
        HashSuiteId suite = bidx ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        byte[] image = new byte[VerifiedPackSession.WindowBytes + 1031];
        image[42] = 9;
        image[^33] = 77;
        var store = new RepositoryStore(_directory);
        (var head, var pack) = await PublishAsync(store, image, suite, bidx);
        using var view = store.Open("main");
        using var windows = await ManifestWindows.OpenAsync(view, 0);
        Assert.Equal(bidx, windows.Manifest.HasBlockIndex);
        Assert.True(windows.Manifest.ChunkCount > view.Root.Locations);
        var latest = await store.RebuildAsync("main", head);
        Assert.NotEqual(head, latest.Head);

        string path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        using var file = File.OpenRead(path);
        var endpoint = RangeEndpoint.FromFile(new(head.Id.Value, pack.PackId.Value,
            pack.PackDigest.Value, suite, pack.PhysicalBytes, pack.FrameCount), file.SafeFileHandle);
        using var reader = VerifiedRangeReader.FromCatalog(_directory, head, new(), [endpoint]);
        int count = 0;
        long ordinal = 0;
        using var output = new MemoryStream();
        await windows.ReadAsync(7, image.Length - 11, async (window, ct) =>
        {
            Assert.Equal(head, window.Head);
            Assert.Equal(ordinal, window.FirstChunkIndex);
            Assert.Equal(output.Length, window.OutputOffset);
            Assert.InRange(window.Slices.Length, 1, VerifiedPackSession.WindowRequests);
            var result = await reader.RestoreAsync(window.Slices, output, ct);
            Assert.InRange(result.OutputBytes, 1, VerifiedPackSession.WindowBytes);
            ordinal += window.Slices.Length;
            count++;
        });
        Assert.True(count >= 2);
        Assert.Equal(windows.Manifest.ChunkCount, ordinal);
        Assert.Equal(image.AsSpan(7, image.Length - 11).ToArray(), output.ToArray());

        output.SetLength(0);
        await windows.ReadAsync(image.Length - 37, 31, async (window, ct) =>
        {
            Assert.Equal(head, window.Head);
            Assert.Equal(0, window.OutputOffset);
            await reader.RestoreAsync(window.Slices, output, ct);
        });
        Assert.Equal(image.AsSpan(image.Length - 37, 31).ToArray(), output.ToArray());
        await windows.ReadAsync(image.Length, 0, Unexpected);
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() =>
            windows.ReadAsync(1, image.Length, Unexpected));
    }

    [Fact]
    public async Task CallbackFailureAndCancellationPreserveOwnership()
    {
        var store = new RepositoryStore(_directory);
        await PublishAsync(store, [1, 2, 3], HashSuiteIds.Sha256V1, true);
        using var view = store.Open("main");
        using var windows = await ManifestWindows.OpenAsync(view, 0);
        await Assert.ThrowsAsync<IOException>(() => windows.ReadAsync(0, 1, static (_, _) =>
            throw new IOException("staging")));
        using var cancellation = new CancellationTokenSource();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => windows.ReadAsync(0, 2, async (_, _) =>
        {
            await Assert.ThrowsAsync<InvalidOperationException>(() => windows.ReadAsync(0, 1, Unexpected));
            cancellation.Cancel();
        }, cancellation.Token));
        await windows.ReadAsync(0, 0, Unexpected);
        windows.Dispose();
        await Assert.ThrowsAsync<ObjectDisposedException>(() => windows.ReadAsync(0, 0, Unexpected));
        using var owned = await view.OpenManifestAsync(0);
        Assert.True(owned.CanRead);
    }

    private static ValueTask Unexpected(ManifestWindow window, CancellationToken ct) =>
        throw new InvalidOperationException("No windows expected.");

    private async Task<(RepositoryHead Head, PackDescriptor Pack)> PublishAsync(
        RepositoryStore store, byte[] image, HashSuiteId suite, bool bidx)
    {
        using var source = new MemoryStream(image);
        string csm = Path.Combine(_directory, "source.csm");
        using (var output = File.Create(csm))
            await ChunkManifest.CreateAsync(source, output, new() { HashSuite = suite, IncludeBlockIndex = bidx });

        source.Position = 0;
        using var ingest = new PackIngest(_directory, new());
        var seen = new HashSet<ChunkObjectKey>();
        await ChunkScanner.ScanAsync(source, (chunk, bytes, ct) =>
        {
            var key = new ChunkObjectKey(suite, chunk.Id);
            return seen.Add(key) ? ingest.AppendAsync(bytes, key, ct) : ValueTask.CompletedTask;
        }, new ChunkScanOptions { HashSuite = suite });

        var pack = Assert.Single((await ingest.CompleteAsync()).Packs);
        var published = await store.PublishAsync("main", null, [pack], [csm]);
        return (published.Head, pack);
    }
}
