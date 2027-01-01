using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed partial class PublicationTests
{
    private async Task<PackIngestResult> IngestAsync(HashSuiteId suite, int level, params byte[][] items)
    {
        using var session = new PackIngest(_dir, new() { CompressionLevel = level });
        foreach (byte[] bytes in items) await session.AppendAsync(bytes, Key(bytes, suite));
        return await session.CompleteAsync();
    }

    [Theory]
    [InlineData(2, false)]
    [InlineData(4, true)]
    public async Task IngestIndependentWritersConvergeAfterStaging(int writers, bool blake)
    {
        var suite = blake ? Blake : Sha;
        var payload = new byte[1024];
        var batches = new PackIngestResult[writers];
        for (int i = 0; i < writers; ++i)
            batches[i] = await IngestAsync(suite, i == 0 ? 0 : 3, [], payload, [1], payload);
        Assert.Equal(writers, batches.Select(x => Assert.Single(x.Packs).PackId).Distinct().Count());

        var gates = batches.Skip(1).Select(_ => new PauseOnce(PublicationPoint.RefStaged)).ToArray();
        var pending = gates.Select((gate, i) => Task.Run(() =>
            Store(gate.Checkpoint).PublishIngestAsync(Main, null, batches[i + 1], maxAttempts: 2))).ToArray();
        PublicationResult winner;
        try
        {
            await Task.WhenAll(gates.Select(gate => gate.WaitAsync()));
            winner = await Store().PublishIngestAsync(Main, null, batches[0], maxAttempts: 1);
        }
        finally
        {
            foreach (var gate in gates) gate.Resume();
            try { await Task.WhenAll(pending); }
            finally { foreach (var gate in gates) gate.Dispose(); }
        }

        Assert.True(winner.Changed);
        Assert.All(await Task.WhenAll(pending), result =>
        {
            Assert.False(result.Changed);
            Assert.Equal(1, result.Rebases);
            Assert.Equal(winner.Head, result.Head);
        });
        using var view = Store().Open(Main);
        await view.VerifyAsync();
        Assert.Equal(1, view.Generation.Head.Sequence);
        Assert.Equal(Assert.Single(batches[0].Packs), Assert.Single(view.Root.Packs));
        Assert.Equal(3, view.Root.Locations);
        Assert.Empty(await view.ReadAsync(Key([], suite), 0));
        Assert.Equal(payload, await view.ReadAsync(Key(payload, suite), payload.Length));
        Assert.Equal(writers, Directory.GetFiles(_dir, "*.pack").Length);
        Assert.Empty(Directory.GetFiles(_dir, "*.tmp", SearchOption.AllDirectories));
    }

    [Fact]
    public async Task IngestReplansMixedPackAgainstTheWinningHeadAndPreservesManifests()
    {
        byte[] retained = [0], common = [1], outside = new byte[512], winnerOnly = [2];
        var store = Store();
        var first = await store.PublishIngestAsync(Main, null, await IngestAsync(Sha, 0, retained));
        var input = await IngestAsync(Sha, 3, common, retained, outside, outside);
        var original = Assert.Single(input.Packs);
        var encoded = Assert.Single(input.Locations, x => x.Frame.Key == Key(outside)).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, encoded.Encoding);
        var csm1 = await ManifestAsync(common, Sha);
        var csm2 = await ManifestAsync(outside, Sha);
        var csm3 = await ManifestAsync(winnerOnly, Sha, bidx: false);
        var originals = new[] { csm1, csm2, csm3 }.ToDictionary(x => x.Info.ManifestId,
            x => (x.Info, Bytes: File.ReadAllBytes(x.File)));
        async Task CheckManifestsAsync(RepositoryReadView selected)
        {
            Assert.Equal(originals.Count, selected.Root.Manifests.Count);
            for (int i = 0; i < selected.Root.Manifests.Count; ++i)
            {
                var expected = originals[selected.Root.Manifests[i].Id];
                using var file = await selected.OpenManifestAsync(i);
                var actual = await ChunkManifest.VerifyManifestAsync(file);
                Assert.True(actual.IsValid);
                Assert.Equal(expected.Info.ProfileId, actual.Manifest.ProfileId);
                Assert.Equal(expected.Info.ProfileFingerprint, actual.Manifest.ProfileFingerprint);
                Assert.Equal(expected.Info.ManifestId, actual.Manifest.ManifestId);
                Assert.Equal(expected.Info.FileDigest, actual.Manifest.FileDigest);
                Assert.Equal(expected.Bytes.Length, file.Length);
                file.Position = 0;
                var bytes = new byte[expected.Bytes.Length];
                await file.ReadExactlyAsync(bytes);
                Assert.Equal(expected.Bytes, bytes);
            }
        }

        int copied = 0;
        using var gate = new PauseOnce(PublicationPoint.RefStaged);
        var loser = Store(point =>
        {
            if (point == PublicationPoint.FrameCopied) ++copied;
            gate.Checkpoint(point);
        });
        var pending = Task.Run(() => loser.PublishIngestAsync(Main, first.Head, input, [csm1.File, csm2.File], 2));
        PublicationResult winner;
        try
        {
            await gate.WaitAsync();
            // The rebase must consume the sealed manifests, even when the
            // common frame disappears from the filtered copy on retry.
            File.Delete(csm1.File);
            File.Delete(csm2.File);
            winner = await store.PublishIngestAsync(Main, first.Head,
                await IngestAsync(Sha, 0, common, winnerOnly), [csm3.File], 1);
        }
        finally { gate.Resume(); }
        var result = await pending;
        Assert.Equal(1, result.Rebases);
        Assert.Equal(3, copied); // common + outside on the stale head, then outside alone
        Assert.Equal(3, result.Head.Sequence);
        using (var view = Store().Open(Main))
        {
            Assert.Equal(winner.Head.Id, view.Generation.Parent);
            Assert.Equal(3, view.Root.Packs.Count);
            Assert.Null(view.Root.Find(original.PackId));
            await CheckManifestsAsync(view);
            foreach (var bytes in new[] { retained, common, outside, winnerOnly })
            {
                Assert.Single(view.Locate(Key(bytes)));
                Assert.Equal(bytes, await view.ReadAsync(Key(bytes), bytes.Length));
            }
            var hit = Assert.Single(view.Locate(Key(outside)));
            Assert.Equal(1, hit.Pack.FrameCount);
            Assert.Equal(encoded with { Ordinal = 0, Offset = PackLayout.HeaderBytes }, hit.Frame);
            Assert.Equal(File.ReadAllBytes(PathOf(original)).AsSpan((int)encoded.Offset, encoded.StoredLength).ToArray(),
                File.ReadAllBytes(PathOf(hit.Pack)).AsSpan((int)hit.Frame.Offset, hit.Frame.StoredLength).ToArray());
            await view.VerifyAsync();
        }

        Assert.False((await Store().PublishIngestAsync(Main, result.Head, input)).Changed);
        foreach (var index in Directory.GetDirectories(_dir, "idx-*")) Directory.Delete(index, recursive: true);
        var rebuilt = await Store().RebuildAsync(Main, result.Head);
        using var restored = Store().Open(rebuilt.Head);
        await restored.VerifyAsync();
        Assert.Equal(4, restored.Root.Locations);
        await CheckManifestsAsync(restored);
        Assert.Null(restored.Root.Find(original.PackId));
    }

    [Fact]
    public async Task IngestReconsidersAnInitiallyReusedKeyAfterManifestOnlyCollection()
    {
        Directory.Delete(_dir);
        PublicationFiles.CreateCollectible(_dir, TimeSpan.Zero);
        var control = Store();
        using var session = control.BeginWriter(Main);
        var keep = await IngestAsync(Sha, 0, [0]);
        var old = await IngestAsync(Sha, 0, [1]);
        var csm = await ManifestAsync([0], Sha);
        var basis = (await control.PublishAsync(Main, null, [.. keep.Packs, .. old.Packs], [csm.File])).Head;
        var input = await IngestAsync(Sha, 0, [1], [2]);
        using var gate = new PauseOnce(PublicationPoint.RefStaged);
        var pending = Task.Run(() => Store(gate.Checkpoint).PublishIngestAsync(Main, basis, input, maxAttempts: 2));
        CollectionResult winner;
        try
        {
            await gate.WaitAsync();
            winner = await control.RepackAsync(Main, basis, manifestsOnly: true, runKeys: 1);
            using var swept = control.Open(winner.Head);
            Assert.Empty(swept.Locate(Key([1])));
        }
        finally { gate.Resume(); }
        var result = await pending;
        Assert.Equal(1, result.Rebases);
        using var view = control.Open(Main);
        await view.VerifyAsync();
        Assert.Equal(winner.Head.Id, view.Generation.Parent);
        Assert.Equal(3, view.Root.Locations);
        Assert.Equal(2, view.Root.Packs.Count);
        Assert.Null(view.Root.Find(Assert.Single(old.Packs).PackId));
        Assert.Equal(Assert.Single(input.Packs), Assert.Single(view.Locate(Key([1]))).Pack);
        Assert.Equal(Assert.Single(input.Packs), Assert.Single(view.Locate(Key([2]))).Pack);
    }

    [Fact]
    public async Task IngestPreservesExplicitAlternatesAndAcceptsManifestOnlyChanges()
    {
        var store = Store();
        byte[] data = new byte[512];
        var raw = await IngestAsync(Sha, 0, data);
        var alternate = await IngestAsync(Sha, 3, data);
        var first = await store.PublishAsync(Main, null, [.. raw.Packs, .. alternate.Packs]);
        var repeated = await IngestAsync(Sha, 0, data);
        var csm = await ManifestAsync(data, Sha);
        var second = await store.PublishIngestAsync(Main, first.Head, repeated, [csm.File]);
        Assert.True(second.Changed);
        Assert.False((await store.PublishIngestAsync(Main, second.Head, repeated, [csm.File])).Changed);
        Assert.False((await store.PublishIngestAsync(Main, second.Head, raw)).Changed);
        Assert.False((await store.PublishIngestAsync(Main, second.Head, alternate)).Changed);

        using var session = new PackIngest(_dir, new());
        await session.AppendAsync(data, Key(data));
        await session.AppendAsync(data, Key(data, Blake));
        var mixed = await session.CompleteAsync();
        Assert.Equal(2, mixed.Packs.Count);
        var third = await store.PublishIngestAsync(Main, second.Head, mixed);
        using var view = store.Open(third.Head);
        await view.VerifyAsync();
        Assert.Equal(3, view.Root.Packs.Count);
        Assert.Equal(2, view.Locate(Key(data)).Length);
        Assert.Equal(Assert.Single(mixed.Packs, p => p.HashSuite == Blake), Assert.Single(view.Locate(Key(data, Blake))).Pack);
        Assert.Single(view.Root.Manifests);
        Assert.Null(view.Root.Find(Assert.Single(repeated.Packs).PackId));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task IngestRejectsCorruptDuplicatesOnEitherSide(bool incoming)
    {
        var control = Store();
        var prior = await IngestAsync(Sha, 0, [1]);
        var first = await control.PublishIngestAsync(Main, null, prior);
        var duplicate = await IngestAsync(Sha, 0, [1]);
        var path = PathOf(Assert.Single((incoming ? duplicate : prior).Packs));
        var bytes = File.ReadAllBytes(path);
        bytes[PackLayout.HeaderBytes] ^= 1;
        File.WriteAllBytes(path, bytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => control.PublishIngestAsync(Main, first.Head, duplicate));
        Assert.Equal(first.Head, control.Head(Main));
        Assert.Empty(Directory.GetFiles(_dir, "*.tmp", SearchOption.AllDirectories));
    }

    [Fact]
    public async Task IngestRechecksReusedOwnersInsideAdmissionEvenWithoutAManifest()
    {
        var prior = await IngestAsync(Sha, 0, [1]);
        var first = await Store().PublishIngestAsync(Main, null, prior);
        var input = await IngestAsync(Sha, 0, [1], [2]);
        var path = PathOf(Assert.Single(prior.Packs));
        var store = Store(point =>
        {
            if (point == PublicationPoint.RefStaged) Corrupt(path);
        });
        await Assert.ThrowsAsync<PackDescriptorMismatchException>(() =>
            store.PublishIngestAsync(Main, first.Head, input));
        Assert.Equal(first.Head, store.Head(Main));
        Assert.Empty(Directory.GetFiles(_dir, "*.tmp", SearchOption.AllDirectories));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task IngestRejectsBothFalseHitsAndFalseMissesFromARehashedIndex(bool falseHit)
    {
        var store = Store();
        var pack = await PackAsync(Sha, [1]);
        var parent = (await store.PublishAsync(Main, null, [pack])).Head;
        using var view = store.Open(parent);
        var hit = Assert.Single(view.Locate(Key([1])));
        var files = new PublicationFiles(_dir, Policy, null);
        var space = view.Generation.IndexSpace;
        var index = files.Index(space);
        var segment = IndexSegment.Create([new(pack.PackId, hit.Frame with { Key = Key([2]) })],
            new Dictionary<PackId, PackDescriptor> { [pack.PackId] = pack }, Policy.Index);
        index.Put(segment);
        var catalog = IndexCatalog.Create([new(1, segment.Descriptor)], null, Policy.Index);
        index.Put(catalog);
        var image = CatalogGeneration.Encode(parent, view.Root.Id, space, catalog.Id);
        var id = new GenerationId(IndexWire.Hash(image.AsSpan(^IndexWire.Footer)));
        File.WriteAllBytes(files.GenerationPath(id), image);
        var forged = store.Resolve(id);
        File.WriteAllBytes(RefPath, CatalogGeneration.EncodeRef(Main, forged));
        using var bad = store.Open(Main);
        bad.ValidateIndex(default);
        var batch = await IngestAsync(Sha, 0, falseHit ? [2] : [1]);
        await Assert.ThrowsAsync<InvalidDataException>(() => store.PublishIngestAsync(Main, forged, batch));
        var empty = await IngestAsync(Sha, 0);
        var csm = await ManifestAsync([2], Sha);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            store.PublishIngestAsync(Main, forged, empty, [csm.File]));
        Assert.Equal(forged, store.Head(Main));
        await view.VerifyAsync();
    }

    [Fact]
    public async Task IngestRechecksFilteredSourcesAfterLosingTheFirstSwap()
    {
        var control = Store();
        var basis = (await control.PublishIngestAsync(Main, null, await IngestAsync(Sha, 0, [0]))).Head;
        var mixed = await IngestAsync(Sha, 0, [0], [1]);
        using var gate = new PauseOnce(PublicationPoint.RefStaged);
        var pending = Task.Run(() => Store(gate.Checkpoint).PublishIngestAsync(Main, basis, mixed));
        PublicationResult winner;
        try
        {
            await gate.WaitAsync();
            winner = await control.PublishIngestAsync(Main, basis, await IngestAsync(Sha, 0, [1]));
            // The first attempt already copied [1]. On the new head both
            // keys are present. Neither fact excuses rechecking this input.
            Corrupt(PathOf(Assert.Single(mixed.Packs)));
        }
        finally { gate.Resume(); }
        await Assert.ThrowsAsync<InvalidDataException>(() => pending);
        Assert.Equal(winner.Head, control.Head(Main));
        using var current = control.Open(Main);
        await current.VerifyAsync();
    }

    [Fact]
    public async Task IngestMapsBothSidesOfABatchBoundaryBackToPhysicalOrder()
    {
        static byte[] Data(int n) => [(byte)n, (byte)(n >> 8)];
        var store = Store(limits: new());
        var first = await PackAsync(Sha, Data(0), Data(1024));
        var last = await PackAsync(Sha, Data(1023), Data(1026));
        var parent = (await store.PublishAsync(Main, null, [first, last])).Head;
        var batch = await IngestAsync(Sha, 0, Enumerable.Range(0, 1027).Select(Data).ToArray());
        var result = await store.PublishIngestAsync(Main, parent, batch);
        using var view = store.Open(result.Head);
        await view.VerifyAsync();
        Assert.Equal(1027, view.Root.Locations);
        var replacement = Assert.Single(view.Root.Packs, p => p != first && p != last);
        Assert.Equal(1023, replacement.FrameCount);
        for (int i = 0, next = 0; i < 1027; ++i)
        {
            var hit = Assert.Single(view.Locate(Key(Data(i))));
            if (i is 0 or 1024) Assert.Equal(first, hit.Pack);
            else if (i is 1023 or 1026) Assert.Equal(last, hit.Pack);
            else
            {
                Assert.Equal(replacement, hit.Pack);
                Assert.Equal(next++, hit.Frame.Ordinal);
            }
        }
    }

    private sealed class MiscountedPacks(int count, PackDescriptor[] packs) : IReadOnlyList<PackDescriptor>
    {
        public int Count => count;
        public PackDescriptor this[int i] => packs[i];
        public IEnumerator<PackDescriptor> GetEnumerator() => ((IEnumerable<PackDescriptor>)packs).GetEnumerator();
        System.Collections.IEnumerator System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    [Fact]
    public async Task IngestRequiresTheEnumerationToMatchTheBoundedCount()
    {
        var store = Store();
        var left = await IngestAsync(Sha, 0, [1]);
        var right = await IngestAsync(Sha, 0, [2]);
        PackDescriptor a = Assert.Single(left.Packs), b = Assert.Single(right.Packs);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            store.PublishIngestAsync(Main, null, left with { Packs = new MiscountedPacks(1, [a, b]) },
                budget: new() { MaxPacks = 1 }));
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            store.PublishIngestAsync(Main, null, left with { Packs = new MiscountedPacks(2, [a]) }));
        await Assert.ThrowsAsync<PackLimitException>(() =>
            store.PublishIngestAsync(Main, null, left with { Packs = new MiscountedPacks(-1, [a]) }));
        Assert.Null(store.Head(Main));
    }

    [Fact]
    public async Task IngestRejectsConflictsAndBoundsWorkBeforeFiltering()
    {
        var store = Store();
        var first = await IngestAsync(Sha, 0, [1]);
        var parent = (await store.PublishIngestAsync(Main, null, first)).Head;
        var repeated = await IngestAsync(Sha, 0, [1]);
        var pack = Assert.Single(first.Packs);
        var conflicting = first with { Packs = [pack with { PackDigest = default }] };
        await Assert.ThrowsAsync<InvalidDataException>(() => store.PublishIngestAsync(Main, parent, conflicting));
        var duplicate = first with { Packs = [pack, .. repeated.Packs] };
        await Assert.ThrowsAsync<InvalidDataException>(() => store.PublishIngestAsync(Main, parent, duplicate));
        var mixed = await IngestAsync(Sha, 0, [1], [2]);
        await Assert.ThrowsAsync<PackLimitException>(() =>
            store.PublishIngestAsync(Main, parent, mixed, budget: new() { MaxDecodedBytes = 1 }));
        File.Delete(PathOf(Assert.Single(mixed.Packs)));
        PackSetLimits[] budgets =
        [
            new() { MaxPacks = 0 }, new() { MaxLocations = 1 },
            new() { MaxIndexBytes = 2 * PackLayout.IndexStride - 1 },
            new() { MaxPhysicalBytes = mixed.PhysicalBytes - 1 }
        ];
        foreach (var budget in budgets)
            await Assert.ThrowsAsync<PackLimitException>(() =>
                store.PublishIngestAsync(Main, parent, mixed, budget: budget));
        Assert.Equal(parent, store.Head(Main));
        using var view = store.Open(Main);
        await view.VerifyAsync();
    }

    [Theory]
    [InlineData("FrameCopied")]
    [InlineData("RefStaged")]
    [InlineData("RefSwapped")]
    public async Task IngestCancellationAndLostAcknowledgementPreserveAtomicity(string boundary)
    {
        var prior = await IngestAsync(Sha, 0, [1]);
        var first = await Store().PublishIngestAsync(Main, null, prior);
        var input = await IngestAsync(Sha, 0, [1], [2], [3]);
        var cut = Enum.Parse<PublicationPoint>(boundary);
        using var cancel = new CancellationTokenSource();
        var store = Store(point =>
        {
            if (cut != point) return;
            if (point == PublicationPoint.RefSwapped) throw new IOException("lost acknowledgement");
            cancel.Cancel();
        });
        var pending = store.PublishIngestAsync(Main, first.Head, input, ct: cancel.Token);
        var restarted = Store();
        if (cut == PublicationPoint.RefSwapped)
        {
            var uncertain = await Assert.ThrowsAsync<PublicationUnknownException>(() => pending);
            Assert.Equal(PublicationStatus.Current, restarted.Reconcile(Main, uncertain.Candidate));
            Assert.False((await restarted.PublishIngestAsync(Main, uncertain.Candidate, input)).Changed);
        }
        else
        {
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => pending);
            Assert.Equal(first.Head, restarted.Head(Main));
            using var old = restarted.Open(Main);
            Assert.Empty(old.Locate(Key([2])));
            Assert.True((await restarted.PublishIngestAsync(Main, first.Head, input)).Changed);
        }
        Assert.Empty(Directory.GetFiles(_dir, "*.tmp", SearchOption.AllDirectories));
        using var view = restarted.Open(Main);
        await view.VerifyAsync();
        Assert.Equal(3, view.Root.Locations);
        Assert.Equal(2, view.Root.Packs.Count);
        Assert.Null(view.Root.Find(Assert.Single(input.Packs).PackId));
    }
}
