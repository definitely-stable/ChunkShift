using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Placement;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Placement;

public sealed class MultiversionRestoreTests : IDisposable
{
    private readonly string _directory = Directory.CreateTempSubdirectory("repository-versions-").FullName;

    public void Dispose() => Directory.Delete(_directory, recursive: true);

    private string PathOf(PackDescriptor pack) =>
        Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");

    // Model two non-overlapping page updates to the same image. Each generation
    // publishes a real CSM and only the chunks absent from earlier generations.
    private async Task<(ManifestId Id, PackDescriptor Delta, RepositoryReadView View)> PublishAsync(
        RepositoryStore store, HashSuiteId suite, byte[] image, HashSet<ChunkObjectKey> seen)
    {
        string path = Path.Combine(_directory, "input.csm");
        using var source = new MemoryStream(image);
        ManifestInfo info;
        using (var output = File.Create(path))
            info = await ChunkManifest.CreateAsync(source, output, new() { HashSuite = suite });

        using var ingest = new PackIngest(_directory, new());
        source.Position = 0;
        await ChunkScanner.ScanAsync(source, (chunk, bytes, ct) =>
        {
            var key = new ChunkObjectKey(suite, chunk.Id);
            return seen.Add(key) ? ingest.AppendAsync(bytes, key, ct) : ValueTask.CompletedTask;
        }, new ChunkScanOptions { HashSuite = suite });
        var delta = Assert.Single((await ingest.CompleteAsync()).Packs);
        var publication = await store.PublishAsync("main", store.Head("main"), [delta], [path]);
        var view = store.Open(publication.Head);
        Assert.Equal(seen.Count, view.Root.Locations);
        return (info.ManifestId, delta, view);
    }

    private static async Task<RestoreRequest[]> RunAsync(RepositoryReadView view, ManifestId id)
    {
        int ordinal = Enumerable.Range(0, view.Root.Manifests.Count)
            .Single(i => view.Root.Manifests[i].Id == id);
        using var stream = await view.OpenManifestAsync(ordinal);
        using var reader = await ManifestReader.OpenAsync(stream);
        var chunks = new ChunkInfo[4];
        var run = new List<RestoreRequest>();
        int count;
        while ((count = await reader.ReadAsync(chunks)) != 0)
            for (int i = 0; i < count; ++i)
                run.Add(new(new(view.Root.Manifests[ordinal].Suite, chunks[i].Id), chunks[i].Length));
        Assert.True(reader.VerificationResult!.IsValid);
        Assert.Equal(id, reader.VerificationResult.Manifest.ManifestId);
        return run.ToArray();
    }

    private async Task<RangeResult> RestoreAsync(RepositoryReadView view, ManifestId id,
        byte[] image, int retries = 0, PackId? exclude = null)
    {
        var head = view.Generation.Head;
        var slices = ChunkSlice.FromRun(await RunAsync(view, id), 0, image.Length);
        var files = new List<FileStream>();
        try
        {
            var endpoints = new List<RangeEndpoint>();
            foreach (var pack in view.Root.Packs)
            {
                if (pack.PackId == exclude) continue;
                var file = File.OpenRead(PathOf(pack));
                files.Add(file);
                endpoints.Add(RangeEndpoint.FromFile(new(head.Id.Value, pack.PackId.Value,
                    pack.PackDigest.Value, pack.HashSuite, pack.PhysicalBytes, pack.FrameCount),
                    file.SafeFileHandle));
            }
            var reader = VerifiedRangeReader.FromCatalog(_directory, head, new(), endpoints.ToArray(),
                new(Alternates: retries));
            using var output = new MemoryStream();
            var result = await reader.RestoreAsync(slices, output);
            Assert.Equal(image, output.ToArray());
            return result;
        }
        finally
        {
            foreach (var file in files) file.Dispose();
        }
    }

