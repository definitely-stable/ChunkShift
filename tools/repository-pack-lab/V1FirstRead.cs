using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    // Keep staging separate from the timed first-read path. That same path
    // also runs against the prior Repository binary for the paired control.
    internal static object Partition(string directory, string pin, int target)
    {
        Check(Hash256.TryParseHexLower(pin, out var identity), "Invalid parent pin.");
        var start = Memory.Read();
        var store = new IndexStore(directory, Policy with { StableTargetBytes = target });
        var head = store.HeadId();
        var timer = new Timer();
        var result = IndexRebuilder.Partition(store, new(identity));
        var cost = timer.Stop();
        Check(store.HeadId() == head, "Staging changed the head.");
        return new
        {
            source = pin, target, result.Inputs, result.Outputs, result.BytesRead, result.BytesWritten, cost,
            inventory = Inventory(store, result.Catalog), start, finish = Memory.Read()
        };
    }

    internal static object FirstRead(string directory, string pin, string queryFile)
    {
        Check(Hash256.TryParseHexLower(pin, out var identity), "Invalid first-read pin.");
        using var source = File.OpenRead(queryFile);
        Check(source.Length is >= 32 and <= 320_000 && source.Length % 32 == 0, "Invalid query size.");
        var keys = new byte[checked((int)source.Length)];
        source.ReadExactly(keys);
        var queries = new ChunkObjectKey[keys.Length / 32];
        for (int i = 0; i < queries.Length; ++i)
            queries[i] = new(Suite, new(Hash256.FromBytes(keys.AsSpan(i * 32, 32))));
        WarmFirst();
        return MeasureFirst(new IndexStore(directory, Policy), new(identity), queries,
            Convert.ToHexStringLower(SHA256.HashData(keys)));
    }

    // Exercise both physical orders on unrelated tiny images before opening
    // any measured catalog. No objects or readers survive the warm-up.
    private static void WarmFirst(Action<IndexStore, IndexCatalog>? extra = null)
    {
        var temp = Directory.CreateTempSubdirectory("index-warm-");
        try
        {
            var store = new IndexStore(temp.FullName, Policy);
            var slots = new SegmentSlot[2];
            for (int i = 0; i < slots.Length; ++i)
            {
                var pack = Pack(i, 2);
                var a = Key(2 * i);
                var b = Key(2 * i + 1);
                var segment = IndexSegment.Create(
                    [new(pack.PackId, Frame(a, i)), new(pack.PackId, Frame(b, 1 - i))],
                    new Dictionary<PackId, PackDescriptor> { [pack.PackId] = pack }, Policy);
                store.Put(segment);
                slots[i] = new(1, segment.Descriptor);
            }
            var catalog = IndexCatalog.Create(slots, null, Policy);
            store.Put(catalog);
            _ = MeasureFirst(store, catalog.Id, [Key(0), Key(0, true), Key(1), Key(3)], "");
            extra?.Invoke(store, catalog);
        }
        finally
        {
            temp.Delete(true);
        }
    }

    private static object MeasureFirst(IndexStore store, CatalogId pin, ChunkObjectKey[] queries, string keys)
    {
        var answers = new IndexHit?[queries.Length];
        int hits = 0;
        var start = Memory.Read();
        var timer = new Timer();
        var catalog = store.OpenCatalog(pin);
        var view = new GlobalIndex(store, catalog);
        var open = timer.Stop();
        timer = new Timer();
        view.BatchLocate(queries, (i, hit) =>
        {
            Check(!answers[i].HasValue && hit.Frame.Key == queries[i] && hit.Pack.HashSuite == Suite,
                "Unexpected duplicate or key mismatch.");
            answers[i] = hit;
            ++hits;
        });
        var batch = timer.Stop();
        var finish = Memory.Read();
        using var assembly = File.OpenRead(typeof(IndexStore).Assembly.Location);
        Check(view.ResidentImageBytes <= view.MaximumResidentBytes && view.SpareHits == 0, "First-read budget.");
        return new
        {
            repositorySha256 = Convert.ToHexStringLower(SHA256.HashData(assembly)),
            catalog = pin.Value.ToHexLower(), catalogBytes = catalog.Bytes, keys, hits, count = queries.Length,
            digest = Witness(queries, answers), budget = Policy.MaxViewBytes, view.MaximumResidentBytes,
            opens = view.SegmentsOpened, bytes = view.BytesOpened, resident = view.ResidentImageBytes,
            open, batch, start, finish
        };
    }
}
