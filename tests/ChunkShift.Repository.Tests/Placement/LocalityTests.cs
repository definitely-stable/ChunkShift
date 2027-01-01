using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Placement;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Placement;

public sealed class LocalityTests : IDisposable
{
    private readonly string _directory = Directory.CreateTempSubdirectory("repository-locality-").FullName;

    public void Dispose() => Directory.Delete(_directory, recursive: true);

    private string PathOf(PackDescriptor pack) =>
        Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");

    private async Task<PackDescriptor> WriteAsync(int compression, params byte[][] items)
    {
        using var session = new PackIngest(_directory, new() { CompressionLevel = compression });
        foreach (var item in items) await session.AppendAsync(item, Key(item));
        return Assert.Single((await session.CompleteAsync()).Packs);
    }

    private async Task<PackVerification> VerifyAsync(PackDescriptor pack)
    {
        using var source = File.OpenRead(PathOf(pack));
        return await PackVerification.VerifyAsync(source, Limits, pack, false, default);
    }

    private static RestoreRequest[] Live(params byte[][] data) =>
        data.Select(x => new RestoreRequest(Key(x), x.Length))
            .OrderBy(x => x.Key, Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();

    [Theory]
    [InlineData(0)]
    [InlineData(3)]
    public async Task BudgetedDryRunMatchesGreedyRestoreAcrossGenerations(int compression)
    {
        var store = new RepositoryStore(_directory);
        byte[] a = new byte[4096], b = [4, 5, 6, 7, 8], c = [6], gap = [0, 1, 2];
        var first = await WriteAsync(0, a, gap, c);
        var second = await WriteAsync(0, b);
        var initial = await store.PublishAsync("main", null, [first, second]);
        var old = store.Open(initial.Head);
        var proposed = await WriteAsync(compression, c, b, a);
        var staged = await VerifyAsync(proposed);
        byte[][] data = [a, b, c, b];
        byte[] expected = data.SelectMany(x => x).ToArray();
        var run = data.Select(x => new RestoreRequest(Key(x), x.Length)).ToArray();
        var slices = ChunkSlice.FromRun(run, 0, expected.Length);
        Assert.False(Locality.Compare(old, slices, staged).Recommend);
        var budget = new LocalityBudget(proposed.PhysicalBytes + 1, 1, 1, 8192);
        Assert.False(Locality.Compare(old, slices, staged, budget with { ExtraBytesInUse = 2 }).Recommend);
        // Even with free requests, this compressed copy pays for itself in transferred bytes.
        Assert.Equal(compression != 0, Locality.Compare(old, slices, staged, budget with { RequestCostBytes = 0 }).Recommend);
        var trial = Locality.Compare(old, slices, staged, budget, gap.Length);
        Assert.True(trial.Recommend);
        RepositoryReadView Restricted(IndexLimits limits) =>
            new RepositoryStore(_directory, new() { Index = limits }).Open(initial.Head);
        foreach (var ceiling in new IndexLimits[]
        {
            new() { MaxPacks = 2 }, new() { MaxCopiesPerKey = 1 }, new() { MaxLocations = 4 }
        })
        {
            var restricted = Restricted(ceiling);
            Assert.Throws<IndexLimitException>(() => Locality.Compare(restricted, slices, staged, budget));
        }
        // The active data selected from the first pack totals 4,097 bytes.
        // The proposed pack would supply 4,102, even though b occurs twice.
        var bounded = Restricted(new() { Pack = new() { MaxDecodedBytes = 4101 } });
        Assert.Throws<PackLimitException>(() => Locality.Compare(bounded, slices, staged, budget));
        Assert.Equal(initial.Head, trial.Basis);
        Assert.Equal(3, trial.Before.UniqueChunks);
        Assert.Equal(3, trial.Before.PhysicalCopies);
        Assert.Equal(3, trial.Before.PhysicalRanges);
        Assert.Equal(2, trial.Before.CoalescedRanges);
        Assert.Equal(gap.Length, trial.Before.GapBytes);
        Assert.Equal(expected.Length, trial.After.LogicalBytes);
        Assert.Equal(6, trial.After.PhysicalCopies);
        Assert.Equal(1, trial.After.Packs);
        Assert.Equal(1, trial.After.Requests);
        Assert.Equal(initial.Head, store.Head("main"));

        using var left = File.OpenRead(PathOf(first));
        using var right = File.OpenRead(PathOf(second));
        using var extra = File.OpenRead(PathOf(proposed));

        async Task CheckRestoreAsync(RepositoryHead head, LocalityScore score, bool includeCopy)
        {
            RangeEndpoint Source(PackDescriptor pack, FileStream file) => RangeEndpoint.FromFile(
                new(head.Id.Value, pack.PackId.Value, pack.PackDigest.Value, pack.HashSuite,
                    pack.PhysicalBytes, pack.FrameCount), file.SafeFileHandle);

            List<RangeEndpoint> sources = [Source(first, left), Source(second, right)];
            if (includeCopy) sources.Add(Source(proposed, extra));
            var reader = VerifiedRangeReader.FromCatalog(_directory, head, new(), sources.ToArray(),
                new(GapBytes: gap.Length));
            using var output = new MemoryStream();
            var actual = await reader.RestoreAsync(slices, output);
            Assert.Equal(expected, output.ToArray());
            Assert.Equal(score.FetchedBytes, actual.TransferBytes);
            Assert.Equal(score.Packs, actual.Packs);
            Assert.Equal(score.CoalescedRanges, actual.Ranges);
        }

        await CheckRestoreAsync(initial.Head, trial.Before, false);
        var next = await store.PublishAsync("main", trial.Basis, [proposed]);
        var compact = await store.CompactAsync("main", next.Head);
        var rebuilt = await store.RebuildAsync("main", compact.Head);
        var third = await VerifyAsync(await WriteAsync(0, b, c, a));
        foreach (var head in new[] { next.Head, compact.Head, rebuilt.Head })
        {
            var active = store.Open(head);
            Assert.Equal(2, active.Locate(Key(a)).Length);
            Assert.Throws<InvalidDataException>(() => Locality.Compare(active, slices, staged, budget));
            Assert.False(Locality.Compare(active, slices, third,
                budget with { MaxExtraPhysicalBytes = long.MaxValue }).WithinBudget);
            var live = Live(a, b, c);
            var retiring = new HashSet<PackId> { first.PackId, second.PackId };
            await Locality.VerifySurvivorsAsync(active, live, retiring);
            await Assert.ThrowsAsync<InvalidDataException>(() =>
                Locality.VerifySurvivorsAsync(active, Live(a, b, c, gap), retiring));
            await CheckRestoreAsync(head, trial.After, true);
        }
        Assert.Single(old.Locate(Key(a)));
    }

    [Fact]
    public async Task ProposalsCannotHideUnchargedFramesOrUseIncompleteBasis()
    {
        var store = new RepositoryStore(_directory);
        byte[] a = [1], b = [2];
        var pack = await WriteAsync(0, a);
        var head = await store.PublishAsync("main", null, [pack]);
        var view = store.Open(head.Head);
        var proposal = await VerifyAsync(await WriteAsync(0, a, b));
        ChunkSlice[] ab = [new(Key(a), 1, 0, 1, 0), new(Key(b), 1, 0, 1, 1)];
        Assert.Throws<KeyNotFoundException>(() => Locality.Compare(view, ab, proposal));
        Assert.Throws<InvalidDataException>(() => Locality.Compare(view, ab.AsSpan(0, 1), proposal));
        Assert.Throws<ArgumentOutOfRangeException>(() => Locality.Compare(view, ab, proposal, new(1, -1, 1, 1)));
        Assert.Throws<OperationCanceledException>(() => Locality.Compare(view, ab, proposal, ct: new(true)));
    }

    [Fact]
    public async Task SurvivorCheckSpansWindowsAndRequiresVerifiedLogicalBytes()
    {
        var store = new RepositoryStore(_directory);
        var data = Enumerable.Range(0, 257).Select(BitConverter.GetBytes).ToArray();
        var pack = await WriteAsync(0, data);
        var root = await store.PublishAsync("main", null, [pack]);
        var view = store.Open(root.Head);
        var live = Live(data);
        var none = new HashSet<PackId>();
        await Locality.VerifySurvivorsAsync(view, live, none);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            Locality.VerifySurvivorsAsync(view, live.Take(256).Append(live[255]), none));
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            Locality.VerifySurvivorsAsync(view, [live[^1] with { RawLength = 1 }], none));
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            Locality.VerifySurvivorsAsync(view, [new(new(Blake, live[0].Key.ChunkId), 4)], none));
        await Assert.ThrowsAsync<OperationCanceledException>(() =>
            Locality.VerifySurvivorsAsync(view, live, none, new(true)));
        var bytes = await File.ReadAllBytesAsync(PathOf(pack));
        bytes[PackLayout.HeaderBytes] ^= 1;
        await File.WriteAllBytesAsync(PathOf(pack), bytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => Locality.VerifySurvivorsAsync(view, live, none));
    }
}
