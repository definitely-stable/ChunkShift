using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed partial class PublicationTests
{
    private const string Archive = "archive";
    private string[] ManagedJobs => Directory.GetDirectories(_dir, "ingest-*");
    private string[] InstalledPacks => Directory.GetFiles(_dir, "*.pack").Order(StringComparer.Ordinal).ToArray();

    private static Func<PackIngest, CancellationToken, Task> WriteItems(params byte[] values) =>
        async (ingest, token) =>
        {
            foreach (byte value in values)
            {
                byte[] raw = [value];
                await ingest.AppendAsync(raw, Key(raw), token);
            }
        };

    private async Task<RepositoryHead> StartManagedAsync()
    {
        Directory.Delete(_dir);
        PublicationFiles.CreateCollectible(_dir, TimeSpan.FromDays(1), [Main, Archive]);
        var pack = await PackAsync(Sha, [0]);
        await Store().PublishAsync(Archive, null, [pack]);
        return (await Store().PublishAsync(Main, null, [pack])).Head;
    }

    private RepositoryStore StopIngest(string phase) => Store(point =>
    {
        if (point.ToString() == phase) throw new IOException("interrupted");
    });

    private async Task VerifyManagedAsync(params byte[] expected)
    {
        using var view = Store().Open(Main);
        await view.VerifyAsync();
        Assert.Equal(expected.Length, view.Root.Locations);
        foreach (byte value in expected)
            Assert.Equal(new byte[] { value }, await view.ReadAsync(Key([value]), 1));
    }

    [Fact]
    public async Task ManagedIngestRequiresRegisteredLeaseBeforeProductionAndExcludesRecovery()
    {
        bool started = false;
        Task Invalid(PackIngest _, CancellationToken token)
        {
            started = true;
            return Task.CompletedTask;
        }

        await Assert.ThrowsAsync<InvalidOperationException>(() => Store().PublishManagedIngestAsync(Main, null, Invalid));
        var head = await StartManagedAsync();
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            Store().PublishManagedIngestAsync("unknown", head, Invalid));
        Assert.False(started);
        Assert.Empty(ManagedJobs);

        var store = Store();
        var result = await store.PublishManagedIngestAsync(Main, head, async (session, token) =>
        {
            await Assert.ThrowsAnyAsync<IOException>(() => Store().RecoverManagedIngestAsync(token));
            await Assert.ThrowsAnyAsync<IOException>(() => Store().RecoverCollectionsAsync(token));
            await WriteItems(1)(session, token);
        });
        Assert.True(result.Changed);
        Assert.Empty(ManagedJobs);
        using (store.Open(Main))
            await Assert.ThrowsAnyAsync<IOException>(() => Store().RecoverManagedIngestAsync());
        Assert.Equal(default, await Store().RecoverManagedIngestAsync());
        await VerifyManagedAsync(0, 1);
    }

    [Fact]
    public async Task ManagedIngestOnlyReclaimsItsOwnNoOpAndFilteredOriginalWithoutListingLooseData()
    {
        var head = await StartManagedAsync();
        var existing = await PackAsync(Sha, [0]);
        var ordinary = await IngestAsync(Sha, 0, [0]);
        Assert.False((await Store().PublishIngestAsync(Main, head, ordinary)).Changed);
        var duplicate = await Store().PublishManagedIngestAsync(Main, head, WriteItems(0, 0));
        Assert.False(duplicate.Changed);
        var manifest = await ManifestAsync([2], Sha, bidx: false);
        var mixed = await Store().PublishManagedIngestAsync(Main, head, WriteItems(0, 1, 2, 2),
            manifests: [manifest.File]);
        Assert.True(mixed.Changed);
        Assert.Equal(6, InstalledPacks.Length);
        Assert.Equal(3, ManagedJobs.Length);
        Assert.Equal(default, await Store().RecoverCollectionsAsync());
        Assert.Equal(new IngestRecovery(3, 2, 0, 0), await Store().RecoverManagedIngestAsync());
        Assert.Equal(4, InstalledPacks.Length);
        Assert.True(File.Exists(PathOf(existing)));
        Assert.True(File.Exists(Assert.Single(ordinary.Paths)));
        using (var published = Store().Open(Main))
            Assert.Equal(manifest.Info.ManifestId, Assert.Single(published.Root.Manifests).Id);
        Assert.Equal(default, await Store().RecoverManagedIngestAsync());
        await VerifyManagedAsync(0, 1, 2);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public async Task ManagedIngestRecordsEachFilteredBasisEvenAfterConflictOrRebase(int attempts)
    {
        var head = await StartManagedAsync();
        var winner = await PackAsync(Sha, [1]);
        using var gate = new PauseOnce(PublicationPoint.RefStaged);
        var pending = Task.Run(() => Store(gate.Checkpoint).PublishManagedIngestAsync(Main, head,
            WriteItems(0, 1, 2), maxAttempts: attempts));
        try
        {
            await gate.WaitAsync();
            Assert.Equal(2, ManagedJobs.Length);
            await Assert.ThrowsAnyAsync<IOException>(() => Store().RecoverManagedIngestAsync());
            await Store().PublishAsync(Main, head, [winner]);
        }
        finally { gate.Resume(); }
        if (attempts == 1) await Assert.ThrowsAsync<PublicationConflictException>(() => pending);
        else Assert.Equal(1, (await pending).Rebases);
        Assert.Equal(attempts + 1, ManagedJobs.Length);
        Assert.Equal(new IngestRecovery(attempts + 1, 2, 0, 0), await Store().RecoverManagedIngestAsync());
        Assert.True(File.Exists(PathOf(winner)));
        Assert.Equal(attempts + 1, InstalledPacks.Length);
        await VerifyManagedAsync(attempts == 1 ? [0, 1] : [0, 1, 2]);
    }

    [Theory]
    [InlineData("IngestStaged", 0, 0)]
    [InlineData("IngestIntentReady", 0, 1)]
    [InlineData("IngestInstalled", 1, 1)]
    [InlineData("FrameCopied", 1, 1)]
    [InlineData("IndexReady", 2, 2)]
    [InlineData("RefStaged", 2, 2)]
    public async Task ManagedIngestAbortedPublicationReturnsOnlyPositiveInstallations(
        string phase, int packs, int groups)
    {
        var head = await StartManagedAsync();
        string original = Assert.Single(InstalledPacks);
        await Assert.ThrowsAsync<IOException>(() =>
            StopIngest(phase).PublishManagedIngestAsync(Main, head, WriteItems(0, 1, 2)));
        Assert.Equal(head, Store().Head(Main));
        Assert.Equal(groups, ManagedJobs.Length);
        Assert.Equal(new IngestRecovery(groups, packs, 0, 0), await Store().RecoverManagedIngestAsync());
        Assert.Equal(original, Assert.Single(InstalledPacks));
        Assert.Equal(default, await Store().RecoverManagedIngestAsync());
        await VerifyManagedAsync(0);
    }

    [Theory]
    [InlineData("IngestMoved")]
    [InlineData("IngestReturnReady")]
    public async Task ManagedIngestAmbiguousMovesKeepDestinationAndJournal(string phase)
    {
        var head = await StartManagedAsync();
        if (phase == "IngestMoved")
            await Assert.ThrowsAsync<IOException>(() =>
                StopIngest(phase).PublishManagedIngestAsync(Main, head, WriteItems(0)));
        else
        {
            await Store().PublishManagedIngestAsync(Main, head, WriteItems(0));
            await Assert.ThrowsAsync<IOException>(() => StopIngest(phase).RecoverManagedIngestAsync());
        }
        var installed = InstalledPacks;
        Assert.Equal(2, installed.Length);
        for (int i = 0; i < 2; ++i)
            Assert.Equal(new IngestRecovery(0, 0, 1, 0), await Store().RecoverManagedIngestAsync());
        Assert.Single(ManagedJobs);
        Assert.Equal(installed, InstalledPacks);
        await VerifyManagedAsync(0);
    }

    [Theory]
    [InlineData("RefSwapped")]
    [InlineData("RefSynced")]
    public async Task ManagedIngestLostAckAndSubsequentRepackPreserveHistoricalOwners(string phase)
    {
        var head = await StartManagedAsync();
        var manifest = await ManifestAsync([0], Sha);
        var lost = await Assert.ThrowsAsync<PublicationUnknownException>(() =>
            StopIngest(phase).PublishManagedIngestAsync(Main, head, WriteItems(0, 1, 2),
                manifests: [manifest.File]));
        await Store().RepackAsync(lost.Candidate, manifestsOnly: true);
        await VerifyManagedAsync(0);
        Assert.Equal(PublicationStatus.Historical, Store().Reconcile(Main, lost.Candidate));
        Assert.Equal(new IngestRecovery(2, 1, 0, 0), await Store().RecoverManagedIngestAsync());
        using var old = Store().Open(lost.Candidate);
        await old.VerifyAsync();
        Assert.Equal(3, old.Root.Locations);
        Assert.Equal(2, InstalledPacks.Length);
    }

    [Fact]
    public async Task ManagedIngestHonorsHistoricalSiblingAdoptionAndFailsClosedOnMissingLineage()
    {
        var head = await StartManagedAsync();
        string basis = Assert.Single(InstalledPacks);
        var manifest = await ManifestAsync([0], Sha);
        await Assert.ThrowsAsync<IOException>(() =>
            StopIngest("RefStaged").PublishManagedIngestAsync(Main, head, WriteItems(1)));
        string path = Assert.Single(InstalledPacks, p => p != basis);
        PackDescriptor orphan;
        using (var file = PublicationFiles.Read(path))
            orphan = (await PackReader.VerifyAsync(file, new())).Descriptor;
        var adopted = await Store().PublishAsync(Archive, Store().Head(Archive), [orphan], [manifest.File]);
        await Store().RepackAsync(Archive, adopted.Head, manifestsOnly: true);
        using (var current = Store().Open(Archive)) Assert.Null(current.Root.Find(orphan.PackId));
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            Store(limits: Policy with { MaxHistory = 2 }).RecoverManagedIngestAsync());
        var files = new PublicationFiles(_dir, Policy, null);
        string previous = files.GenerationPath(adopted.Head.Id);
        File.Move(previous, previous + ".saved");
        await Assert.ThrowsAsync<FileNotFoundException>(() => Store().RecoverManagedIngestAsync());
        File.Move(previous + ".saved", previous);
        Assert.Single(ManagedJobs);
        Assert.Equal(new IngestRecovery(1, 0, 0, 0), await Store().RecoverManagedIngestAsync());
        Assert.True(File.Exists(path));
        using var old = Store().Open(adopted.Head);
        await old.VerifyAsync();
        Assert.Equal(2, old.Root.Locations);
    }
}
