using System.Globalization;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    private sealed record RangeInput(ChunkObjectKey[] Queries, string Keys);

    private static RangeInput LoadRangeInput(string path)
    {
        using var source = File.OpenRead(path);
        Check(source.Length is >= 32 and <= 320_000 && source.Length % 32 == 0, "Invalid query size.");
        var keys = new byte[checked((int)source.Length)];
        source.ReadExactly(keys);
        var queries = new ChunkObjectKey[keys.Length / 32];
        for (int i = 0; i < queries.Length; ++i)
            queries[i] = new(Suite, new(Hash256.FromBytes(keys.AsSpan(i * 32, 32))));
        return new(queries, Convert.ToHexStringLower(SHA256.HashData(keys)));
    }

    internal static object Ranges(string[] args)
    {
        Check(Hash256.TryParseHexLower(args[2], out var identity), "Invalid catalog.");
        string mode = args[3];
        Check(mode is "direct" or "e2" or "joined", "Unsupported range mode.");
        var section = default(Hash256);
        Check(mode == "direct" ? args[4] == "-" : Hash256.TryParseHexLower(args[4], out section), "Invalid E2 pin.");
        int maxBytes = int.Parse(args[5], CultureInfo.InvariantCulture);
        int maxSections = int.Parse(args[6], CultureInfo.InvariantCulture);
        int cacheBytes = int.Parse(args[7], CultureInfo.InvariantCulture);
        Check(cacheBytes >= 0 && cacheBytes <= Policy.MaxViewBytes, "Unexpected cache budget.");
        bool cache = cacheBytes > 0;
        var inputs = args[8..].Select(LoadRangeInput).ToArray();
        WarmFirst((store, catalog) =>
        {
            SectionId pin = mode == "direct" ? default : SectionFile.Create(store, catalog.Id, store.DirectoryPath);
            var input = new RangeInput([Key(0), Key(0, true), Key(2), Key(3)], "");
            _ = MeasureRanges(store, catalog.Id, mode, pin, maxBytes, maxSections, cache, [input, input]);
        });
        var limits = cache ? Policy with { MaxViewBytes = cacheBytes } : Policy;
        return MeasureRanges(new IndexStore(args[1], limits), new(identity), mode, new(section), maxBytes,
            maxSections, cache, inputs);
    }

    private static object MeasureRanges(IndexStore store, CatalogId id, string mode, SectionId pin, int maxBytes,
        int maxSections, bool cache, RangeInput[] inputs)
    {
        var trace = new List<SectionRange>(Math.Min(4096, inputs.Max(x => x.Queries.Length)));
        var samples = new List<object>(inputs.Length);
        var answers = new IndexHit?[inputs.Max(x => x.Queries.Length)];
        var initial = Memory.Read();
        var timer = new Timer();
        using var file = mode == "direct" ? null : SectionFile.Open(store, pin, id);
        var catalog = file?.Catalog ?? store.OpenCatalog(id);
        SectionFile.RangeReader? joined = null;
        GlobalIndex? view = null;
        if (file == null)
        {
            view = new GlobalIndex(store.Limits, catalog, slot =>
            {
                var d = catalog.Entries[slot].Segment;
                trace.Add(new(slot, 1, 0, d.Bytes)); // separate GIX object
                return store.OpenImage(d.Id);
            }, cache);
        }
        else if (mode == "e2") view = file.View(cache, trace.Add);
        else joined = new SectionFile.RangeReader(file, maxBytes, maxSections, cache, trace.Add);
        var open = timer.Stop();
        long maximum = view?.MaximumResidentBytes ?? joined!.MaximumResidentBytes;
        long images = 0, bytes = 0, reused = 0;
        foreach (var input in inputs)
        {
            var queries = input.Queries;
            trace.Clear();
            Array.Clear(answers);
            int hits = 0;
            var start = samples.Count == 0 ? initial : Memory.Read();
            timer = new Timer();
            if (view != null) view.BatchLocate(queries, Record);
            else joined!.BatchLocate(queries, Record);
            var batch = timer.Stop();
            var finish = Memory.Read();
            long resident = view?.ResidentImageBytes ?? joined!.ResidentImageBytes;
            long totalOpens = view?.SegmentsOpened ?? joined!.SegmentsOpened;
            long totalBytes = view?.BytesOpened ?? joined!.BytesOpened;
            long totalHits = view?.SpareHits ?? joined!.SpareHits;
            Check(resident <= maximum && maximum <= store.Limits.MaxViewBytes, "Exceeded view budget.");
            Check(trace.Sum(r => r.Bytes) == totalBytes - bytes && trace.Sum(r => r.Count) == totalOpens - images,
                "GIX validation and request trace differ.");
            samples.Add(new
            {
                input.Keys, count = queries.Length, hits, digest = Witness(queries, answers),
                opens = totalOpens - images, bytes = totalBytes - bytes, reused = totalHits - reused,
                resident, ranges = trace.ToArray(), start, finish, batch
            });
            images = totalOpens;
            bytes = totalBytes;
            reused = totalHits;

            void Record(int i, IndexHit hit)
            {
                Check(!answers[i].HasValue && hit.Frame.Key == queries[i] && hit.Pack.HashSuite == Suite,
                    "Unexpected duplicate or key mismatch.");
                answers[i] = hit;
                ++hits;
            }
        }
        using var assembly = File.OpenRead(typeof(IndexStore).Assembly.Location);
        return new
        {
            repositorySha256 = Convert.ToHexStringLower(SHA256.HashData(assembly)),
            catalog = id.Value.ToHexLower(), mode, pin = file == null ? "-" : pin.Value.ToHexLower(),
            maxBytes, maxSections, cache, budget = store.Limits.MaxViewBytes, maximum,
            directoryBytes = file?.DirectoryBytes ?? catalog.Bytes, open, samples
        };
    }
}
