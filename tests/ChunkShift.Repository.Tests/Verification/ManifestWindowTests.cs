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

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task PrivateRestoreSurvivesRefChangesAndNeverReplacesTheOldDestination(bool indexed)
    {
        byte[] image = new byte[VerifiedPackSession.WindowBytes + 2048];
        image[25] = 100;
        image[^11] = 31;
        var store = new RepositoryStore(_directory);
        var (head, pack) = await PublishAsync(store, image, HashSuiteIds.Sha256V1, indexed);
        using var snapshot = new VerifiedRepositorySnapshot(_directory, "main", new());
        using var view = store.Open("main");
        using var windows = await ManifestWindows.OpenAsync(view, 0);
        await store.RebuildAsync("main", head);
        using var reader = snapshot.LocalRanges();
        string destination = Path.Combine(_directory, "new.bin");
        var observations = new List<RangeResult>();
        var summary = await ManifestRestore.ToNewFileAsync(windows, reader, 5, image.Length - 8, destination,
            observe: observations.Add);
        Assert.True(summary.Windows >= 2);
        Assert.Equal(summary.Windows, observations.Count);
        Assert.Equal(observations[0].FirstVerified, summary.FirstVerified);
        Assert.Equal(observations.Max(r => r.LongestWaitForKey), summary.LongestWaitForKey);
        Assert.All(observations, r => Assert.True(r.LongestWaitForKey >= r.FirstVerified));
        Assert.True(summary.Occurrences > summary.WindowKeys);
        Assert.InRange(summary.MaximumWindowBytes, 1, VerifiedPackSession.WindowBytes);
        Assert.Equal(image.AsSpan(5, image.Length - 8).ToArray(), File.ReadAllBytes(destination));
        await Assert.ThrowsAsync<IOException>(() =>
            ManifestRestore.ToNewFileAsync(windows, reader, 4, 8, destination));
        Assert.Equal(image.AsSpan(5, image.Length - 8).ToArray(), File.ReadAllBytes(destination));
        Assert.Empty(Directory.GetFiles(_directory, "restore-*.tmp"));
        string cancelled = Path.Combine(_directory, "cancelled.bin");
        using var token = new CancellationTokenSource();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => ManifestRestore.ToNewFileAsync(
            windows, reader, 0, image.Length, cancelled, observe: _ => token.Cancel(), ct: token.Token));
        Assert.False(File.Exists(cancelled));
        Assert.Empty(Directory.GetFiles(_directory, "restore-*.tmp"));

        using var advanced = new VerifiedRepositorySnapshot(_directory, "main", new());
        using var wrong = advanced.LocalRanges();
        using var output = new MemoryStream();
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            ManifestRestore.ToStreamAsync(windows, wrong, 0, 0, output));
        Assert.Equal(0, output.Length);

        string path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        await using var server = new RangeLoopback(File.ReadAllBytes(path));
        using var http = new HttpRangeSource(server.Uri, "\"test-v1\"");
        int binds = 0;
        using var remote = snapshot.BindRanges(identity =>
        {
            binds++;
            return new(identity, http.ReadAsync);
        });
        var result = await ManifestRestore.ToStreamAsync(windows, remote, 8, 8192, output);
        Assert.Equal(image.AsSpan(8, 8192).ToArray(), output.ToArray());
        Assert.Equal(1, binds);
        Assert.Equal(result.Ranges, server.Requests);
        Assert.True(result.Fetched > 0);
    }

    [Fact]
    public async Task DynamicEndpointsAreBoundOnlyForMissesAndRevalidatedOnEachRequest()
    {
        byte[] data = [1, 2, 3];
        var store = new RepositoryStore(_directory);
        await PublishAsync(store, data, HashSuiteIds.Sha256V1, true);
        using var snapshot = new VerifiedRepositorySnapshot(_directory, "main", new());
        using var view = store.Open("main");
        using var windows = await ManifestWindows.OpenAsync(view, 0);
        int binds = 0;
        using var reader = snapshot.BindRanges(identity =>
        {
            binds++;
            return new(identity with { Digest = default }, (_, _, _, _) => throw new InvalidOperationException());
        });
        using var output = new MemoryStream();
        var input = new RestoreInput(InputKind.ExistingOutput, (_, _, bytes, _) =>
        {
            data.CopyTo(bytes);
            return ValueTask.FromResult(new InputRead(InputStatus.Supplied, data.Length));
        });
        var local = await ManifestRestore.ToStreamAsync(windows, reader, 1, 2, output, new([input]));
        Assert.Equal(1, local.InputHits);
        Assert.Equal(0, local.Fetched);
        Assert.Equal(0, binds);
        Assert.Equal(data[1..], output.ToArray());
        for (int i = 0; i < 2; i++)
            await Assert.ThrowsAsync<InvalidDataException>(() =>
                ManifestRestore.ToStreamAsync(windows, reader, 1, 2, output));
        Assert.Equal(2, binds);
        Assert.Equal(data[1..], output.ToArray());
    }

    [Fact]
    public async Task PrimaryUsesTheFirstEligibleHitOfEachKeyAcrossLayers()
    {
        var store = new RepositoryStore(_directory);
        var suite = HashSuiteIds.Sha256V1;
        var data = new byte[][] { [0], [1] };
        ChunkObjectKey Key(byte[] bytes) => new(suite, ChunkDigest.Hash(suite, bytes));
        if (ChunkShift.Repository.Indexes.IndexOrder.Compare(Key(data[0]), Key(data[1])) > 0)
            Array.Reverse(data);
        PackDescriptor[] packs = new PackDescriptor[2];
        for (int i = 0; i < 2; ++i)
        {
            using var ingest = new PackIngest(_directory, new());
            if (i == 1) await ingest.AppendAsync(data[0], Key(data[0]));
            await ingest.AppendAsync(data[1], Key(data[1]));
            packs[i] = Assert.Single((await ingest.CompleteAsync()).Packs);
        }
        // The first sorted key occurs only in the full pack. For the other
        // key, exactly one layer order gives the singleton pack priority.
        int split = 0;
        for (int i = 0; i < 2; ++i)
        {
            var name = i == 0 ? "forward" : "reverse";
            var basis = await store.PublishAsync(name, null, [packs[i]]);
            await store.PublishAsync(name, basis.Head, [packs[1 - i]]);
            using var view = store.Open(name);
            var expected = data.Select(bytes => view.Locate(Key(bytes))[0].Pack.PackId).Distinct().Count();
            if (expected == 2) ++split;
            using var snapshot = new VerifiedRepositorySnapshot(_directory, name, new());
            using var reader = snapshot.LocalRanges(new(PrimaryOnly: true));
            using var output = new MemoryStream();
            var slices = data.Select((bytes, offset) => new ChunkSlice(Key(bytes), 1, 0, 1, offset)).ToArray();
            var result = await reader.RestoreAsync(slices, output);
            Assert.Equal(3, result.CandidateLocations);
            Assert.Equal(expected, result.Packs);
            Assert.Equal((byte[])[.. data[0], .. data[1]], output.ToArray());
        }
        Assert.Equal(1, split);
    }

    [Fact]
    public async Task DynamicBindingsCanReadBeyondTheStaticEndpointLimit()
    {
        const int count = FetchPolicy.MaximumSources + 1;
        var store = new RepositoryStore(_directory);
        var suite = HashSuiteIds.Sha256V1;
        var slices = new ChunkSlice[count];
        var packs = new PackDescriptor[count];
        var target = new byte[count];
        for (int i = 0; i < count; i++)
        {
            target[i] = (byte)i;
            using var ingest = new PackIngest(_directory, new());
            var key = new ChunkObjectKey(suite, ChunkDigest.Hash(suite, target.AsSpan(i, 1)));
            await ingest.AppendAsync(target.AsMemory(i, 1), key);
            packs[i] = Assert.Single((await ingest.CompleteAsync()).Packs);
            slices[i] = new(key, 1, 0, 1, i);
        }
        await store.PublishAsync("main", null, packs);
        using var snapshot = new VerifiedRepositorySnapshot(_directory, "main", new());
        using var reader = snapshot.LocalRanges();
        using var output = new MemoryStream();
        var report = await reader.RestoreAsync(slices, output);
        Assert.Equal(target, output.ToArray());
        Assert.Equal(count, report.Packs);
        Assert.Equal(count, report.Ranges);
        Assert.Equal(count, report.CandidateLocations);
        Assert.Equal(count, report.SelectedFrames);
        Assert.Equal(count, report.VerifiedRepositoryBytes);
        Assert.Equal(count, report.ReorderBytes);
        Assert.True(report.SegmentBytesOpened > 0);
        output.SetLength(0);
        var warm = await reader.RestoreAsync(slices, output);
        Assert.Equal(0, warm.SegmentBytesOpened);
        Assert.Equal(target, output.ToArray());
    }

    [Fact]
    public async Task ACorruptLaterWindowDiscardsAllStagedData()
    {
        byte[] image = new byte[VerifiedPackSession.WindowBytes + 1031];
        image[^100] = 91;
        var store = new RepositoryStore(_directory);
        var (_, pack) = await PublishAsync(store, image, HashSuiteIds.Sha256V1, true);
        using var snapshot = new VerifiedRepositorySnapshot(_directory, "main", new());
        using var view = store.Open("main");
        using var windows = await ManifestWindows.OpenAsync(view, 0);
        string path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        byte[] physical = File.ReadAllBytes(path);
        string destination = Path.Combine(_directory, "absent.bin");
        int completed = 0;
        using var reader = snapshot.BindRanges(identity => new(identity, (offset, _, bytes, _) =>
        {
            physical.AsMemory(checked((int)offset), bytes.Length).CopyTo(bytes);
            if (completed != 0) bytes.Span[0] ^= 1;
            return ValueTask.CompletedTask;
        }));
        await Assert.ThrowsAsync<InvalidDataException>(() => ManifestRestore.ToNewFileAsync(
            windows, reader, 0, image.Length, destination, observe: _ => completed++));
        Assert.Equal(1, completed);
        Assert.False(File.Exists(destination));
        Assert.Empty(Directory.GetFiles(_directory, "restore-*.tmp"));
    }

    internal static async Task<RepositoryStore> ImpossibleBoundaryAsync(string directory)
    {
        // Independent Python CSP fixture generator, SHA-256, default
        // FastCDC profile, two 100-byte chunks. A nonfinal cut at 100
        // violates the minimum even though CSM and ChunkIds are valid.
        string csm = Path.Combine(directory, "impossible.csm");
        File.WriteAllBytes(csm, Convert.FromBase64String(
            "Q1NNMQEAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABDT1JFAQAAAGoAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVObO1WFVgU" +
            "f5w13GbGQUL9RWLSETLw3FHgBUTAQgCgFAAeAAAAAABjaHVua3NoaWZ0LnNoYTI1Ni52MWZhc3RjZGMuZ2Vhci5jaHVua3No" +
            "aWZ0LnYxLjY0a0NCTEsBAAAAZAAAAAAAAAACAAAAAAAAAAAAAAAAAAAAAAAAAAAAAADYLGqhM6D8JbCH9GrX7SowQncuYS4B" +
            "VXHmF1P/VbptqM++fS2y89zex8J5nwt8YR5b38FFp2OVFujsHlGmXHCsZAAAAGQAAABJ75UHQ0VORAEAAAAwAAAAAAAAAAIA" +
            "AAAAAAAAyAAAAAAAAADmOTCtC+Z/zYP13z2EWJkW8LzJTVsF89p7gNGXUhIcHkZPT1QBAAAAMAAAAAAAAAAgAAAAAAAAAA4B" +
            "AAAAAAAAAAAAAAAAAACaAAAAAAAAAAEAAAAAAAAAAAAAAAAAAABDU01UAQBAAE4BAAAAAAAAzgEAAAAAAABadyp00wRg0e1b" +
            "uNhcTRYYr+2PCS/XZgTLHiSbqbBGsAAAAAAAAAAA"));
        using var ingest = new PackIngest(directory, new());
        foreach (byte value in "AB"u8.ToArray())
        {
            var bytes = Enumerable.Repeat(value, 100).ToArray();
            var suite = HashSuiteIds.Sha256V1;
            await ingest.AppendAsync(bytes, new(suite, ChunkDigest.Hash(suite, bytes)));
        }
        var store = new RepositoryStore(directory);
        await store.PublishAsync("main", null, (await ingest.CompleteAsync()).Packs, [csm]);
        return store;
    }

    [Fact]
    public async Task MatchingFrameDigestsCannotAuthorizeAnImpossibleBoundary()
    {
        var store = await ImpossibleBoundaryAsync(_directory);
        using var view = store.Open("main");
        using var windows = await ManifestWindows.OpenAsync(view, 0);
        using var snapshot = new VerifiedRepositorySnapshot(_directory, "main", new());
        using var reader = snapshot.LocalRanges();
        string destination = Path.Combine(_directory, "unpublished.bin");
        int completed = 0;
        await Assert.ThrowsAsync<InvalidDataException>(() => ManifestRestore.ToNewFileAsync(
            windows, reader, 0, 200, destination, observe: _ => completed++));
        Assert.Equal(1, completed);
        Assert.False(File.Exists(destination));
        Assert.Empty(Directory.GetFiles(_directory, "restore-*.tmp"));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task WholeFileStagingAlsoPassesStrictProfileVerification(bool bidx)
    {
        byte[] image = new byte[32107];
        image[654] = 23;
        var store = new RepositoryStore(_directory);
        await PublishAsync(store, image, HashSuiteIds.Blake3256V1, bidx);
        using var snapshot = new VerifiedRepositorySnapshot(_directory, "main", new());
        using var reader = snapshot.LocalRanges();
        using var view = store.Open("main");
        using var windows = await ManifestWindows.OpenAsync(view, 0);
        string destination = Path.Combine(_directory, "complete.bin");
        var result = await ManifestRestore.ToNewFileAsync(windows, reader, 0, image.Length, destination,
            observe: row => Assert.Equal(0, row.ReorderBytes));
        Assert.Equal(image.Length, result.OutputBytes);
        Assert.Equal(image, File.ReadAllBytes(destination));
    }
}
