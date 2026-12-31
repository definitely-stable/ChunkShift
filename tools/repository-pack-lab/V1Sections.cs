using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    internal static object BuildE2(string source, string catalog, string directory)
    {
        if (Directory.Exists(directory)) throw new IOException("Use a fresh E2 directory.");
        Check(Hash256.TryParseHexLower(catalog, out var identity), "Invalid catalog.");
        var store = new IndexStore(source, Policy);
        var target = new IndexStore(directory, Policy);
        var before = store.HeadId();
        var timer = new Timer();
        var id = SectionFile.Create(store, new(identity), target.DirectoryPath);
        var build = timer.Stop();
        timer = new Timer();
        using var file = SectionFile.Open(target, id, new(identity));
        var coverage = file.Validate();
        var admission = timer.Stop();
        Check(store.HeadId() == before && target.HeadId() == null, "Head changed.");
        return new
        {
            pin = id.Value.ToHexLower(), catalog, file.DirectoryBytes, file.Bytes,
            sections = file.Catalog.Entries.Length, rows = file.Catalog.Locations,
            build, admission, coverage, finish = Memory.Read()
        };
    }

    internal static object Dense(string[] args)
    {
        Check(Hash256.TryParseHexLower(args[2], out var identity), "Invalid catalog.");
        using var input = File.OpenRead(args[3]);
        Check(input.Length is >= 32 and <= 320_000 && input.Length % 32 == 0, "Invalid query size.");
        var keys = new byte[checked((int)input.Length)];
        input.ReadExactly(keys);
        var queries = new ChunkObjectKey[keys.Length / 32];
        for (int i = 0; i < queries.Length; ++i)
            queries[i] = new(Suite, new(Hash256.FromBytes(keys.AsSpan(i * 32, 32))));
        bool split = args[4] == "split";
        bool cache = args[5] switch
        {
            "single" => false, "spares" => true,
            _ => throw new ArgumentException("Expected single or spares.", nameof(args))
        };
        WarmFirst((store, catalog) =>
        {
            // Exercise a physical inversion with two small ordinal domains too.
            var a = Pack(0, 2);
            var b = Pack(1, 2);
            var segment = IndexSegment.Create(
                [new(a.PackId, Frame(Key(0), 1)), new(b.PackId, Frame(Key(1), 0)),
                 new(a.PackId, Frame(Key(2), 0)), new(b.PackId, Frame(Key(3), 1))],
                new Dictionary<PackId, PackDescriptor> { [a.PackId] = a, [b.PackId] = b }, Policy);
            store.Put(segment);
            var local = IndexCatalog.Create([new(1, segment.Descriptor)], catalog.Id, Policy);
            store.Put(local);
            string pin = split ? "split" : CreateWarmFile(store, local.Id);
            _ = MeasureDense(store, local.Id, pin, [Key(0), Key(0, true), Key(1), Key(3)], "", cache);
        });
        return MeasureDense(new IndexStore(args[1], Policy), new(identity), args[4], queries,
            Convert.ToHexStringLower(SHA256.HashData(keys)), cache);
    }

    // Keep E2 types out of the common call path. The exact-length and
    // guarded controls load this same lab with their original Repository DLL.
    private static string CreateWarmFile(IndexStore store, CatalogId id) =>
        SectionFile.Create(store, id, store.DirectoryPath).Value.ToHexLower();

    private static (GlobalIndex View, IDisposable Owner) OpenE2(IndexStore store, CatalogId id, string pin, bool cache)
    {
        Check(Hash256.TryParseHexLower(pin, out var value), "Invalid E2 pin.");
        var file = SectionFile.Open(store, new(value), id);
        try { return (file.View(cache), file); }
        catch { file.Dispose(); throw; }
    }

    private static object MeasureDense(IndexStore store, CatalogId id, string pin, ChunkObjectKey[] queries,
        string keys, bool cache)
    {
        var answers = new IndexHit?[queries.Length];
        var samples = new List<object>(2);
        int hits = 0;
        var start = Memory.Read();
        var timer = new Timer();
        GlobalIndex view;
        IDisposable? owner = null;
        if (pin == "split") view = new GlobalIndex(store, store.OpenCatalog(id), cache);
        else (view, owner) = OpenE2(store, id, pin, cache);
        using var lifetime = owner;
        var open = timer.Stop();
        for (int pass = 0; pass < (cache ? 2 : 1); ++pass)
        {
            Array.Clear(answers);
            hits = 0;
            long images = view.SegmentsOpened, bytes = view.BytesOpened, reused = view.SpareHits;
            timer = new Timer();
            view.BatchLocate(queries, Record);
            var batch = timer.Stop();
            var finish = Memory.Read();
            Check(view.ResidentImageBytes <= view.MaximumResidentBytes, "Image budget exceeded.");
            samples.Add(new
            {
                hits, digest = Witness(queries, answers), batch, finish,
                opens = view.SegmentsOpened - images, bytes = view.BytesOpened - bytes,
                reused = view.SpareHits - reused, resident = view.ResidentImageBytes
            });
        }
        using var assembly = File.OpenRead(typeof(IndexStore).Assembly.Location);
        return new
        {
            repositorySha256 = Convert.ToHexStringLower(SHA256.HashData(assembly)),
            catalog = id.Value.ToHexLower(), pin, keys, count = queries.Length,
            directoryBytes = view.Catalog.Bytes + (owner == null ? 0 : 64),
            budget = Policy.MaxViewBytes, view.MaximumResidentBytes, start, open, samples
        };

        void Record(int i, IndexHit hit)
        {
            Check(!answers[i].HasValue && hit.Frame.Key == queries[i] && hit.Pack.HashSuite == Suite,
                "Unexpected duplicate or key mismatch.");
            answers[i] = hit;
            ++hits;
        }
    }
}
