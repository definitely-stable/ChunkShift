using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed partial class PublicationTests
{
    [Theory]
    [InlineData("missing")]
    [InlineData("body")]
    [InlineData("footer")]
    [InlineData("resealed")]
    [InlineData("truncated")]
    public async Task WarmAppendRechecksEvenADisjointInheritedSegment(string fault)
    {
        Action? inject = null;
        var store = Store(point =>
        {
            if (point == PublicationPoint.RefStaged) inject?.Invoke();
        });
        var pack = await PackAsync(Sha, [1]);
        var first = await store.PublishAsync(Main, null, [pack]);
        var path = Assert.Single(Directory.GetFiles(_dir, "*.gix", SearchOption.AllDirectories));
        var original = File.ReadAllBytes(path);
        var time = File.GetLastWriteTimeUtc(path);
        var added = await PackAsync(Blake, [2]);
        inject = () =>
        {
            if (fault == "missing")
            {
                File.Delete(path);
                return;
            }
            byte[] data = (byte[])original.Clone();
            if (fault == "truncated") data = data[..^1];
            else if (fault == "footer") data[^1] ^= 1;
            else
            {
                data[64] ^= 1;
                if (fault == "resealed") IndexWire.Seal(data);
            }
            File.WriteAllBytes(path, data);
            File.SetLastWriteTimeUtc(path, time);
        };
        var error = await Record.ExceptionAsync(() => store.PublishAsync(Main, first.Head, [added]));
        Assert.True(error is InvalidDataException or FileNotFoundException);
        Assert.Equal(first.Head, store.Head(Main));
        inject = null;
        File.WriteAllBytes(path, original);
        var accepted = await store.PublishAsync(Main, first.Head, [added]);
        Assert.Equal(1, accepted.InheritedLocations);
        await store.Open(Main).VerifyAsync();
    }

    [Fact]
    public async Task OnlyAnAcknowledgedExactParentCanContributeCoverage()
    {
        bool fail = false;
        var store = Store(point =>
        {
            if (fail && point == PublicationPoint.RefSynced) throw new IOException("lost acknowledgement");
        });
        var first = await store.PublishAsync(Main, null, [await PackAsync(Sha, [1])]);
        fail = true;
        var second = await PackAsync(Blake, [2]);
        var lost = await Assert.ThrowsAsync<PublicationUnknownException>(() =>
            store.PublishAsync(Main, first.Head, [second]));
        fail = false;
        Assert.Equal(PublicationStatus.Current, store.Reconcile(Main, lost.Candidate));
        var confirmed = await store.PublishAsync(Main, lost.Candidate, [second]);
        Assert.False(confirmed.Changed);
        Assert.Equal(0, confirmed.InheritedLocations);
        var replay = await store.PublishAsync(Main, confirmed.Head, []);
        Assert.Equal(2, replay.InheritedLocations);
        var other = Store();
        await other.Open(Main).VerifyAsync();
        var external = await other.PublishAsync(Main, confirmed.Head, [await PackAsync(Sha, [3])]);
        Assert.Equal(0, external.InheritedLocations);
        var rebased = await store.PublishAsync(Main, replay.Head, [second], maxAttempts: 2);
        Assert.Equal(1, rebased.Rebases);
        Assert.Equal(external.Head, rebased.Head);
        Assert.Equal(0, rebased.InheritedLocations);
        await store.Open(Main).VerifyAsync();
    }

    [Fact]
    public async Task AutomaticCompactionInvalidatesTheSuffixAndTheNextAppendCanReuseIt()
    {
        var store = Store();
        var first = await store.PublishAsync(Main, null, [await PackAsync(Sha, [0])]);
        var second = await store.PublishAsync(Main, first.Head, [await PackAsync(Blake, [1])]);
        var third = await store.PublishAsync(Main, second.Head, [await PackAsync(Sha, [2])]);
        Assert.Equal(2, third.InheritedLocations);
        // Policy.MaxDeltas is two. This write must first replace the L0 set.
        var rotated = await store.PublishAsync(Main, third.Head, [await PackAsync(Sha, [3])]);
        Assert.Equal(0, rotated.InheritedLocations);
        var last = await store.PublishAsync(Main, rotated.Head, [await PackAsync(Sha, [4])]);
        Assert.Equal(4, last.InheritedLocations);
        var rebuilt = await store.RebuildAsync(Main, last.Head);
        Assert.Equal(0, rebuilt.InheritedLocations);
        Assert.Equal(5, (await store.PublishAsync(Main, rebuilt.Head, [await PackAsync(Sha, [5])])).InheritedLocations);
        await store.Open(Main).VerifyAsync();
    }

    [Theory]
    [InlineData(4096, 1)]
    [InlineData(4097, 0)]
    public async Task ReuseIsBoundedByPhysicalDeltaSize(int locations, int inherited)
    {
        var store = Store(limits: new());
        var first = await store.PublishAsync(Main, null, [await PackAsync(Sha, [1])]);
        var delta = await PackAsync(Sha, Enumerable.Range(0, locations).Select(BitConverter.GetBytes).ToArray());
        var next = await store.PublishAsync(Main, first.Head, [delta]);
        Assert.Equal(inherited, next.InheritedLocations);
        var view = store.Open(Main);
        Assert.Equal(locations + 1, view.Root.Locations);
        await view.VerifyAsync();
    }

    [Fact]
    public async Task MultiSlotAppendAndManifestOnlyUpdatesMatchFullAdmission()
    {
        var policy = Policy with { Index = Policy.Index with { MaxSegmentLocations = 2, MaxDeltas = 6 } };
        var warm = Store(limits: policy);
        var cold = policy with { MaxAdmissionMapBytes = 0 };
        var a = await PackAsync(Sha, [1], [2], [3], [4], [5], [6]);
        var b = await PackAsync(Sha, [4], [1], [7]);
        var c = await PackAsync(Blake, [1], [2]);
        var (manifest, _) = await ManifestAsync([4], Sha);
        var basis = (await warm.PublishAsync(Main, null, [a])).Head;
        var control = (await Store(limits: cold).PublishAsync("control", null, [a])).Head;
        var updated = await warm.PublishAsync(Main, basis, [c, a, b]);
        var expected = await Store(limits: cold).PublishAsync("control", control, [b, c]);
        Assert.Equal(6, updated.InheritedLocations);
        Assert.Equal(0, expected.InheritedLocations);
        var last = await warm.PublishAsync(Main, updated.Head, [], [manifest]);
        await Store(limits: cold).PublishAsync("control", expected.Head, [], [manifest]);
        Assert.Equal(11, last.InheritedLocations);
        var current = warm.Open(Main);
        var reference = Store(limits: cold).Open("control");
        Assert.Equal(reference.Generation.Catalog, current.Generation.Catalog);
        Assert.Equal(reference.Root.Id, current.Root.Id);
        Assert.Equal(2, current.Locate(Key([4])).Length);
        await current.VerifyAsync();
    }

    [Fact]
    public async Task CumulativeDecodedLimitFollowsTheLastAcceptedGeneration()
    {
        var store = Store(limits: Policy with { Index = Policy.Index with { MaxDecodedBytes = 4 } });
        var first = await store.PublishAsync(Main, null, [await PackAsync(Sha, [1, 2])]);
        var second = await store.PublishAsync(Main, first.Head, [await PackAsync(Blake, [3, 4])]);
        Assert.Equal(1, second.InheritedLocations);
        var next = await PackAsync(Sha, [5]);
        await Assert.ThrowsAsync<IndexLimitException>(() => store.PublishAsync(Main, second.Head, [next]));
        Assert.Equal(second.Head, store.Head(Main));
        await store.Open(Main).VerifyAsync();
    }

    [Theory]
    [InlineData("copies")]
    [InlineData("segment-packs")]
    [InlineData("segment-locations")]
    [InlineData("segment-bytes")]
    [InlineData("decoded")]
    public async Task ALocallyValidDeltaCannotExceedTheCombinedLimits(string budget)
    {
        var index = budget switch
        {
            "copies" => Policy.Index with { MaxCopiesPerKey = 1 },
            "segment-packs" => Policy.Index with { MaxSegmentPacks = 1 },
            "segment-locations" => Policy.Index with { MaxSegmentLocations = 1 },
            "segment-bytes" => Policy.Index with { MaxSegmentBytes = (int)IndexWire.SegmentBytes(1, 0, 1) },
            _ => Policy.Index with { MaxDecodedBytes = 1 }
        };
        var limits = Policy with { Index = index };
        var store = Store(limits: limits);
        var first = await store.PublishAsync(Main, null, [await PackAsync(Sha, [42])]);
        var added = await PackAsync(Sha, [42]);
        await Assert.ThrowsAsync<IndexLimitException>(() => store.PublishAsync(Main, first.Head, [added]));
        await Assert.ThrowsAsync<IndexLimitException>(() => Store(limits: limits).PublishAsync(Main, first.Head, [added]));
        Assert.Equal(first.Head, store.Head(Main));
        await store.Open(Main).VerifyAsync();
    }

    [Fact]
    public async Task MatchingEveryDeltaKeyCatchesALengthConflictAwayFromSegmentStarts()
    {
        var store = Store();
        var samples = Enumerable.Range(1, 8).Select(i => new byte[] { (byte)i })
            .OrderBy(x => Key(x).ChunkId.Value.ToHexLower(), StringComparer.Ordinal).ToArray();
        var a = await PackAsync(Sha, samples[0], samples[^1]);
        var head = (await store.PublishAsync(Main, null, [a])).Head;
        var parent = store.Open(head);
        var files = new PublicationFiles(_dir, Policy, null);
        var index = files.Index(parent.Generation.IndexSpace);
        var prior = index.OpenCatalog(parent.Generation.Catalog);
        var receipt = RepositoryStore.AdmittedParent.Bind(store, parent.Generation, parent.Root, prior);
        Assert.NotNull(receipt);
        var b = await PackAsync(Sha, samples[1], [1, 2]);
        var current = store.Open((await store.PublishAsync(Main, head, [b])).Head);
        var first = Assert.Single(current.Locate(Key(samples[1]))).Frame;
        var last = Assert.Single(current.Locate(Key([1, 2]))).Frame;
        var forged = IndexSegment.Create([new(b.PackId, first), new(b.PackId, last with { Key = Key(samples[^1]) })],
            new Dictionary<PackId, PackDescriptor> { [b.PackId] = b }, Policy.Index);
        index.Put(forged);
        var catalog = IndexCatalog.Create([new(0, forged.Descriptor), .. prior.Entries], prior.Id, Policy.Index);
        index.Put(catalog);
        var candidate = new RepositoryReadView(files, current.Generation with { Catalog = catalog.Id }, default);
        Assert.Throws<InvalidDataException>(() =>
            candidate.ValidateIndex(default, receipt));
        Assert.Throws<InvalidDataException>(() => candidate.ValidateIndex(default));
    }
}
