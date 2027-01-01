using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed partial class PublicationTests
{
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ManagedIngestCollisionDoesNotClaimIdenticalWinnerEvenAfterStageLoss(bool loseStage)
    {
        var head = await StartManagedAsync();
        string source = "", winner = "";
        var store = Store(point =>
        {
            if (point != PublicationPoint.IngestIntentReady) return;
            source = Assert.Single(Directory.GetFiles(Assert.Single(ManagedJobs), "*.pack", SearchOption.AllDirectories));
            winner = Path.Combine(_dir, Path.GetFileName(source));
            File.Copy(source, winner);
        });
        await Assert.ThrowsAsync<PackCollisionException>(() => store.PublishManagedIngestAsync(Main, head, WriteItems(0)));
        if (loseStage) File.Delete(source);
        var result = await Store().RecoverManagedIngestAsync();
        Assert.Equal(loseStage ? new IngestRecovery(0, 0, 1, 0) : new IngestRecovery(1, 0, 0, 0), result);
        Assert.True(File.Exists(winner));
        await VerifyManagedAsync(0);
    }

    [Theory]
    [InlineData("intent")]
    [InlineData("members")]
    [InlineData("*.ack")]
    [InlineData("ingest.domain")]
    [InlineData("content")]
    [InlineData("replacement")]
    public async Task ManagedIngestRequiresIntactDomainIntentProofIdentityAndPack(string target)
    {
        var head = await StartManagedAsync();
        string original = Assert.Single(InstalledPacks);
        await Store().PublishManagedIngestAsync(Main, head, WriteItems(0));
        string live = Assert.Single(InstalledPacks, p => p != original);
        if (target == "replacement")
        {
            File.Move(live, live + ".saved");
            File.Copy(live + ".saved", live);
        }
        else
        {
            string damaged = target == "content" ? live :
                Assert.Single(Directory.GetFiles(_dir, target, SearchOption.AllDirectories));
            Corrupt(damaged);
        }
        await Assert.ThrowsAsync<InvalidDataException>(() => Store().RecoverManagedIngestAsync());
        Assert.True(File.Exists(live));
        Assert.Single(ManagedJobs);
        await VerifyManagedAsync(0);
    }

    [Fact]
    public async Task ManagedIngestCannotTransplantBetweenPoliciesRepositoriesOrSlots()
    {
        var head = await StartManagedAsync();
        await Store().PublishManagedIngestAsync(Main, head, WriteItems(0));
        var job = Assert.Single(ManagedJobs);
        var live = InstalledPacks;
        var slot = job[..^2] + "01";
        Directory.Move(job, slot);
        Assert.Equal(new IngestRecovery(0, 0, 0, 1), await Store().RecoverManagedIngestAsync());
        Directory.Move(slot, job);

        string second = Path.Combine(_dir, "second");
        PublicationFiles.CreateCollectible(second, TimeSpan.FromDays(1), [Main, Archive]);
        var destination = new RepositoryStore(second);
        await destination.PublishManagedIngestAsync(Main, null, WriteItems(0));
        var other = Path.Combine(second, Path.GetFileName(job));
        Directory.Move(job, other);
        Assert.Equal(new IngestRecovery(0, 0, 0, 1), await destination.RecoverManagedIngestAsync());
        File.Copy(Path.Combine(_dir, "ingest.domain"), Path.Combine(second, "ingest.domain"), true);
        await Assert.ThrowsAsync<InvalidDataException>(() => destination.RecoverManagedIngestAsync());
        Directory.Move(other, job);

        string guard = Path.Combine(_dir, "collection.guard");
        var saved = File.ReadAllBytes(guard);
        File.WriteAllBytes(guard, RetentionPolicy.Encode(TimeSpan.Zero, 1, [Main, Archive]));
        await Assert.ThrowsAsync<InvalidDataException>(() => Store().RecoverManagedIngestAsync());
        File.WriteAllBytes(guard, saved);
        Assert.Equal(live, InstalledPacks);
        Assert.Equal(new IngestRecovery(1, 1, 0, 0), await Store().RecoverManagedIngestAsync());
    }

    [Fact]
    public async Task ManagedIngestUnrecognizedEntriesAndMissingRefBlockDestructiveCleanup()
    {
        var head = await StartManagedAsync();
        await Store().PublishManagedIngestAsync(Main, head, WriteItems(0));
        var live = InstalledPacks;
        var unknown = Path.Combine(Assert.Single(ManagedJobs), "stage", new string('1', 64) + ".pack");
        File.WriteAllText(unknown, "private but unrecognized");
        Assert.Equal(new IngestRecovery(0, 0, 0, 1), await Store().RecoverManagedIngestAsync());
        Assert.True(File.Exists(unknown));
        File.Delete(unknown);
        string archive = Path.Combine(_dir, "ref-archive.head");
        File.Move(archive, archive + ".saved");
        await Assert.ThrowsAsync<FileNotFoundException>(() => Store().RecoverManagedIngestAsync());
        Assert.Equal(live, InstalledPacks);
        File.Move(archive + ".saved", archive);
        Assert.Equal(new IngestRecovery(1, 1, 0, 0), await Store().RecoverManagedIngestAsync());
    }

    [Theory]
    [InlineData("IngestOrphanReturned", 2)]
    [InlineData("IngestFinished", 0)]
    public async Task ManagedIngestCanResumeAfterInterruptedMultiPackReturn(string phase, int outstanding)
    {
        var head = await StartManagedAsync();
        var original = Assert.Single(InstalledPacks);
        await Assert.ThrowsAsync<IOException>(() => StopIngest("RefStaged").PublishManagedIngestAsync(
            Main, head, WriteItems(1, 2, 3), new() { TargetBytes = PackLayout.MinimumPackBytes + 1 }));
        Assert.Equal(4, InstalledPacks.Length);
        await Assert.ThrowsAsync<IOException>(() => StopIngest(phase).RecoverManagedIngestAsync());
        Assert.Equal(new IngestRecovery(1, outstanding, 0, 0), await Store().RecoverManagedIngestAsync());
        Assert.Equal(original, Assert.Single(InstalledPacks));
        Assert.Equal(default, await Store().RecoverManagedIngestAsync());
    }

    [Fact]
    public async Task ManagedIngestSpentProofCannotClaimRecreatedWinnerAfterPrivateLoss()
    {
        var head = await StartManagedAsync();
        await Store().PublishManagedIngestAsync(Main, head, WriteItems(0));
        await Assert.ThrowsAsync<IOException>(() => StopIngest("IngestOrphanReturned").RecoverManagedIngestAsync());
        var job = Assert.Single(ManagedJobs);
        var stage = Assert.Single(Directory.GetFiles(Path.Combine(job, "stage"), "*.pack"));
        var winner = Path.Combine(_dir, Path.GetFileName(stage));
        File.Move(stage, winner); // same inode, same bytes, but no current success receipt
        Assert.Equal(new IngestRecovery(0, 0, 1, 0), await Store().RecoverManagedIngestAsync());
        Assert.True(File.Exists(winner));
        await VerifyManagedAsync(0);
    }

    private static long OneGroup(int objects) =>
        32 + Policy.Size(1, 0) + 64 + 32 + PackLayout.FixedBytes + objects * (1L + PackLayout.IndexStride);

    [Fact]
    public async Task ManagedIngestDiscardsOnlyPrivateStagingOnOrdinaryFailure()
    {
        var head = await StartManagedAsync();
        var store = Store();
        var baseline = Assert.Single(InstalledPacks);
        await Assert.ThrowsAsync<ArgumentException>(() =>
            store.PublishManagedIngestAsync(Main, head, WriteItems(1), new() { TargetBytes = 0 }));
        Assert.Empty(ManagedJobs);

        await Assert.ThrowsAsync<IOException>(() =>
            store.PublishManagedIngestAsync(Main, head, async (session, ct) =>
            {
                await WriteItems(1)(session, ct);
                throw new IOException("producer");
            }));
        Assert.Empty(ManagedJobs);

        static IEnumerable<string> RejectManifests()
        {
            yield return "unobserved";
            throw new IOException("manifest enumeration");
        }

        await Assert.ThrowsAsync<IOException>(() =>
            store.PublishManagedIngestAsync(Main, head, WriteItems(2), manifests: RejectManifests()));
        Assert.Empty(ManagedJobs);
        using var cancel = new CancellationTokenSource();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            store.PublishManagedIngestAsync(Main, head, async (session, ct) =>
            {
                await WriteItems(3)(session, ct);
                cancel.Cancel();
            }, ct: cancel.Token));
        Assert.Empty(ManagedJobs);
        Assert.Equal(head, store.Head(Main));
        Assert.Equal(baseline, Assert.Single(InstalledPacks));
        await VerifyManagedAsync(0);
    }

    [Fact]
    public async Task ManagedIngestPreservesUnexpectedPrivateEntriesOnProducerFailure()
    {
        var head = await StartManagedAsync();
        string? path = null;
        await Assert.ThrowsAsync<IOException>(() => Store().PublishManagedIngestAsync(Main, head, (_, _) =>
        {
            path = Path.Combine(Assert.Single(ManagedJobs), "stage", "unexpected");
            File.WriteAllText(path, "preserve");
            throw new IOException("producer");
        }));
        Assert.Equal("preserve", File.ReadAllText(path!));
        Assert.Single(ManagedJobs);
        Assert.Equal(head, Store().Head(Main));
    }

    [Fact]
    public async Task ManagedIngestChargesReceiptsAndReplacementsBeforeExposure()
    {
        var head = await StartManagedAsync();
        var store = Store(limits: Policy with { MaxManagedIngestBytes = OneGroup(2) - 1 });
        await Assert.ThrowsAsync<PackLimitException>(() => store.PublishManagedIngestAsync(Main, head, WriteItems(0, 1)));
        Assert.Single(InstalledPacks);
        Assert.Empty(ManagedJobs);
        Assert.Equal(default, await Store().RecoverManagedIngestAsync());

        long exact = OneGroup(2) + OneGroup(1);
        store = Store(limits: Policy with { MaxManagedIngestBytes = exact - 1 });
        await Assert.ThrowsAsync<PackLimitException>(() => store.PublishManagedIngestAsync(Main, head, WriteItems(0, 1)));
        Assert.Equal(head, Store().Head(Main));
        Assert.Equal(2, InstalledPacks.Length);
        Assert.Single(ManagedJobs);
        Assert.Equal(new IngestRecovery(1, 1, 0, 0), await Store().RecoverManagedIngestAsync());

        store = Store(limits: Policy with { MaxManagedIngestBytes = exact });
        await store.PublishManagedIngestAsync(Main, head, WriteItems(0, 1));
        Assert.Equal(new IngestRecovery(2, 1, 0, 0), await store.RecoverManagedIngestAsync());
        await VerifyManagedAsync(0, 1);
    }

    [Fact]
    public async Task ManagedIngestChargesFailedCasBeforeRetryingNewBasis()
    {
        var head = await StartManagedAsync();
        var winner = await PackAsync(Sha, [1]);
        using var gate = new PauseOnce(PublicationPoint.RefStaged);
        var store = Store(gate.Checkpoint, Policy with
        {
            MaxManagedIngestBytes = OneGroup(3) + OneGroup(2) + OneGroup(1) - 1
        });
        var pending = Task.Run(() => store.PublishManagedIngestAsync(Main, head, WriteItems(0, 1, 2)));
        try
        {
            await gate.WaitAsync();
            await Store().PublishAsync(Main, head, [winner]);
        }
        finally { gate.Resume(); }
        await Assert.ThrowsAsync<PackLimitException>(() => pending);
        Assert.Equal(2, ManagedJobs.Length);
        Assert.Equal(new IngestRecovery(2, 2, 0, 0), await Store().RecoverManagedIngestAsync());
        await VerifyManagedAsync(0, 1);
    }

    [Fact]
    public async Task ManagedIngestCancellationPreservesProofAndAbortsBeforeFirstReclamation()
    {
        var head = await StartManagedAsync();
        using var cancellation = new CancellationTokenSource();
        var writer = Store(point =>
        {
            if (point == PublicationPoint.IngestMoved) cancellation.Cancel();
        });
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            writer.PublishManagedIngestAsync(Main, head, WriteItems(0), ct: cancellation.Token));
        Assert.Equal(2, InstalledPacks.Length);
        using var second = new CancellationTokenSource();
        var recovery = Store(point =>
        {
            if (point == PublicationPoint.HistoryVerified) second.Cancel();
        });
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => recovery.RecoverManagedIngestAsync(second.Token));
        Assert.Equal(2, InstalledPacks.Length);
        Assert.Equal(new IngestRecovery(1, 1, 0, 0), await Store().RecoverManagedIngestAsync());
        await VerifyManagedAsync(0);
    }

    [Fact]
    public async Task ManagedIngestInterruptedReturnRechecksSpentProofBeforeDeletingPrivateBytes()
    {
        var head = await StartManagedAsync();
        await Store().PublishManagedIngestAsync(Main, head, WriteItems(0));
        await Assert.ThrowsAsync<IOException>(() => StopIngest("IngestOrphanReturned").RecoverManagedIngestAsync());
        string stage = Assert.Single(Directory.GetFiles(Path.Combine(Assert.Single(ManagedJobs), "stage"), "*.pack"));
        string saved = Path.Combine(_dir, "saved");
        File.Move(stage, saved);
        File.Copy(saved, stage);
        await Assert.ThrowsAsync<InvalidDataException>(() => Store().RecoverManagedIngestAsync());
        Assert.True(File.Exists(stage));
        Assert.True(File.Exists(saved));
        await VerifyManagedAsync(0);
    }

    [Fact]
    public async Task ManagedIngestInterruptedFastCleanupOnlyResumesInDiscardMode()
    {
        var head = await StartManagedAsync();
        var result = await StopIngest("IngestFinished").PublishManagedIngestAsync(Main, head, WriteItems(1));
        Assert.Equal(result.Head, Store().Head(Main));
        var job = Assert.Single(Directory.GetDirectories(_dir, "ingest-done-*"));
        string unexpected = Path.Combine(job, "stage", new string('a', 64) + ".pack");
        File.WriteAllText(unexpected, "unknown");
        Assert.Equal(new IngestRecovery(0, 0, 0, 1), await Store().RecoverManagedIngestAsync());
        Assert.True(File.Exists(unexpected));
        File.Delete(unexpected);
        Assert.Equal(new IngestRecovery(1, 0, 0, 0), await Store().RecoverManagedIngestAsync());
        await VerifyManagedAsync(0, 1);
    }

    [Fact]
    public async Task ManagedIngestRecoveryRequiresBoundedRootsAndWorksWithoutDerivedIndexes()
    {
        var head = await StartManagedAsync();
        await Store().PublishManagedIngestAsync(Main, head, WriteItems(0));
        await Assert.ThrowsAsync<ChunkShift.Repository.Indexes.IndexLimitException>(() =>
            Store(limits: Policy with { MaxRootBytes = Policy.Size(1, 0) - 1 }).RecoverManagedIngestAsync());
        var files = new PublicationFiles(_dir, Policy, null);
        string membership = files.RootPath(files.Generation(head).Root);
        Corrupt(membership);
        await Assert.ThrowsAsync<InvalidDataException>(() => Store().RecoverManagedIngestAsync());
        Corrupt(membership);
        var indexes = Directory.GetFiles(_dir, "*.gix", SearchOption.AllDirectories);
        Assert.NotEmpty(indexes);
        foreach (var index in indexes) File.Move(index, index + ".saved");
        Assert.Equal(new IngestRecovery(1, 1, 0, 0), await Store().RecoverManagedIngestAsync());
        foreach (var index in indexes) File.Move(index + ".saved", index);
        await VerifyManagedAsync(0);
    }

    [Fact]
    public async Task ManagedIngestTwoCreatorsAgreeOnOneDomainAndOnlyOnePhysicalCopy()
    {
        var head = await StartManagedAsync();
        var gates = new[]
        {
            new PauseOnce(PublicationPoint.IngestIntentReady), new PauseOnce(PublicationPoint.IngestIntentReady)
        };
        var pending = gates.Select(gate => Task.Run(() =>
            Store(gate.Checkpoint).PublishManagedIngestAsync(Main, head, WriteItems(1)))).ToArray();
        try
        {
            await Task.WhenAll(gates.Select(gate => gate.WaitAsync()));
            Assert.Equal(2, ManagedJobs.Length);
            await Assert.ThrowsAnyAsync<IOException>(() => Store().RecoverManagedIngestAsync());
            gates[0].Resume();
            Assert.True((await pending[0]).Changed);
        }
        finally
        {
            foreach (var gate in gates) gate.Resume();
            try { await Task.WhenAll(pending); }
            finally { foreach (var gate in gates) gate.Dispose(); }
        }
        Assert.False((await pending[1]).Changed);
        Assert.Equal((await pending[0]).Head, (await pending[1]).Head);
        Assert.Equal(new IngestRecovery(1, 1, 0, 0), await Store().RecoverManagedIngestAsync());
        Assert.Equal(2, InstalledPacks.Length);
        await VerifyManagedAsync(0, 1);
    }

    [Fact]
    public async Task ManagedIngestRechecksPrivateNamesAfterTransitionToDiscard()
    {
        var head = await StartManagedAsync();
        await Store().PublishManagedIngestAsync(Main, head, WriteItems(0));
        string unexpected = "";
        var interrupted = Store(point =>
        {
            if (point != PublicationPoint.IngestFinished) return;
            unexpected = Path.Combine(Assert.Single(ManagedJobs), "stage", "foreign.tmp");
            File.WriteAllText(unexpected, "unrelated");
        });
        await Assert.ThrowsAsync<IOException>(() => interrupted.RecoverManagedIngestAsync());
        Assert.Equal("unrelated", File.ReadAllText(unexpected));
        File.Delete(unexpected);
        Assert.Equal(new IngestRecovery(1, 0, 0, 0), await Store().RecoverManagedIngestAsync());
        await VerifyManagedAsync(0);
    }
}
