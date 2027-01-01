using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed partial class PublicationTests : IDisposable
{
    private readonly string _dir = Directory.CreateTempSubdirectory("publication-").FullName;
    private const string Main = "main";
    private static readonly RepositoryLimits Policy = new()
    {
        Index = new() { SortRows = 2, MergeFanIn = 2, MaxDeltas = 2 }
    };
    private RepositoryStore Store(Action<PublicationPoint>? cut = null, RepositoryLimits? limits = null) =>
        new(_dir, limits ?? Policy, cut);

    private string PathOf(PackDescriptor pack) => Path.Combine(_dir, pack.PackId.Value.ToHexLower() + ".pack");
    private string RefPath => Path.Combine(_dir, "ref-main.head");

    private async Task<PackDescriptor> PackAsync(HashSuiteId suite, params byte[][] bytes)
    {
        using var session = new PackIngest(_dir, new() { CompressionLevel = 3 });
        foreach (var b in bytes) await session.AppendAsync(b, Key(b, suite));
        return Assert.Single((await session.CompleteAsync()).Packs);
    }

    private async Task<(string File, ManifestInfo Info)> ManifestAsync(byte[] content, HashSuiteId suite, bool bidx = true)
    {
        var path = Path.Combine(_dir, $"{Guid.NewGuid():N}.csm");
        using var output = File.Create(path);
        using var source = new MemoryStream(content);
        var info = await ChunkManifest.CreateAsync(source, output, new() { HashSuite = suite, IncludeBlockIndex = bidx });
        return (path, info);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task PackIngestAndCsmReachTheSamePinnedGeneration(bool blake)
    {
        var store = Store();
        var suite = blake ? Blake : Sha;
        byte[] raw = new byte[250_000];
        new Random(11).NextBytes(raw);
        using var stream = new MemoryStream(raw);
        using var session = new PackIngest(_dir, new() { TargetBytes = 90_000 });
        await session.ScanAsync(stream, suite);
        var sealedSet = await session.CompleteAsync();
        var (path, info) = await ManifestAsync(raw, suite);
        var first = await store.PublishAsync(Main, null, sealedSet.Packs.Reverse(), [path]);
        Assert.Equal(1, first.Head.Sequence);
        Assert.True(first.Changed);
        Assert.False(File.Exists(Path.Combine(_dir, "index.head")));
        var pinned = store.Open(Main);
        var manifest = Assert.Single(pinned.Root.Manifests);
        Assert.Equal(info.ManifestId, manifest.Id);
        Assert.Equal(info.PhysicalLength, manifest.Bytes);
        Assert.Equal(sealedSet.Locations.Count, pinned.Root.Locations);
        File.Delete(path);
        using var manifestStream = await pinned.OpenManifestAsync(0);
        using var reader = await ManifestReader.OpenAsync(manifestStream);
        var items = new ChunkInfo[3];
        int n;
        while ((n = await reader.ReadAsync(items)) != 0)
        {
            foreach (var chunk in items.Take(n))
            {
                var restored = await pinned.ReadAsync(new(suite, chunk.Id), chunk.Length);
                Assert.Equal(raw.AsSpan((int)chunk.Offset, chunk.Length).ToArray(), restored);
            }
        }
        Assert.True(reader.VerificationResult!.IsValid);
        var rebuilt = await store.RebuildAsync(Main, first.Head);
        Assert.NotEqual(first.Head, rebuilt.Head);
        Assert.Equal(pinned.Generation.Root, store.Open(Main).Generation.Root);
        Assert.Equal(pinned.Generation.Catalog, store.Open(Main).Generation.Catalog);
        Assert.NotEqual(pinned.Generation.IndexSpace, store.Open(Main).Generation.IndexSpace);
        await pinned.VerifyAsync();
        await store.Open(Main).VerifyAsync();
    }

    [Fact]
    public async Task MissingInvalidAndWrongSuiteManifestDataNeverBecomesVisible()
    {
        var store = Store();
        byte[] raw = [2, 4, 6];
        var pack = await PackAsync(Sha, raw);
        var head = (await store.PublishAsync(Main, null, [pack])).Head;
        var (missing, _) = await ManifestAsync([2, 4, 7], Sha);
        var (wrongSuite, _) = await ManifestAsync(raw, Blake);
        var (correct, _) = await ManifestAsync(raw, Sha);
        foreach (string file in new[] { missing, wrongSuite })
        {
            await Assert.ThrowsAsync<InvalidDataException>(() => store.PublishAsync(Main, head, [], [file]));
            Assert.Equal(head, store.Head(Main));
        }
        var changed = await store.PublishAsync(Main, head, [], [correct]);
        Assert.Equal(store.Open(head).Generation.Catalog, store.Open(changed.Head).Generation.Catalog);
        Assert.NotEqual(store.Open(head).Generation.Root, store.Open(changed.Head).Generation.Root);
        Assert.False((await store.PublishAsync(Main, changed.Head, [], [correct])).Changed);
        var bytes = File.ReadAllBytes(correct);
        bytes[^1] ^= 1;
        File.WriteAllBytes(correct, bytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => store.PublishAsync(Main, changed.Head, [], [correct]));
        var retained = Assert.Single(store.Open(Main).Root.Manifests);
        File.WriteAllBytes(Path.Combine(_dir, retained.Digest.ToHexLower() + ".csm"), bytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => store.Open(Main).OpenManifestAsync(0));
        await Assert.ThrowsAsync<InvalidDataException>(() => store.RebuildAsync(Main, changed.Head));
        Assert.Equal(changed.Head, store.Head(Main));
    }

    [Fact]
    public async Task CompactionAndRebasePreserveCopiesPinsAndExactBatchAnswers()
    {
        var store = Store();
        byte[] shared = new byte[8192];
        var p = await PackAsync(Sha, shared, [1]);
        var q = await PackAsync(Sha, shared, [2]);
        var r = await PackAsync(Blake, shared);
        var initial = await store.PublishAsync(Main, null, [p]);
        var pinned = store.Open(Main);
        var second = await store.PublishAsync(Main, initial.Head, [q]);
        var before = store.Open(Main);
        var saved = new[] { p, q, r }.Select(x => File.ReadAllBytes(PathOf(x))).ToArray();
        // Keep payloads unavailable for reading while merging only metadata.
        PublicationResult compacted;
        using (File.Open(PathOf(q), FileMode.Open, FileAccess.Read, FileShare.None))
            compacted = await store.CompactAsync(Main, second.Head);
        var compact = store.Open(compacted.Head);
        Assert.Equal(before.Root.Id, compact.Root.Id);
        Assert.NotEqual(before.Generation.Catalog, compact.Generation.Catalog);
        var replay = await store.PublishAsync(Main, initial.Head, [q], maxAttempts: 2);
        Assert.False(replay.Changed);
        Assert.Equal(compacted.Head, replay.Head);
        var union = await store.PublishAsync(Main, second.Head, [r, q]);
        Assert.Equal(1, union.Rebases);
        Assert.Equal(compacted.Head.Id, store.Open(Main).Generation.Parent);
        var view = store.Open(Main);
        var keys = new[] { Key(shared, Blake), Key(shared) };
        var hits = new List<(int Position, IndexHit Hit)>();
        view.BatchLocate(keys, (i, hit) => hits.Add((i, hit)));
        Assert.Collection(hits, x => Assert.Equal(0, x.Position), x => Assert.Equal(1, x.Position),
            x => Assert.Equal(1, x.Position));
        Assert.Equal(r, hits[0].Hit.Pack);
        Assert.Equal(view.Locate(keys[1]), hits.Skip(1).Select(x => x.Hit));
        Assert.Single(pinned.Locate(keys[1]));
        Assert.Empty(pinned.Locate(keys[0]));
        Assert.Equal(shared, await pinned.ReadAsync(keys[1], shared.Length));
        Assert.Equal(5, view.Root.Locations);
        await view.VerifyAsync();
        Assert.Equal(saved, new[] { p, q, r }.Select(x => File.ReadAllBytes(PathOf(x))).ToArray());
        var bad = p with { PackDigest = q.PackDigest };
        await Assert.ThrowsAsync<InvalidDataException>(() => store.PublishAsync(Main, union.Head, [bad]));
        Assert.Equal(union.Head, store.Head(Main));
    }

    [Fact]
    public async Task StableSegmentsSurviveBoundedL0RotationAndARebuildDoesNotAdoptOrphans()
    {
        var store = Store(limits: Policy with { Index = Policy.Index with { MaxSegmentLocations = 2, MaxDeltas = 1 } });
        var a = await PackAsync(Sha, [0], [1], [2], [3], [4]);
        var b = await PackAsync(Sha, [5], [6], [7], [8], [9]);
        var c = await PackAsync(Sha, [10]);
        var orphan = await PackAsync(Sha, [11]);
        var initial = await store.PublishAsync(Main, null, [a]);
        var second = await store.PublishAsync(Main, initial.Head, [b]);
        var final = await store.PublishAsync(Main, second.Head, [c]);
        var old = store.Open(Main);
        await old.VerifyAsync();
        Assert.Equal(11, old.Root.Locations);
        Assert.Null(old.Root.Find(orphan.PackId));
        Directory.Delete(Path.Combine(_dir, "idx-" + old.Generation.IndexSpace.ToHexLower()), true);
        Assert.Throws<DirectoryNotFoundException>(() => store.Open(Main));
        var rebuilt = await store.RebuildAsync(Main, final.Head);
        var fresh = store.Open(Main);
        Assert.Equal(old.Root.Id, fresh.Root.Id);
        Assert.Equal(final.Head.Id, fresh.Generation.Parent);
        Assert.Equal(rebuilt.Head, fresh.Generation.Head);
        Assert.Empty(fresh.Locate(Key([11])));
        await fresh.VerifyAsync();
        File.Delete(RefPath);
        Assert.Null(store.Head(Main));
        await Assert.ThrowsAsync<PublicationConflictException>(() => store.RebuildAsync(Main, rebuilt.Head));
        Assert.False(File.Exists(RefPath));
    }

    [Fact]
    public async Task OneReaderBindsTheExactFrameAndCannotAuthorizeReplacedPackBytes()
    {
        var store = Store();
        var pack = await PackAsync(Sha, [7, 8, 9], [3]);
        var first = await store.PublishAsync(Main, null, [pack]);
        var view = store.Open(Main);
        var hit = Assert.Single(view.Locate(Key([7, 8, 9])));
        using var lease = await view.OpenPackAsync(pack.PackId);
        Assert.Equal(first.Head, lease.Head);
        Assert.Equal(new byte[] { 7, 8, 9 }, await lease.ReadAsync(hit, 3));
        await Assert.ThrowsAsync<InvalidDataException>(async () =>
            await lease.ReadAsync(hit with { Frame = hit.Frame with { Offset = hit.Frame.Offset + 1 } }, 3));
        await Assert.ThrowsAsync<ObjectDisposedException>(async () => await lease.ReadAsync(hit, 3));
        using var retained = await view.OpenPackAsync(pack.PackId);
        string previous = PathOf(pack);
        File.Move(previous, previous + ".saved");
        var raw = File.ReadAllBytes(previous + ".saved");
        raw[64] ^= 1;
        File.WriteAllBytes(previous, raw);
        Assert.Equal(new byte[] { 7, 8, 9 }, await retained.ReadAsync(hit, 3));
        await Assert.ThrowsAsync<InvalidDataException>(() => view.OpenPackAsync(pack.PackId));
        await Assert.ThrowsAsync<InvalidDataException>(() => store.Open(Main).VerifyAsync());
        await Assert.ThrowsAsync<PackDescriptorMismatchException>(() => store.PublishAsync(Main, first.Head, [pack]));
    }

    [Fact]
    public async Task ManifestOnlyPublicationRechecksExistingPhysicalDependencies()
    {
        byte[] raw = [12, 24, 36];
        var store = Store();
        var pack = await PackAsync(Sha, raw);
        var parent = (await store.PublishAsync(Main, null, [pack])).Head;
        var (source, _) = await ManifestAsync(raw, Sha);
        Corrupt(PathOf(pack));
        await Assert.ThrowsAsync<PackDescriptorMismatchException>(() => store.PublishAsync(Main, parent, [], [source]));
        Assert.Equal(parent, store.Head(Main));
    }

    [Fact]
    public async Task EquivalentManifestRepresentationsDoNotLoseOtherAdditionsOnRebase()
    {
        var store = Store();
        byte[] raw = [8, 6, 4];
        var initial = await store.PublishAsync(Main, null, [await PackAsync(Sha, raw)]);
        var (first, original) = await ManifestAsync(raw, Sha);
        var (variant, equivalent) = await ManifestAsync(raw, Sha, false);
        Assert.Equal(original.ManifestId, equivalent.ManifestId);
        Assert.NotEqual(original.PhysicalLength, equivalent.PhysicalLength);
        var winner = await store.PublishAsync(Main, initial.Head, [], [first]);
        var pack = await PackAsync(Blake, [2]);
        var rebased = await store.PublishAsync(Main, initial.Head, [pack], [variant], maxAttempts: 2);
        Assert.Equal(1, rebased.Rebases);
        var view = store.Open(Main);
        Assert.Equal(winner.Head.Id, view.Generation.Parent);
        Assert.Equal(pack, view.Root.Find(pack.PackId));
        Assert.Equal(original.PhysicalLength, Assert.Single(view.Root.Manifests).Bytes);
        await view.VerifyAsync();
    }

    public void Dispose() => Directory.Delete(_dir, recursive: true);
}
