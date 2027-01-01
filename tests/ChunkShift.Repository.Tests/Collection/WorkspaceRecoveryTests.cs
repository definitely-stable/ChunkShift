using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Collection;

public sealed class WorkspaceRecoveryTests : IDisposable
{
    private readonly string _parent = Directory.CreateTempSubdirectory("gc-work-").FullName;
    private string Root => Path.Combine(_parent, "store");
    private const string Main = "main";
    public void Dispose() => Directory.Delete(_parent, true);

    private async Task<RepositoryHead> Seed(bool backup = false)
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.FromDays(1), backup ? ["backup", Main] : [Main]);
        List<PackDescriptor> packs = [];
        for (byte i = 1; i <= 3; i++)
        {
            using var pack = new PackIngest(Root, new());
            foreach (byte value in new byte[] { 0, i })
                await pack.AppendAsync(new byte[] { value }, Key([value]));
            packs.Add(Assert.Single((await pack.CompleteAsync()).Packs));
        }
        var store = new RepositoryStore(Root);
        if (backup) await store.PublishAsync("backup", null, [packs[0]]);
        return (await store.PublishAsync(Main, null, packs)).Head;
    }

    private string[] Inventory() => Directory.EnumerateFileSystemEntries(Root, "*", SearchOption.AllDirectories)
        .Order(StringComparer.Ordinal).ToArray();

    private RepositoryStore Stop(string phase) => new(Root, checkpoint: point =>
    {
        if (point.ToString() == phase) throw new IOException("interrupted");
    });

    private async Task VerifyKeys(RepositoryHead head, int locations)
    {
        using var view = new RepositoryStore(Root).Open(head);
        Assert.Equal(locations, view.Root.Locations);
        await view.VerifyAsync();
        for (byte i = 0; i <= 3; ++i)
            Assert.Equal(new byte[] { i }, await view.ReadAsync(Key([i]), 1));
    }

    [Theory]
    [InlineData("IntentReady", 0)]
    [InlineData("ReplacementInstalled", 1)]
    [InlineData("PacksReady", 2)]
    [InlineData("IndexReady", 2)]
    [InlineData("RootInstalled", 2)]
    [InlineData("GenerationInstalled", 2)]
    [InlineData("RefStaged", 2)]
    [InlineData("RefReady", 2)]
    public async Task UnpublishedInstallPrefixesReturnOnlyOwnedFiles(string phase, int replacements)
    {
        var head = await Seed();
        string unknown = Path.Combine(Root, "gc-work-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(unknown);
        File.WriteAllText(Path.Combine(unknown, "owner"), "unrelated");
        File.WriteAllText(Path.Combine(Root, "unrelated.tmp"), "not this operation");
        var before = Inventory();
        await Assert.ThrowsAsync<IOException>(() => Stop(phase).RepackAsync(head, collapseAlternates: true));
        var store = new RepositoryStore(Root);
        Assert.Equal(head, store.Head(Main));
        using (store.BeginWriter())
            await Assert.ThrowsAnyAsync<IOException>(() => store.RecoverCollectionsAsync());
        using (store.Open(Main))
            await Assert.ThrowsAnyAsync<IOException>(() => store.RecoverCollectionsAsync());
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => store.RecoverCollectionsAsync(new(true)));
        Assert.Equal(new CollectionRecovery(1, replacements, 1), await store.RecoverCollectionsAsync());
        Assert.Equal(before, Inventory());
        Assert.Equal(new CollectionRecovery(0, 0, 1), await store.RecoverCollectionsAsync());
        await VerifyKeys(head, 6);
    }

    [Fact]
    public async Task RecoveryCanItselfBeInterruptedAfterEveryObject()
    {
        var basis = await Seed();
        var before = Inventory();
        await Assert.ThrowsAsync<IOException>(() => Stop("RefStaged").RepackAsync(basis, collapseAlternates: true));
        // Two packs, a fresh index namespace, the root and generation.
        for (int i = 0; i < 5; i++)
        {
            var failure = await Assert.ThrowsAsync<IOException>(() => Stop("OrphanReturned").RecoverCollectionsAsync());
            Assert.Equal("interrupted", failure.Message);
            await VerifyKeys(basis, 6);
        }
        var store = new RepositoryStore(Root);
        Assert.Equal(new CollectionRecovery(1, 0, 0), await store.RecoverCollectionsAsync());
        Assert.Equal(before, Inventory());
    }

    [Theory]
    [InlineData("RefSwapped")]
    [InlineData("RefSynced")]
    public async Task PublishedReceiptsSurviveLostAcknowledgementAndSubsequentPublication(string cut)
    {
        var basis = await Seed();
        var lost = await Assert.ThrowsAsync<PublicationUnknownException>(() =>
            Stop(cut).RepackAsync(basis, collapseAlternates: true));
        var store = new RepositoryStore(Root);
        Assert.Equal(lost.Candidate, store.Head(Main));
        var next = await store.RebuildAsync(Main, lost.Candidate);
        Assert.Equal(new CollectionRecovery(1, 0, 0), await store.RecoverCollectionsAsync());
        Assert.Equal(default, await store.RecoverCollectionsAsync());
        await VerifyKeys(basis, 6);
        await VerifyKeys(lost.Candidate, 4);
        await VerifyKeys(next.Head, 4);
    }

    [Fact]
    public async Task AdoptionOnAnotherRefPreservesEvenHistoricalReplacements()
    {
        var basis = await Seed(backup: true);
        var store = new RepositoryStore(Root);
        await Assert.ThrowsAsync<IOException>(() => Stop("GenerationInstalled").RepackAsync(basis, collapseAlternates: true));
        var files = new PublicationFiles(Root, new(), null);
        PackDescriptor added;
        using (var original = store.Open(basis))
        {
            string path = Directory.EnumerateFiles(Root, "*.pack")
                .First(p => original.Root.Packs.All(x => files.PackPath(x.PackId) != p));
            using var input = PublicationFiles.Read(path);
            var verified = await PackReader.VerifyAsync(input, new());
            added = verified.Descriptor;
        }
        var adopted = await store.PublishAsync("backup", store.Head("backup"), [added]);
        await store.RebuildAsync("backup", adopted.Head);
        Assert.Equal(new CollectionRecovery(1, 1, 0), await store.RecoverCollectionsAsync());
        Assert.True(File.Exists(files.PackPath(added.PackId)));
        using var protectedView = store.Open(adopted.Head);
        await protectedView.VerifyAsync();
        await VerifyKeys(basis, 6);
    }

    [Fact]
    public async Task CorruptPrivateIntentCannotAuthorizeCleanup()
    {
        var basis = await Seed();
        await Assert.ThrowsAsync<IOException>(() => Stop("RefStaged").RepackAsync(basis, collapseAlternates: true));
        var path = Assert.Single(Directory.EnumerateFiles(Root, "intent", SearchOption.AllDirectories));
        var bytes = File.ReadAllBytes(path);
        bytes[0] ^= 0x40;
        File.WriteAllBytes(path, bytes);
        var before = Inventory();
        await Assert.ThrowsAsync<InvalidDataException>(() => new RepositoryStore(Root).RecoverCollectionsAsync());
        Assert.Equal(before, Inventory());
        await VerifyKeys(basis, 6);
    }

    [Fact]
    public async Task ForeignWinnersAreNeverRemovedAfterACreateCollision()
    {
        var head = await Seed();
        string[] winners = [];
        var store = new RepositoryStore(Root, checkpoint: point =>
        {
            if (point != PublicationPoint.IntentReady) return;
            var stage = Assert.Single(Directory.EnumerateDirectories(Root, "gc-work-*"));
            winners = Directory.EnumerateFiles(stage, "*.pack").Select(source =>
            {
                string winner = Path.Combine(Root, Path.GetFileName(source));
                File.Copy(source, winner);
                return winner;
            }).ToArray();
        });
        await Assert.ThrowsAsync<PackCollisionException>(() => store.RepackAsync(head, collapseAlternates: true));
        Assert.Equal(2, winners.Length);
        Assert.Equal(new CollectionRecovery(1, 0, 0), await store.RecoverCollectionsAsync());
        foreach (var path in winners) Assert.True(File.Exists(path));
        await VerifyKeys(head, 6);
    }

    [Fact]
    public async Task IntentCannotBeTransplantedBetweenInterruptedJobs()
    {
        var head = await Seed();
        for (int i = 0; i < 2; i++)
            await Assert.ThrowsAsync<IOException>(() => Stop("RefStaged").RepackAsync(head, collapseAlternates: true));
        string[] paths = Directory.GetFiles(Root, "intent", SearchOption.AllDirectories);
        Assert.Equal(2, paths.Length);
        var left = File.ReadAllBytes(paths[0]);
        var right = File.ReadAllBytes(paths[1]);
        File.WriteAllBytes(paths[0], right);
        File.WriteAllBytes(paths[1], left);
        var before = Inventory();
        var store = new RepositoryStore(Root);
        await Assert.ThrowsAsync<InvalidDataException>(() => store.RecoverCollectionsAsync());
        Assert.Equal(before, Inventory());
        File.WriteAllBytes(paths[0], left);
        File.WriteAllBytes(paths[1], right);
        Assert.Equal(new CollectionRecovery(2, 4, 0), await store.RecoverCollectionsAsync());
        await VerifyKeys(head, 6);
    }

    [Fact]
    public async Task InsufficientHistoryBudgetAbortsBeforeFirstRemoval()
    {
        var head = await Seed();
        var store = new RepositoryStore(Root);
        await Assert.ThrowsAsync<IOException>(() => Stop("RefStaged").RepackAsync(head, collapseAlternates: true));
        var next = await store.RebuildAsync(Main, head);
        var before = Inventory();
        var limited = new RepositoryStore(Root, new() { MaxHistory = 1 });
        await Assert.ThrowsAsync<InvalidDataException>(() => limited.RecoverCollectionsAsync());
        Assert.Equal(before, Inventory());
        Assert.Equal(new CollectionRecovery(1, 2, 0), await store.RecoverCollectionsAsync());
        await VerifyKeys(next.Head, 6);
    }

    [Fact]
    public async Task CancellationAfterPublicInstallLeavesARecoverableReceipt()
    {
        var head = await Seed();
        using var cancel = new CancellationTokenSource();
        var store = new RepositoryStore(Root, checkpoint: point =>
        {
            if (point == PublicationPoint.IndexReady) cancel.Cancel();
        });
        var before = Inventory();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            store.RepackAsync(head, collapseAlternates: true, ct: cancel.Token));
        Assert.Equal(head, store.Head(Main));
        Assert.Equal(new CollectionRecovery(1, 2, 0), await store.RecoverCollectionsAsync());
        Assert.Equal(before, Inventory());
        await VerifyKeys(head, 6);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task PrivateScratchIsClosedBeforePublicationOutcome(bool loseAck)
    {
        var head = await Seed();
        bool observed = false;
        var store = new RepositoryStore(Root, checkpoint: point =>
        {
            if (point != PublicationPoint.RefSwapped) return;
            var stage = Assert.Single(Directory.EnumerateDirectories(Root, "gc-work-*"));
            Assert.Empty(Directory.EnumerateDirectories(stage, "mark-*"));
            Assert.Empty(Directory.EnumerateFiles(stage, "*.tmp"));
            observed = true;
            if (loseAck) throw new IOException("lost acknowledgement");
        });
        if (loseAck)
        {
            var failure = await Assert.ThrowsAsync<PublicationUnknownException>(() =>
                store.RepackAsync(head, collapseAlternates: true));
            Assert.Equal(failure.Candidate, store.Head(Main));
            Assert.Equal(new CollectionRecovery(1, 0, 0), await store.RecoverCollectionsAsync());
        }
        else
        {
            var result = await store.RepackAsync(head, collapseAlternates: true);
            Assert.Equal(result.Head, store.Head(Main));
            Assert.Equal(default, await store.RecoverCollectionsAsync());
        }
        Assert.True(observed);
        await VerifyKeys(store.Head(Main)!.Value, 4);
    }
}
