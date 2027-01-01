using System.Security.Cryptography;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Collection;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Collection;

public sealed class CollectionPlanTests : IDisposable
{
    private readonly string _parent = Directory.CreateTempSubdirectory("gc-plan-").FullName;
    private string Root => Path.Combine(_parent, "store");
    public void Dispose() => Directory.Delete(_parent, true);

    private async Task<PackDescriptor> Pack(params byte[] chunks)
    {
        using var pack = new PackIngest(Root, new());
        foreach (byte value in chunks) await pack.AppendAsync(new byte[] { value }, Key([value]));
        return Assert.Single((await pack.CompleteAsync()).Packs);
    }

    private async Task<string> Manifest(byte value)
    {
        var path = Path.Combine(_parent, $"{value}.csm");
        using var source = new MemoryStream([value]);
        using var output = File.Create(path);
        await ChunkManifest.CreateAsync(source, output, new() { HashSuite = Sha });
        return path;
    }

    private string[] Contents() => Directory.EnumerateFileSystemEntries(Root, "*", SearchOption.AllDirectories)
        .Order(StringComparer.Ordinal).Select(p => Directory.Exists(p) ? p :
            p + ":" + Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(p)))).ToArray();

    [Theory]
    [InlineData(1, false)]
    [InlineData(1, true)]
    [InlineData(2, false)]
    public async Task SamePhysicalDecisionForPreviewApplyAndRetirement(int keep, bool otherRef)
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, otherRef ? ["main", "backup"] : ["main"], keep);
        var store = new RepositoryStore(Root, new() { Index = new() { SortRows = 1 } });
        var partial = await Pack(1, 2, 3);
        var whole = await Pack(4);
        var dead = await Pack(5);
        var basis = (await store.PublishAsync("main", null, [partial, whole, dead],
            [await Manifest(3), await Manifest(4), await Manifest(1)])).Head;
        if (otherRef) await store.PublishAsync("backup", null, [dead]);
        var before = Contents();
        var preview = await store.PlanRepackAsync("main", basis, manifestsOnly: true, runKeys: 1);
        var replay = await store.PlanRepackAsync("main", basis, manifestsOnly: true, runKeys: 1);
        Assert.True(preview.SameDecision(replay));
        Assert.Equal(before, Contents());
        Assert.Equal(basis, store.Head("main"));
        Assert.Equal(3, preview.LiveKeys);
        Assert.Equal(2, preview.CopiedFrames);
        Assert.Equal(2, preview.CopyReadBytes);
        Assert.Equal(partial.PhysicalBytes, preview.VerifySourceBytes);
        Assert.Equal(partial.PhysicalBytes - 1 - PackLayout.IndexStride, preview.ReplacementBytes);
        Assert.Equal(1 + PackLayout.IndexStride + dead.PhysicalBytes, preview.ReclaimableBytes);
        Assert.Equal(partial.PhysicalBytes + dead.PhysicalBytes, preview.RetiringBytes);
        Assert.Equal(keep > 1 ? preview.RetiringBytes : otherRef ? dead.PhysicalBytes : 0, preview.HeldBytes);
        Assert.InRange(preview.ReclaimPerIoByte, 0.0001, 1);
        // The initial scrub spills all five physical rows. The later
        // sort only holds three selected rows plus marks and ordinals.
        Assert.Equal(5L * LocationSort.Stride, preview.PeakPlanningBytes);
        Assert.Equal(PackAction.Keep, preview.Packs.Single(p => p.Pack == whole).Action);
        Assert.Equal(PackAction.Replace, preview.Packs.Single(p => p.Pack == partial).Action);
        Assert.Equal(PackAction.Retire, preview.Packs.Single(p => p.Pack == dead).Action);

        var result = await store.RepackAsync(preview);
        Assert.True(preview.SameDecision(result.Plan));
        var ticket = store.Retire(basis);
        var after = Contents();
        var proposed = await store.PlanSweepAsync(ticket);
        Assert.Equal(preview.EligibleAfterGraceBytes, proposed.EligibleBytes);
        Assert.Equal(after, Contents());
        Assert.Equal(proposed.Victims.Count, await store.SweepAsync(ticket));
        Assert.Empty((await store.PlanSweepAsync(ticket)).Victims);
        Assert.Equal(0, await store.SweepAsync(ticket));
        using var active = store.Open("main");
        await active.VerifyAsync();
        foreach (byte key in new byte[] { 1, 3, 4 })
            Assert.Equal(new byte[] { key }, await active.ReadAsync(Key([key]), 1));
        foreach (byte key in new byte[] { 2, 5 }) Assert.Empty(active.Locate(Key([key])));
    }

    [Fact]
    public async Task PreviewCannotSpendAStaleSecondaryObservationOrModifiedSelection()
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["other", "main"]);
        var store = new RepositoryStore(Root);
        var head = (await store.PublishAsync("main", null, [await Pack(1), await Pack(1)])).Head;
        var pending = await store.PlanRepackAsync("main", head, collapseAlternates: true);
        Assert.Equal(0, pending.EligibleAfterGraceBytes);
        var other = (await store.PublishAsync("other", null, [await Pack(2)])).Head;
        await Assert.ThrowsAsync<PublicationConflictException>(() => store.RepackAsync(pending));

        var plan = await store.PlanRepackAsync("main", head, collapseAlternates: true);
        Assert.Equal(1, plan.Packs.Sum(p => p.LiveFrames - p.SelectedFrames));
        var before = Contents();
        await Assert.ThrowsAsync<PublicationConflictException>(() => store.RepackAsync(plan with { OrdinalDigest = default }));
        Assert.Equal(before, Contents());
        var competing = new RepositoryStore(Root, checkpoint: point =>
        {
            if (point == PublicationPoint.RefStaged)
                store.RebuildAsync("other", other).GetAwaiter().GetResult();
        });
        await Assert.ThrowsAsync<PublicationConflictException>(() => competing.RepackAsync(plan));
        Assert.Equal(head, store.Head("main"));
        Assert.NotEqual(other, store.Head("other"));
        using var intact = store.Open(head);
        Assert.Equal(2, intact.Locate(Key([1])).Length);
        await intact.VerifyAsync();
    }

    [Fact]
    public async Task NoOpCancellationAndBudgetFailureDoNotChangeRepository()
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero);
        var store = new RepositoryStore(Root);
        var head = (await store.PublishAsync("main", null, [await Pack(1, 2)])).Head;
        var before = Contents();
        var preview = await store.PlanRepackAsync("main", head);
        Assert.Equal(0, preview.ReclaimableBytes);
        Assert.Equal(0, preview.ReclaimPerIoByte);
        Assert.Equal(head, (await store.RepackAsync(preview)).Head);
        using var stop = new CancellationTokenSource();
        var interrupted = new RepositoryStore(Root, checkpoint: p =>
        {
            if (p == PublicationPoint.PlanReady) stop.Cancel();
        });
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            interrupted.PlanRepackAsync("main", head, ct: stop.Token));
        var small = new RepositoryStore(Root, new() { Index = new() { MaxTemporaryBytes = 67 } });
        await Assert.ThrowsAsync<IndexLimitException>(() => small.PlanRepackAsync("main", head));
        Assert.Equal(before, Contents());
    }

    [Fact]
    public async Task AnonymousGraceDefersReclaimUntilTheIndependentSweep()
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.FromDays(1));
        var store = new RepositoryStore(Root);
        var head = (await store.PublishAsync("main", null, [await Pack(7), await Pack(7)])).Head;
        var result = await store.RepackAsync(head, collapseAlternates: true);
        var ticket = store.Retire(head);
        var preview = await store.PlanSweepAsync(ticket);
        Assert.False(preview.GraceElapsed);
        Assert.Equal(result.Plan.RetiringBytes, preview.PendingBytes);
        Assert.Equal(0, preview.EligibleBytes);
        await Assert.ThrowsAsync<InvalidOperationException>(() => store.SweepAsync(ticket));
        using var retained = store.Open(head);
        await retained.VerifyAsync();
    }

    [Theory]
    [InlineData(300)]
    [InlineData(360)]
    public async Task ReadableButUnwritablePartialPacksAreRejectedByTheCommonPlanner(int budget)
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero);
        var basis = (await new RepositoryStore(Root).PublishAsync("main", null,
            [await Pack(1, 2)], [await Manifest(2)])).Head;
        var store = new RepositoryStore(Root, new() { Index = new() { Pack = new() { MaxMetadataBytes = budget } } });
        var before = Contents();
        var unmodified = await store.PlanRepackAsync("main", basis);
        Assert.Equal(PackAction.Keep, Assert.Single(unmodified.Packs).Action);
        await Assert.ThrowsAsync<PackLimitException>(() => store.PlanRepackAsync("main", basis, manifestsOnly: true));
        await Assert.ThrowsAsync<PackLimitException>(() => store.RepackAsync(basis, manifestsOnly: true));
        Assert.Equal(before, Contents());
    }
}
