using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.LocalRanges;

// One true contiguous transfer per extent. A vector never spans two extents.
internal sealed record Extent(FetchRange Range, int[] Pieces)
{
    internal static Extent Partition(FetchRange range)
    {
        List<int> pieces = [];
        long cursor = range.Offset;
        foreach (var frame in range.Frames)
        {
            if (frame.Offset < cursor || frame.StoredLength <= 0 || frame.Encoding != 0)
                throw new InvalidDataException("Expected sorted, disjoint, nonempty Raw frames.");
            if (frame.Offset > cursor) pieces.Add(checked((int)(frame.Offset - cursor))); // Explicit gap buffer.
            pieces.Add(frame.StoredLength);
            cursor = checked(frame.Offset + frame.StoredLength);
        }
        if (pieces.Sum() != range.Length) throw new InvalidDataException("Incomplete extent partition.");
        return new(range, pieces.ToArray());
    }
}

internal sealed record Work(string Name, RangePack Pack, FetchWindow Window, Extent[] Extents, byte[] Expected)
{
    internal int Transfer => Extents.Sum(x => x.Range.Length);
    internal int Selected => Extents.Sum(x => x.Range.Frames.Sum(f => f.StoredLength));
}

internal sealed record Fixture(string Path, byte[] Image, Work[] Cases)
{
    private const int Size = 8192;
    private const int Count = 24;
    private const int Gap = Size / 2;

    internal static async Task<Fixture> Build(string directory)
    {
        var suite = HashSuiteIds.Sha256V1;
        var id = new PackId(Hash256.FromBytes(SHA256.HashData("REPO-REMOTE-001"u8)));
        var path = System.IO.Path.Combine(directory, "fixture.pack");
        var limits = new IndexLimits { Pack = new() { AcceleratedCrc = true } };
        PackDescriptor descriptor;
        List<(ChunkObjectKey Key, byte[] Bytes)> useful = [];
        using (var file = File.Create(path))
        using (var writer = PackWriter.ForFixture(file, suite, limits.Pack, 16L << 20, id))
        {
            // The first half is dense. The second half has 8 islands of 3 frames each.
            int counter = 0;
            async Task Append(int length)
            {
                var bytes = new byte[length];
                for (int i = 0; i < bytes.Length; i += 4)
                    BinaryPrimitives.WriteInt32LittleEndian(bytes.AsSpan(i), ++counter);
                var key = new ChunkObjectKey(suite, new ChunkId(Hash256.FromBytes(SHA256.HashData(bytes))));
                await writer.AppendAsync(PackInput.Raw(bytes, key, limits.Pack));
                if (length == Size) useful.Add((key, bytes));
            }
            for (int i = 0; i < Count * 2; i++)
            {
                if (i > Count && i % 3 == 0) await Append(Gap);
                await Append(Size);
            }
            descriptor = await writer.CompleteAsync();
        }

        var image = await File.ReadAllBytesAsync(path);
        if (descriptor.FrameCount != 55 || image.Length != descriptor.PhysicalBytes ||
            Hash256.FromBytes(SHA256.HashData(image)) != descriptor.PackDigest.Value)
            throw new InvalidDataException("Unexpected physical fixture.");
        var store = new IndexStore(System.IO.Path.Combine(directory, "index"), limits);
        var build = await IndexRebuilder.RebuildAsync(store, [new(path, descriptor)]);
        var catalog = store.OpenCatalog(build.Catalog.Id);
        store.Validate(catalog);
        var index = new GlobalIndex(store, catalog);
        var pack = new RangePack(catalog.Id.Value, id.Value, descriptor.PackDigest.Value, suite,
            descriptor.PhysicalBytes, descriptor.FrameCount);

        Work Prepare(string name, int first, int gap, int rangeCount, int gapBytes)
        {
            // Repeated occurrences, nonmonotone output offsets, two partial endpoints.
            var order = Enumerable.Range(0, Count).ToList();
            order.InsertRange(10, [4, 5]);
            var logical = order.Select(i => useful[first + (7 * i + 5) % Count]).ToArray();
            var requests = logical.Select(x => new RestoreRequest(x.Key, Size)).ToArray();
            var expected = logical.SelectMany(x => x.Bytes).ToArray()[137..^89];
            var slices = ChunkSlice.FromRun(requests, 137, expected.Length);
            var window = new FetchWindow(slices);
            var keys = window.Occurrences.Keys.ToArray();
            Array.Sort(keys, IndexOrder.Compare);
            List<StoredFrame> frames = [];
            Dictionary<PackId, long> decoded = [];
            index.BatchLocate(keys, (i, hit) =>
            {
                var f = hit.Frame;
                if (hit.Pack != descriptor || f.Key != keys[i] || f.RawLength != Size ||
                    f.StoredLength != Size || f.Encoding != PackEncoding.Raw)
                    throw new InvalidDataException("Unexpected index result.");
                VerifiedRangeReader.ChargeRangeFrame(limits.Pack, decoded, id, f);
                frames.Add(new(f.Key, f.Ordinal, f.Offset, f.RawLength, f.StoredLength, f.Crc32C, (ushort)f.Encoding));
            });
            frames.Sort((a, b) => a.Offset.CompareTo(b.Offset));
            var policy = new FetchPolicy(Parallelism: 1, GapBytes: gap);
            policy.Validate();
            var plan = window.Select([new(pack, null, frames)], policy, [], default).Single();
            var work = new Work(name, pack, window, plan.Ranges.Select(Extent.Partition).ToArray(), expected);
            if (plan.Pack != pack || plan.Ranges.Length != rangeCount || work.Selected != Count * Size ||
                keys.Length != Count || work.Transfer != work.Selected + gapBytes || slices.Length != Count + 2 ||
                slices[0].Offset != 137 || slices[^1].Length != Size - 89)
                throw new InvalidDataException("Unexpected window or physical coverage.");
            return work;
        }
        return new(path, image,
        [
            Prepare("dense", 0, 0, 1, 0),
            Prepare("gapped", Count, Gap, 1, 7 * Gap),
            Prepare("islands", Count, 0, 8, 0),
        ]);
    }
}