    private static RestoreRequest[] Live(IEnumerable<RestoreRequest> requests) =>
        requests.Distinct().OrderBy(x => x.Key, Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RepackOfLatestVersionPreservesHistoricalRestoresAndCannotRetireHistoricalData(bool blake)
    {
        var suite = blake ? Blake : Sha;
        var store = new RepositoryStore(_directory);
        var seen = new HashSet<ChunkObjectKey>();
        var random = new Random(146);
        byte[] first = new byte[768 << 10];
        random.NextBytes(first.AsSpan(128 << 10));
        byte[] second = (byte[])first.Clone();
        random.NextBytes(second.AsSpan(256 << 10, 4096));
        byte[] latest = (byte[])second.Clone();
        random.NextBytes(latest.AsSpan(640 << 10, 4096));

        var v1 = await PublishAsync(store, suite, first, seen);
        var v2 = await PublishAsync(store, suite, second, seen);
        var v3 = await PublishAsync(store, suite, latest, seen);
        var run = await RunAsync(v3.View, v3.Id);
        var slices = ChunkSlice.FromRun(run, 0, latest.Length);
        var strict = await RestoreAsync(v3.View, v3.Id, latest);
        Assert.Equal(3, strict.Packs);

        using var ingest = new PackIngest(_directory, new() { CompressionLevel = 3 });
        using var source = new MemoryStream(latest);
        await ingest.ScanAsync(source, suite);
        var alternate = Assert.Single((await ingest.CompleteAsync()).Packs);
        PackVerification candidate;
        using (var pack = File.OpenRead(PathOf(alternate)))
            candidate = await PackVerification.VerifyAsync(pack, Limits, alternate, false, default);
        var budget = new LocalityBudget(alternate.PhysicalBytes, 0, 1, latest.Length);
        Assert.False(Locality.Compare(v3.View, slices, candidate, budget with { ExtraBytesInUse = 1 }).WithinBudget);
        var trial = Locality.Compare(v3.View, slices, candidate, budget);
        Assert.True(trial.Recommend);
        Assert.Equal(strict.Ranges, trial.Before.CoalescedRanges);
        Assert.Equal(strict.TransferBytes, trial.Before.FetchedBytes);
        Assert.Equal(1, trial.After.Packs);
        Assert.Equal(1, trial.After.CoalescedRanges);
        Assert.True(trial.After.FetchedBytes < strict.TransferBytes);

        var added = await store.PublishAsync("main", trial.Basis, [alternate]);
        var compacted = await store.CompactAsync("main", added.Head);
        var rebuilt = await store.RebuildAsync("main", compacted.Head);
        foreach (var head in new[] { added.Head, compacted.Head, rebuilt.Head })
        {
            var view = store.Open(head);
            Assert.Equal(3, view.Root.Manifests.Count);
            await RestoreAsync(view, v1.Id, first);
            await RestoreAsync(view, v2.Id, second);
            var result = await RestoreAsync(view, v3.Id, latest);
            Assert.Equal(trial.After.Packs, result.Packs);
            Assert.Equal(trial.After.CoalescedRanges, result.Ranges);
            Assert.Equal(trial.After.FetchedBytes, result.TransferBytes);
            Assert.Empty(result.RejectedPacks);
        }

        // Old snapshots still use the original sources, even for the latest image.
        Assert.Equal(1, (await RestoreAsync(v1.View, v1.Id, first)).Packs);
        Assert.Equal(2, (await RestoreAsync(v2.View, v2.Id, second)).Packs);
        Assert.Equal(3, (await RestoreAsync(v3.View, v3.Id, latest)).Packs);
        var current = store.Open(rebuilt.Head);
        var originals = new HashSet<PackId> { v1.Delta.PackId, v2.Delta.PackId, v3.Delta.PackId };
        var retained = Live((await RunAsync(current, v1.Id)).Concat(await RunAsync(current, v2.Id)).Concat(run));
        Assert.Equal(seen.Count, retained.Length);
        await Locality.VerifySurvivorsAsync(current, Live(run), originals);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            Locality.VerifySurvivorsAsync(current, retained, originals));

        // A missing endpoint is ineligible. A selected corrupt one fails closed
        // unless the caller explicitly permits a fresh plan from other packs.
        Assert.Equal(3, (await RestoreAsync(current, v3.Id, latest, exclude: alternate.PackId)).Packs);
        var bytes = await File.ReadAllBytesAsync(PathOf(alternate));
        bytes[PackLayout.HeaderBytes] ^= 1;
        await File.WriteAllBytesAsync(PathOf(alternate), bytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => RestoreAsync(current, v3.Id, latest));
        var recovered = await RestoreAsync(current, v3.Id, latest, retries: 1);
        Assert.Equal(alternate.PackId.Value, Assert.Single(recovered.RejectedPacks));
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            Locality.VerifySurvivorsAsync(current, Live(run), originals));
        await Locality.VerifySurvivorsAsync(current, retained, new HashSet<PackId> { alternate.PackId });
    }
}
