using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed partial class PublicationTests
{
    [Theory]
    [InlineData("PacksReady")]
    [InlineData("SegmentStaged")]
    [InlineData("SegmentInstalled")]
    [InlineData("CatalogInstalled")]
    [InlineData("ManifestInstalled")]
    [InlineData("RootInstalled")]
    [InlineData("GenerationInstalled")]
    [InlineData("RefStaged")]
    [InlineData("IndexReady")]
    [InlineData("CandidateOpened")]
    [InlineData("IndexAdmitted")]
    [InlineData("DependenciesChecked")]
    public async Task BeforeReplacementAnyFailureKeepsTheWholePreviousView(string boundary)
    {
        var cut = Enum.Parse<PublicationPoint>(boundary);
        var control = Store();
        var parent = (await control.PublishAsync(Main, null, [await PackAsync(Sha, [0])])).Head;
        byte[] raw = [4, 8, 12];
        var pack = await PackAsync(Blake, raw);
        var (manifest, _) = await ManifestAsync(raw, Blake);
        var original = File.ReadAllBytes(RefPath);
        var failing = Store(p => { if (p == cut) throw new IOException("injected"); });
        var error = await Assert.ThrowsAsync<IOException>(() => failing.PublishAsync(Main, parent, [pack], [manifest]));
        Assert.Equal("injected", error.Message);
        Assert.Equal(original, File.ReadAllBytes(RefPath));
        Assert.Empty(Directory.GetFiles(_dir, "*.tmp", SearchOption.AllDirectories));
        Assert.Empty(control.Open(Main).Locate(Key(raw, Blake)));
        await control.Open(Main).VerifyAsync();
        var winner = await control.PublishAsync(Main, parent, [pack], [manifest]);
        Assert.Equal(2, winner.Head.Sequence);
        Assert.Equal(raw, await control.Open(Main).ReadAsync(Key(raw, Blake), raw.Length));
    }

    [Theory]
    [InlineData("RefSwapped")]
    [InlineData("RefSynced")]
    public async Task LostResponseIsReconciledFromTheNamedHistoryWithoutAnotherWrite(string boundary)
    {
        var cut = Enum.Parse<PublicationPoint>(boundary);
        var failing = Store(p => { if (p == cut) throw new IOException("no reply"); });
        var pack = await PackAsync(Sha, [1]);
        var failure = await Assert.ThrowsAsync<PublicationUnknownException>(() =>
            failing.PublishAsync(Main, null, [pack]));
        var current = Store();
        Assert.Equal(Main, failure.Name);
        Assert.Equal(failure.Candidate, current.Head(Main));
        Assert.Equal(PublicationStatus.Current, current.Reconcile(Main, failure.Candidate));
        var child = await current.PublishAsync(Main, failure.Candidate, [await PackAsync(Sha, [2])]);
        Assert.Equal(2, child.Head.Sequence);
        Assert.Equal(PublicationStatus.Historical, current.Reconcile(Main, failure.Candidate));
        Assert.Equal(PublicationStatus.Unknown, current.Reconcile("other", failure.Candidate));
        var bounded = Store(limits: Policy with { MaxHistory = 1 });
        Assert.Equal(PublicationStatus.Unknown, bounded.Reconcile(Main, failure.Candidate));
        await Assert.ThrowsAsync<PublicationConflictException>(() =>
            bounded.PublishAsync(Main, failure.Candidate, [pack]));
        Assert.Equal(child.Head, current.Head(Main));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task CancellationHasAnExplicitCommitPoint(bool before)
    {
        using var cancel = new CancellationTokenSource();
        var store = Store(p =>
        {
            if (p == (before ? PublicationPoint.RefStaged : PublicationPoint.RefSwapped)) cancel.Cancel();
        });
        var pack = await PackAsync(Sha, [4]);
        var publish = store.PublishAsync(Main, null, [pack], ct: cancel.Token);
        if (before)
        {
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => publish);
            Assert.Null(store.Head(Main));
        }
        else
        {
            var result = await publish;
            Assert.Equal(result.Head, store.Head(Main));
            await store.Open(Main).VerifyAsync();
        }
    }

    [Theory]
    [InlineData("absent-gix")]
    [InlineData("corrupt-gix")]
    [InlineData("bad-pack")]
    [InlineData("bad-generation")]
    [InlineData("bad-root")]
    [InlineData("bad-gic")]
    [InlineData("bad-ref")]
    public async Task CandidateMustStillBeReadableWhenItsRefIsStaged(string fault)
    {
        var control = Store();
        var parent = (await control.PublishAsync(Main, null, [await PackAsync(Sha, [42])])).Head;
        var pack = await PackAsync(Blake, [99]);
        var prior = Directory.GetFiles(_dir, "*", SearchOption.AllDirectories).ToHashSet(StringComparer.Ordinal);
        var store = Store(point =>
        {
            if (point != PublicationPoint.RefStaged) return;
            var files = Directory.GetFiles(_dir, "*", SearchOption.AllDirectories).Where(p => !prior.Contains(p)).ToArray();
            string path = fault switch
            {
                "bad-pack" => PathOf(pack),
                "bad-generation" => files.Single(s => s.EndsWith(".gen", StringComparison.Ordinal)),
                "bad-root" => files.Single(s => s.EndsWith(".root", StringComparison.Ordinal)),
                "bad-gic" => files.Last(s => s.EndsWith(".gic", StringComparison.Ordinal) && new FileInfo(s).Length > 208),
                "bad-ref" => files.Single(s => s.EndsWith(".tmp", StringComparison.Ordinal)),
                _ => files.Single(s => s.EndsWith(".gix", StringComparison.Ordinal))
            };
            if (fault == "absent-gix") File.Delete(path);
            else Corrupt(path);
        });
        var failure = await Record.ExceptionAsync(() => store.PublishAsync(Main, parent, [pack]));
        Assert.True(failure is InvalidDataException or PackDescriptorMismatchException or FileNotFoundException);
        Assert.Equal(parent, control.Head(Main));
        await control.Open(Main).VerifyAsync();
    }

    [Fact]
    public async Task RecoveryRechecksThePhysicalDigestAfterStaging()
    {
        var pack = await PackAsync(Sha, [42]);
        var parent = (await Store().PublishAsync(Main, null, [pack])).Head;
        var store = Store(point =>
        {
            if (point == PublicationPoint.RefStaged) Corrupt(PathOf(pack));
        });
        await Assert.ThrowsAsync<PackDescriptorMismatchException>(() => store.RebuildAsync(Main, parent));
        Assert.Equal(parent, store.Head(Main));
    }

    [Fact]
    public async Task StaleWriterRebasesOnlyItsStillMissingPacksInTwoAttempts()
    {
        var original = Store();
        var first = (await original.PublishAsync(Main, null, [await PackAsync(Sha, [0])])).Head;
        var a = await PackAsync(Sha, [1]);
        var b = await PackAsync(Blake, [2]);
        var common = await PackAsync(Sha, [3]);
        using var gate = new PauseOnce(PublicationPoint.RefStaged);
        var loser = Store(gate.Checkpoint);
        var pending = Task.Run(() => loser.PublishAsync(Main, first, [a, common], maxAttempts: 2));
        RepositoryHead winner;
        try
        {
            await gate.WaitAsync();
            winner = (await original.PublishAsync(Main, first, [b, common], maxAttempts: 1)).Head;
            await Assert.ThrowsAsync<PublicationConflictException>(() =>
                original.PublishAsync(Main, first, [a], maxAttempts: 1));
        }
        finally { gate.Resume(); }
        var result = await pending;
        Assert.Equal(1, result.Rebases);
        Assert.Equal(3, result.Head.Sequence);
        Assert.Equal(winner.Id, original.Open(Main).Generation.Parent);
        var view = original.Open(Main);
        await view.VerifyAsync();
        Assert.Equal(4, view.Root.Packs.Count);
        Assert.Single(view.Locate(Key([3])));
        Assert.Equal(PublicationStatus.Historical, original.Reconcile(Main, winner));
    }

    [Fact]
    public async Task LockContentionIsLocalToOneNamedRefAndNeverCreatesALostUpdate()
    {
        var control = Store();
        var first = (await control.PublishAsync(Main, null, [await PackAsync(Sha, [0])])).Head;
        var second = await PackAsync(Sha, [1]);
        var third = await PackAsync(Sha, [2]);
        using var gate = new PauseOnce(PublicationPoint.RefSwapped);
        var busy = Store(gate.Checkpoint);
        var pending = Task.Run(() => busy.PublishAsync(Main, first, [second]));
        try
        {
            await gate.WaitAsync();
            var pinned = control.Open(Main);
            Assert.Equal(2, pinned.Generation.Head.Sequence);
            await Assert.ThrowsAsync<PublicationConflictException>(() =>
                control.PublishAsync(Main, pinned.Generation.Head, [third], maxAttempts: 1));
            var other = await control.PublishAsync("other", null, [third], maxAttempts: 1);
            Assert.Equal(other.Head, control.Head("other"));
            Assert.Empty(pinned.Locate(Key([2])));
            Assert.Equal(new byte[] { 1 }, await pinned.ReadAsync(Key([1]), 1));
        }
        finally { gate.Resume(); }
        var result = await pending;
        Assert.Equal(result.Head, control.Head(Main));
        File.Copy(RefPath, Path.Combine(_dir, "ref-other.head"), overwrite: true);
        Assert.Throws<InvalidDataException>(() => control.Head("other"));
    }

    [Theory]
    [InlineData("append")]
    [InlineData("compact")]
    [InlineData("rebuild")]
    public async Task RacingMaintenanceAlwaysExtendsTheWinningMembership(string paused)
    {
        var control = Store();
        var a = await PackAsync(Sha, [1]);
        var b = await PackAsync(Sha, [2]);
        var c = await PackAsync(Blake, [3]);
        var first = await control.PublishAsync(Main, null, [a]);
        var basis = (await control.PublishAsync(Main, first.Head, [b])).Head;
        var old = control.Open(basis);
        using var gate = new PauseOnce(PublicationPoint.RefStaged);
        var writer = Store(gate.Checkpoint);
        var pending = Task.Run(() => paused switch
        {
            "compact" => writer.CompactAsync(Main, basis, 2),
            "rebuild" => writer.RebuildAsync(Main, basis, 2),
            _ => writer.PublishAsync(Main, basis, [c], maxAttempts: 2)
        });
        PublicationResult winner;
        try
        {
            await gate.WaitAsync();
            winner = paused == "append"
                ? await control.RebuildAsync(Main, basis, 1)
                : await control.PublishAsync(Main, basis, [c], maxAttempts: 1);
        }
        finally { gate.Resume(); }
        var result = await pending;
        var live = control.Open(Main);
        var published = control.Open(winner.Head);
        Assert.Equal(1, result.Rebases);
        Assert.Equal(result.Head, live.Generation.Head);
        Assert.Equal(winner.Head.Id, live.Generation.Parent);
        Assert.Equal(3, live.Root.Packs.Count);
        Assert.Equal(c, live.Root.Find(c.PackId));
        Assert.Null(old.Root.Find(c.PackId));
        if (paused == "append")
        {
            Assert.NotEqual(old.Generation.IndexSpace, published.Generation.IndexSpace);
            Assert.Equal(published.Generation.IndexSpace, live.Generation.IndexSpace);
        }
        else Assert.Equal(published.Root.Id, live.Root.Id);
        await live.VerifyAsync();
        await old.VerifyAsync();
    }

    private sealed class PauseOnce(PublicationPoint boundary) : IDisposable
    {
        private readonly TaskCompletionSource _ready = new(TaskCreationOptions.RunContinuationsAsynchronously);
        private readonly ManualResetEventSlim _resume = new();
        internal void Checkpoint(PublicationPoint point)
        {
            if (point != boundary || !_ready.TrySetResult()) return;
            if (!_resume.Wait(TimeSpan.FromSeconds(15))) throw new TimeoutException();
        }

        internal Task WaitAsync() => _ready.Task.WaitAsync(TimeSpan.FromSeconds(15));
        internal void Resume() => _resume.Set();
        public void Dispose() => _resume.Dispose();
    }

    private static void Corrupt(string path)
    {
        var bytes = File.ReadAllBytes(path);
        bytes[^1] ^= 1;
        File.WriteAllBytes(path, bytes);
    }
}
