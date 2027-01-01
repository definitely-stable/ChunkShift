using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed class TraversalMembershipTests : IDisposable
{
    private readonly string _directory = Directory.CreateTempSubdirectory("membership-").FullName;

    [Theory]
    [InlineData(0, false)]
    [InlineData(0, true)]
    [InlineData(1, false)]
    [InlineData(1, true)]
    public void FullTraversalChecksTheCompleteDescriptorOnEverySegment(int changed, bool mismatch)
    {
        var files = new PublicationFiles(_directory, new(), null);
        var space = Key([42]).ChunkId.Value;
        var store = files.Index(space, create: true);
        var members = new[]
        {
            new PackDescriptor(Id, default, Sha, PackLayout.Measure(2, 2).PhysicalBytes, 2),
            new PackDescriptor(new(Key([99]).ChunkId.Value), default, Sha, PackLayout.Measure(2, 2).PhysicalBytes, 2)
        };
        var slots = new SegmentSlot[4];
        var keys = Enumerable.Range(0, slots.Length).Select(i => Key([(byte)i])).ToArray();
        Array.Sort(keys, IndexOrder.Compare);
        for (int i = 0; i < slots.Length; ++i)
        {
            var pack = members[i % 2];
            if (mismatch && i == 2 + changed)
                pack = pack with { PackDigest = new(space) };
            int n = i / 2;
            var frame = new PackLocation(keys[i], n, 64 + n, 1, 1, 0, PackEncoding.Raw);
            var descriptors = new Dictionary<PackId, PackDescriptor> { [pack.PackId] = pack };
            var segment = IndexSegment.Create([new(pack.PackId, frame)], descriptors, store.Limits);
            store.Put(segment);
            slots[i] = new(1, segment.Descriptor);
        }
        var catalog = IndexCatalog.Create(slots, null, store.Limits);
        store.Put(catalog);
        var root = RepositoryRoot.Create(members, [], files.Limits, default);
        files.Put(files.RootPath(root.Id), root.WriteTo, PublicationPoint.RootInstalled, default);
        var bytes = CatalogGeneration.Encode(null, root.Id, space, catalog.Id);
        var id = new GenerationId(IndexWire.Hash(bytes.AsSpan(^IndexWire.Footer)));
        using var image = new MemoryStream(bytes, writable: false);
        using var view = new RepositoryReadView(files, CatalogGeneration.Open(image, id), default);
        for (int attempt = 0; attempt < 2; ++attempt)
        {
            var seen = new List<IndexHit>();
            if (mismatch)
                Assert.Throws<InvalidDataException>(() => view.VisitAll(seen.Add, default));
            else
                view.VisitAll(seen.Add, default);
            Assert.Equal(mismatch ? 2 + changed : slots.Length, seen.Count);
            for (int i = 0; i < seen.Count; ++i)
                Assert.Equal(members[i % 2], seen[i].Pack);
        }
    }

    public void Dispose() => Directory.Delete(_directory, recursive: true);
}
