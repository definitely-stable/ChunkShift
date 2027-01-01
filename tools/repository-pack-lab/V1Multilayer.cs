using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    // REPO-LOC-002. Synthetic direct metadata, no payload or storage throughput claim.
    internal static object Multilayer(string path)
    {
        if (Directory.Exists(path)) throw new IOException("Use a fresh private directory.");
        const int size = 131072;
        var store = new IndexStore(path, Policy);
        var results = new List<object>();
        foreach ((string profile, int[] strides) in new (string, int[])[]
        {
            ("stable", [1]), ("sparse", [127, 79, 1, 257]), ("overlap", [2, 3, 1, 5]),
            ("ties", [1, 1, 1, 1])
        })
        {
            var slots = new SegmentSlot[strides.Length];
            for (int layer = 0; layer < strides.Length; layer++)
            {
                int stride = strides[layer], count = 1 + (size - 1) / stride;
                var rows = new RebuiltLocation[count];
                var packs = new Dictionary<PackId, PackDescriptor>();
                for (int i = 0; i < count; ++i)
                {
                    var pack = Descriptor(layer, count, i);
                    if (i % Frames == 0) packs.Add(pack.PackId, pack);
                    rows[i] = new(pack.PackId, Frame(Key(i * stride), i % Frames));
                }
                var segment = IndexSegment.Create(rows, packs, Policy);
                store.Put(segment);
                slots[layer] = new(strides.Length == 1 ? 1 : Math.Max(0, layer - 1), segment.Descriptor);
            }
            var catalog = IndexCatalog.Create(slots, null, Policy);
            foreach (int length in new[] { 64, 4096, size })
            {
                var view = new GlobalIndex(store, catalog);
                var keys = new ChunkObjectKey[length];
                int Rank(int i) => i * (size / length);
                for (int i = 0; i < length; ++i) keys[i] = Key(Rank(i), i % 7 == 6);

                int seen = 0, last = -1, next = 0;
                long sum = 0;
                void Consume(int query, IndexHit hit)
                {
                    ++seen;
                    sum += (long)(query + 1) * (hit.Frame.Ordinal + 1);
                }
                void Verify(int query, IndexHit hit)
                {
                    Check(query >= last && query % 7 != 6, "Unexpected query or hit order.");
                    if (query > last) next = 0;
                    last = query;
                    int rank = Rank(query);
                    while (next < strides.Length && rank % strides[next] != 0) ++next;
                    Check(next < strides.Length, "Unexpected extra hit.");
                    int stride = strides[next], row = rank / stride;
                    Check(hit == new IndexHit(Descriptor(next, 1 + (size - 1) / stride, row),
                        Frame(keys[query], row % Frames)), "Wrong direct address or order.");
                    ++next;
                    Consume(query, hit);
                }
                view.BatchLocate(keys, Verify);
                int expected = 0;
                for (int i = 0; i < length; ++i)
                    if (i % 7 != 6)
                        foreach (int stride in strides)
                            if (Rank(i) % stride == 0) ++expected;
                Check(seen == expected, "Missing hits.");
                long oracle = sum;
                Action<int, IndexHit> emit = Consume;
                view.BatchLocate(keys, emit);
                int repeats = Math.Max(2, 131072 / length);
                var samples = new List<Cost>();
                for (int iteration = 0; iteration < 3; ++iteration)
                {
                    seen = 0;
                    sum = 0;
                    var timer = new Timer();
                    for (int r = 0; r < repeats; ++r) view.BatchLocate(keys, emit);
                    samples.Add(timer.Stop());
                    Check(seen == expected * repeats && sum == oracle * repeats, "Replay mismatch.");
                }
                Check(view.SegmentsOpened == strides.Length && view.ResidentImageBytes <= view.MaximumResidentBytes,
                    "Unexpected segment reads or memory.");
                results.Add(new { profile, length, repeats, expected, oracle, catalog = catalog.Id.Value.ToHexLower(),
                    view.SegmentsOpened, view.ResidentImageBytes, samples });
            }
        }
        return results;

        static PackDescriptor Descriptor(int layer, int count, int row) =>
            Pack(layer * 1000 + row / Frames, Math.Min(Frames, count - row / Frames * Frames));
    }
}
