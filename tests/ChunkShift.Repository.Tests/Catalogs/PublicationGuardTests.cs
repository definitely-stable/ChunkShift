using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed partial class PublicationTests
{
    [Theory]
    [InlineData(".gen")]
    [InlineData(".root")]
    [InlineData(".gic")]
    [InlineData(".gix")]
    public async Task ScrubReopensThePinnedGenerationEvenAfterSuccessfulLookups(string extension)
    {
        var store = Store();
        var head = (await store.PublishAsync(Main, null, [await PackAsync(Sha, [5])])).Head;
        var view = store.Open(Main);
        Assert.Single(view.Locate(Key([5])));
        var path = Assert.Single(Directory.GetFiles(_dir, "*" + extension, SearchOption.AllDirectories));
        // Rebuild creates a fresh projection. Take care not to verify that
        // working replacement when asked to scrub the old reader's pin.
        var next = await store.RebuildAsync(Main, head);
        Corrupt(path);
        await Assert.ThrowsAsync<InvalidDataException>(() => view.VerifyAsync());
        if (extension != ".root") await store.Open(next.Head).VerifyAsync();
        Assert.Equal(next.Head, store.Head(Main));
    }

    [Fact]
    public async Task RecomputedMetadataDigestsCannotTurnAWrongKeyIntoVerifiedPackContent()
    {
        var pack = await PackAsync(Sha, [1]);
        var store = Store();
        var parent = (await store.PublishAsync(Main, null, [pack])).Head;
        var view = store.Open(parent);
        var hit = Assert.Single(view.Locate(Key([1])));
        var files = new PublicationFiles(_dir, Policy, null);
        var space = view.Generation.IndexSpace;
        var index = files.Index(space);
        var wrong = Key([2]);
        var segment = IndexSegment.Create([new(pack.PackId, hit.Frame with { Key = wrong })],
            new Dictionary<PackId, PackDescriptor> { [pack.PackId] = pack }, Policy.Index);
        index.Put(segment);
        var catalog = IndexCatalog.Create([new(1, segment.Descriptor)], null, Policy.Index);
        index.Put(catalog);
        var image = CatalogGeneration.Encode(parent, view.Root.Id, space, catalog.Id);
        var orphan = new GenerationId(IndexWire.Hash(image.AsSpan(^IndexWire.Footer)));
        File.WriteAllBytes(files.GenerationPath(orphan), image);
        var candidate = store.Resolve(orphan);
        var other = store.Open(candidate);
        // Same counts, ordinals, physical coverage and valid envelopes. Only
        // a comparison with the pack can detect this logically false mapping.
        other.ValidateIndex(default);
        await Assert.ThrowsAsync<InvalidDataException>(() => other.ReadAsync(wrong, 1));
        await Assert.ThrowsAsync<InvalidDataException>(() => other.VerifyAsync());
        Assert.Equal(PublicationStatus.Unknown, store.Reconcile(Main, candidate));
        Assert.Equal(parent, store.Head(Main));
        await view.VerifyAsync();
    }

    [Fact]
    public async Task CompactReusesDisjointStableRangesAndDoesNotAdvanceOnReplay()
    {
        var store = Store();
        var first = await store.PublishAsync(Main, null, [await PackAsync(Sha, [1])]);
        var view = store.Open(first.Head);
        var index = new PublicationFiles(_dir, Policy, null).Index(view.Generation.IndexSpace);
        var stable = Assert.Single(index.OpenCatalog(view.Generation.Catalog).Entries.ToArray());
        var delta = await store.PublishAsync(Main, first.Head, [await PackAsync(Blake, [2])]);
        var merged = await store.CompactAsync(Main, delta.Head);
        var latest = store.Open(merged.Head);
        var slots = index.OpenCatalog(latest.Generation.Catalog).Entries.ToArray();
        Assert.Equal(2, slots.Length);
        Assert.Contains(stable, slots);
        Assert.All(slots, slot => Assert.True(slot.Level > 0));
        Assert.Equal(new PublicationResult(merged.Head, false, 0), await store.CompactAsync(Main, merged.Head));
        await latest.VerifyAsync();
    }

    [Fact]
    public async Task AggregateLimitsApplyBeforeAccessingAnyNewPack()
    {
        var first = await PackAsync(Sha, [1]);
        var second = await PackAsync(Blake, [2]);
        var parent = (await Store().PublishAsync(Main, null, [first])).Head;
        File.Delete(PathOf(second));
        RepositoryLimits[] budgets =
        [
            Policy with { Index = Policy.Index with { MaxPhysicalBytes = first.PhysicalBytes + second.PhysicalBytes - 1 } },
            Policy with { Index = Policy.Index with { MaxLocations = 1 } },
            Policy with { Index = Policy.Index with { MaxPacks = 1 } },
            Policy with { MaxRootBytes = 96 + 2 * 80 - 1 }
        ];
        foreach (var limits in budgets)
        {
            var store = Store(limits: limits);
            await Assert.ThrowsAsync<IndexLimitException>(() => store.PublishAsync(Main, parent, [second]));
            Assert.Equal(parent, store.Head(Main));
            await store.Open(Main).VerifyAsync();
        }
    }

    [Fact]
    public async Task EmptyContentManifestAndEmptyPackSetHaveARebuildableRoot()
    {
        var (path, info) = await ManifestAsync([], Sha);
        var store = Store();
        var empty = await store.PublishAsync(Main, null, [], [path]);
        var rebuilt = await store.RebuildAsync(Main, empty.Head);
        var view = store.Open(Main);
        Assert.Empty(view.Root.Packs);
        Assert.Equal(info.ManifestId, Assert.Single(view.Root.Manifests).Id);
        Assert.Equal(store.Open(empty.Head).Root.Id, view.Root.Id);
        Assert.Equal(rebuilt.Head, view.Generation.Head);
        await view.VerifyAsync();
    }

    [Fact]
    public async Task UnrelatedOrTooOldBasesCannotBeAssumedToBeAncestors()
    {
        var store = Store(limits: Policy with { MaxHistory = 2 });
        var root = (await store.PublishAsync(Main, null, [])).Head;
        var a = (await store.PublishAsync(Main, root, [await PackAsync(Sha, [1])])).Head;
        var b = (await store.PublishAsync(Main, a, [await PackAsync(Sha, [2])])).Head;
        var other = (await store.PublishAsync("other", null, [])).Head;
        Assert.Equal(PublicationStatus.Historical, store.Reconcile(Main, a));
        Assert.Equal(PublicationStatus.Unknown, store.Reconcile(Main, root));
        Assert.Equal(PublicationStatus.Unknown, store.Reconcile("other", root));
        await Assert.ThrowsAsync<PublicationConflictException>(() => store.PublishAsync(Main, root, []));
        await Assert.ThrowsAsync<PublicationConflictException>(() => store.RebuildAsync("other", root));
        Assert.Equal(b, store.Head(Main));
        Assert.Equal(other, store.Head("other"));
    }
}
