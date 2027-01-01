using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Collection;

public sealed class CollectionRecoveryTests : IDisposable
{
    private readonly string _parent = Directory.CreateTempSubdirectory("gc-recovery-").FullName;
    private readonly byte[] _raw = new byte[8192];
    private readonly byte[] _zeros = new byte[8192];
    private readonly byte[] _unused = [9, 8, 7];
    private readonly byte[] _obsolete = [5, 6];
    private string Root => Path.Combine(_parent, "store");
    private const string Main = "main";

    public CollectionRecoveryTests()
    {
        new Random(147).NextBytes(_raw);
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero);
    }

    public void Dispose() => Directory.Delete(_parent, recursive: true);

    private string PathOf(PackDescriptor pack) => Path.Combine(Root, pack.PackId.Value.ToHexLower() + ".pack");

    private RepositoryStore Store(Action<PublicationPoint>? cut = null) => new(Root, checkpoint: cut);

    private RepositoryStore FailingAt(PublicationPoint boundary) => Store(point =>
    {
        if (point == boundary) throw new IOException("injected");
    });

    private async Task<PackDescriptor> PackAsync(params byte[][] data)
    {
        using var ingest = new PackIngest(Root, new() { CompressionLevel = 3 });
        foreach (var bytes in data) await ingest.AppendAsync(bytes, Key(bytes));
        return Assert.Single((await ingest.CompleteAsync()).Packs);
    }

    private async Task<string> ManifestAsync(string name, byte[] bytes)
    {
        var path = Path.Combine(_parent, name + ".csm");
        using var source = new MemoryStream(bytes);
        using var output = File.Create(path);
        var info = await ChunkManifest.CreateAsync(source, output, new() { HashSuite = Sha });
        Assert.Equal(1, info.ChunkCount);
        return path;
    }

    private async Task<RepositoryHead> SeedAsync()
    {
        // The middle frame is dead. Moving the remaining two requires rebuilding
        // physical offsets even when the exact encoded bytes are preserved.
        var mixed = await PackAsync(_raw, _unused, _zeros);
        var dead = await PackAsync(_obsolete);
        var raw = await ManifestAsync("raw", _raw);
        var zeros = await ManifestAsync("zstd", _zeros);
        return (await Store().PublishAsync(Main, null, [mixed, dead], [raw, zeros])).Head;
    }

    private async Task CheckAsync(RepositoryReadView view, bool collected)
    {
        await view.VerifyAsync();
        Assert.Equal(2, view.Root.Manifests.Count);
        Assert.Equal(collected ? 2 : 4, view.Root.Locations);
        Assert.Equal(_raw, await view.ReadAsync(Key(_raw), _raw.Length));
        Assert.Equal(_zeros, await view.ReadAsync(Key(_zeros), _zeros.Length));
        foreach (var bytes in new[] { _unused, _obsolete })
        {
            if (collected) Assert.Empty(view.Locate(Key(bytes)));
            else Assert.Equal(bytes, await view.ReadAsync(Key(bytes), bytes.Length));
        }
    }

    private byte[] Stored(IndexHit hit) => File.ReadAllBytes(PathOf(hit.Pack))
        .AsSpan(checked((int)hit.Frame.Offset), hit.Frame.StoredLength).ToArray();

    [Fact]
    public async Task RepackCopiesVerifiedRawAndZstdBytesAndAccountsForEveryRemovedRow()
    {
        var basis = await SeedAsync();
        var store = Store();
        using var old = store.Open(basis);
        var result = await store.RepackAsync(basis, manifestsOnly: true, runKeys: 1);
        Assert.Equal(2, result.LiveKeys);
        Assert.Equal(2, result.CopiedFrames);
        Assert.Equal(2, result.Packs.Count);
        var mixed = Assert.Single(result.Packs, p => p.Pack.FrameCount == 3);
        var dead = Assert.Single(result.Packs, p => p.Pack.FrameCount == 1);
        Assert.Equal(0, dead.LiveFrames);
        Assert.Equal(dead.Pack.PhysicalBytes, dead.ReclaimableBytes);
        Assert.Equal(2, mixed.LiveFrames);
        Assert.Equal(mixed.LiveFrames, mixed.SelectedFrames);
        Assert.Equal(PackLayout.IndexStride + _unused.Length, mixed.ReclaimableBytes);
        using var current = store.Open(result.Head);
        Assert.Equal(basis.Id, current.Generation.Parent);
        Assert.Equal(old.Root.Manifests.ToArray(), current.Root.Manifests.ToArray());
        long stored = 0;
        foreach (var (data, encoding) in new[] { (_raw, PackEncoding.Raw), (_zeros, PackEncoding.ZstdSingleChunk) })
        {
            var original = Assert.Single(old.Locate(Key(data)));
            var copied = Assert.Single(current.Locate(Key(data)));
            Assert.NotEqual(original.Pack.PackId, copied.Pack.PackId);
            Assert.NotEqual(original.Pack.PackDigest, copied.Pack.PackDigest);
            Assert.Equal(encoding, original.Frame.Encoding);
            Assert.Equal(encoding, copied.Frame.Encoding);
            Assert.Equal(original.Frame.Crc32C, copied.Frame.Crc32C);
            Assert.Equal(Stored(original), Stored(copied));
            stored += copied.Frame.StoredLength;
        }
        Assert.Equal(stored, mixed.LiveStoredBytes);
        Assert.Equal(stored, mixed.SelectedStoredBytes);
        await CheckAsync(current, collected: true);
        await CheckAsync(old, collected: false);
    }

    [Theory]
    [InlineData("MarkRun")]
    [InlineData("MarkMerge")]
    [InlineData("MarksReady")]
    [InlineData("FrameCopied")]
    [InlineData("PacksReady")]
    [InlineData("SegmentInstalled")]
    [InlineData("GenerationInstalled")]
    [InlineData("RefStaged")]
    public async Task InterruptedRepackPreservesTheOldGenerationAndCanRestart(string boundary)
    {
        var basis = await SeedAsync();
        var fault = FailingAt(Enum.Parse<PublicationPoint>(boundary));
        var error = await Assert.ThrowsAsync<IOException>(() =>
            fault.RepackAsync(basis, manifestsOnly: true, runKeys: 1));
        Assert.Equal("injected", error.Message);
        var recovered = Store();
        Assert.Equal(basis, recovered.Head(Main));
        using var original = recovered.Open(Main);
        await CheckAsync(original, collected: false);
        var retry = await recovered.RepackAsync(basis, manifestsOnly: true, runKeys: 1);
        Assert.Equal(basis.Sequence + 1, retry.Head.Sequence);
        using var next = Store().Open(Main);
        Assert.Equal(retry.Head, next.Generation.Head);
        await CheckAsync(next, collected: true);
        await CheckAsync(original, collected: false);
    }

    [Theory]
    [InlineData("RefSwapped")]
    [InlineData("RefSynced")]
    public async Task LostRepackAcknowledgmentDoesNotInvalidateAnOldReader(string boundary)
    {
        var basis = await SeedAsync();
        using var pinned = Store().Open(basis);
        var fault = FailingAt(Enum.Parse<PublicationPoint>(boundary));
        var lost = await Assert.ThrowsAsync<PublicationUnknownException>(() =>
            fault.RepackAsync(basis, manifestsOnly: true, runKeys: 1));
        var recovered = Store();
        Assert.Equal(PublicationStatus.Current, recovered.Reconcile(Main, lost.Candidate));
        Assert.Equal(PublicationStatus.Historical, recovered.Reconcile(Main, basis));
        using var current = recovered.Open(Main);
        Assert.Equal(lost.Candidate, current.Generation.Head);
        await CheckAsync(current, collected: true);
        await CheckAsync(pinned, collected: false);
    }

    [Theory]
    [InlineData("MarkRun")]
    [InlineData("FrameCopied")]
    [InlineData("RefStaged")]
    public async Task CancellationBeforeCommitReleasesScratchAndPreservesTheRef(string boundary)
    {
        var basis = await SeedAsync();
        using var cancel = new CancellationTokenSource();
        var cut = Enum.Parse<PublicationPoint>(boundary);
        var store = Store(point => { if (point == cut) cancel.Cancel(); });
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            store.RepackAsync(basis, manifestsOnly: true, runKeys: 1, ct: cancel.Token));
        Assert.Equal(basis, Store().Head(Main));
        Assert.Empty(Directory.GetDirectories(Root, "mark-*", SearchOption.AllDirectories));
        using var original = Store().Open(Main);
        await CheckAsync(original, collected: false);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task DamagedReplacementVetoesPublicationOrPhysicalDeletion(bool beforeSwap)
    {
        var basis = await SeedAsync();
        string[] old;
        using (var view = Store().Open(basis)) old = view.Root.Packs.Select(PathOf).ToArray();

        // Discover the fresh file only for test fault injection. There is exactly
        // one mixed pack with two surviving frames and no other staged writers.
        string? path = null;
        byte[]? original = null;
        void Corrupt()
        {
            path = Assert.Single(Directory.GetFiles(Root, "*.pack").Except(old));
            original = File.ReadAllBytes(path);
            var damaged = (byte[])original.Clone();
            damaged[PackLayout.HeaderBytes] ^= 1;
            File.WriteAllBytes(path, damaged);
        }

        Exception? failure;
        if (beforeSwap)
        {
            var fault = Store(point => { if (point == PublicationPoint.RefStaged) Corrupt(); });
            failure = await Record.ExceptionAsync(() => fault.RepackAsync(basis, manifestsOnly: true));
            Assert.Equal(basis, Store().Head(Main));
        }
        else
        {
            var store = Store();
            var next = await store.RepackAsync(basis, manifestsOnly: true);
            var ticket = store.Retire(basis);
            Corrupt();
            failure = await Record.ExceptionAsync(() => store.SweepAsync(ticket));
            Assert.Equal(next.Head, Store().Head(Main));
        }
        Assert.NotNull(path);
        Assert.NotNull(original);
        Assert.True(failure is InvalidDataException or PackDescriptorMismatchException);
        Assert.All(old, file => Assert.True(File.Exists(file)));
        File.WriteAllBytes(path, original);
        using var current = Store().Open(Main);
        await CheckAsync(current, collected: !beforeSwap);
    }

    [Fact]
    public async Task RetirementAndPartialSweepConvergeAfterIndependentFailures()
    {
        var basis = await SeedAsync();
        var store = Store();
        string[] old;
        using (var view = store.Open(basis)) old = view.Root.Packs.Select(PathOf).ToArray();
        var next = await store.RepackAsync(basis, manifestsOnly: true, runKeys: 1);
        var retirement = FailingAt(PublicationPoint.RetirementStarted);
        Assert.Equal("injected", Assert.Throws<IOException>(() => retirement.Retire(basis)).Message);
        Assert.All(old, path => Assert.True(File.Exists(path)));
        var ticket = store.Retire(basis);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => store.SweepAsync(ticket, new(true)));
        Assert.All(old, path => Assert.True(File.Exists(path)));
        var sweep = FailingAt(PublicationPoint.PackDeleted);
        Assert.Equal("injected", (await Assert.ThrowsAsync<IOException>(() => sweep.SweepAsync(sweep.Retire(basis)))).Message);
        Assert.Single(old, File.Exists);
        using (var recovered = Store().Open(Main))
        {
            Assert.Equal(next.Head, recovered.Generation.Head);
            await CheckAsync(recovered, collected: true);
        }
        var restarted = Store();
        var observed = restarted.Retire(basis);
        Assert.Equal(1, await restarted.SweepAsync(observed));
        Assert.Equal(0, await restarted.SweepAsync(observed));
        Assert.All(old, path => Assert.False(File.Exists(path)));
        using var current = Store().Open(Main);
        await CheckAsync(current, collected: true);
    }
}
