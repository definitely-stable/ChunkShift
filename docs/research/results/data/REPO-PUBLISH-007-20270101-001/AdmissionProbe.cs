// Standalone lab executable. Build against the private pack-lab friend assembly.
// Every measured process performs one production full-index admission.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

internal static class AdmissionProbe
{
    private const int Objects = 2_097_153;
    private const int Planned = Objects + 2049;
    private const int Packs = 42;

    private static void Require(bool ok)
    {
        if (!ok) throw new InvalidDataException("Admission probe invariant failed.");
    }

    private static RepositoryLimits Limits(int map, IndexReadMetrics reads)
    {
        var limits = new RepositoryLimits
        {
            MaxAdmissionMapBytes = map,
            Index = new()
            {
                Pack = new() { AcceleratedCrc = true },
                MaxSegmentLocations = 500_000,
                MaxViewBytes = 128L << 20,
                MaxLocations = Planned,
                MaxPacks = 4096,
                SortRows = 500_000,
                MergeFanIn = 256,
                MaxTemporaryBytes = 92L * Planned,
                ReadMetrics = reads
            }
        };
        limits.Validate();
        return limits;
    }

    public static void Main(string[] args)
    {
        Require(args.Length is 6 or 8);
        var mode = args[0];
        var root = args[1];
        int map = int.Parse(args[2], CultureInfo.InvariantCulture);
        var reads = new IndexReadMetrics();
        var limits = Limits(map, reads);
        var repository = new RepositoryStore(root, limits);
        using var view = repository.Open("main");
        var generation = view.Generation;
        Require(generation.Head.Sequence == 1 && generation.Head.Id.Value.ToHexLower() == args[3] &&
            view.Root.Id.Value.ToHexLower() == args[4] && generation.Catalog.Value.ToHexLower() == args[5] &&
            view.Root.Packs.Count == Packs && view.Root.Locations == Objects);
        var store = new PublicationFiles(root, limits, null).Index(generation.IndexSpace);
        var catalog = store.OpenCatalog(generation.Catalog);
        var image = catalog.Entries.ToArray().Sum(x => x.Segment.Bytes);
        Require(catalog.Entries.Length == 5 && catalog.Locations == Objects && reads.ImageBytes == 0);

        object result = mode switch
        {
            "admit" when args.Length == 6 => Admit(view, image, reads),
            "coverage" when args.Length == 6 => Coverage(view, store, catalog, image),
            "inject" when args.Length == 8 => Inject(view, store, catalog, args[6], args[7]),
            "reject" when args.Length == 8 => Reject(view, args[6], args[7]),
            _ => throw new ArgumentException("Unknown admission control.")
        };
        Require(repository.Head("main") == generation.Head);
        Require(!Directory.EnumerateFiles(Path.GetTempPath(), "*.run", SearchOption.AllDirectories).Any());
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            mode, map, generation = args[3], root = args[4], catalog = args[5], image, result
        }));
    }

    private static object Admit(RepositoryReadView view, long image, IndexReadMetrics reads)
    {
        using var process = Process.GetCurrentProcess();
        long rss = process.WorkingSet64;
        long allocated = GC.GetTotalAllocatedBytes(true);
        var cpu = process.TotalProcessorTime;
        var start = Stopwatch.GetTimestamp();
        var (decoded, inherited) = view.ValidateIndex(default);
        double wallMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
        double cpuMs = (process.TotalProcessorTime - cpu).TotalMilliseconds;
        long allocatedBytes = GC.GetTotalAllocatedBytes(true) - allocated;
        process.Refresh();
        Require(decoded == 4L * Objects && inherited == 0 && reads.ImageBytes == image);
        Require(process.PeakWorkingSet64 <= 1L << 30);
        return new
        {
            decoded, inherited, cpuMs, wallMs, allocatedBytes,
            startRss = rss, endRss = process.WorkingSet64, peakRss = process.PeakWorkingSet64,
            imageBytes = reads.ImageBytes, parsedBytes = reads.ParsedBytes,
            imageHashMs = Stopwatch.GetElapsedTime(0, reads.HashTicks).TotalMilliseconds,
            structureMs = Stopwatch.GetElapsedTime(0, reads.StructureTicks).TotalMilliseconds
        };
    }

    // Repeat the exact full-coverage entry point separately to get internal
    // spill accounting without adding callbacks to the timed production path.
    private static IndexCoverage Inspect(RepositoryReadView view, IndexStore store, IndexCatalog catalog)
    {
        var coverage = store.Validate(catalog, descriptor =>
        {
            if (view.Root.Find(descriptor.PackId) != descriptor)
                throw new InvalidDataException("Wrong retained pack.");
        }, default, view.Limits.MaxAdmissionMapBytes);
        Require(coverage.Packs == Packs && coverage.Locations == Objects &&
            coverage.SegmentsOpened == 5 && coverage.DecodedBytes == 4L * Objects);
        return coverage;
    }

    private static object Coverage(RepositoryReadView view, IndexStore store, IndexCatalog catalog, long image)
    {
        var coverage = Inspect(view, store, catalog);
        Require(coverage.BytesOpened == image);
        return new
        {
            coverage.Packs, coverage.Locations, coverage.SegmentsOpened, coverage.BytesOpened,
            coverage.Runs, coverage.SpillBytesWritten, coverage.PeakTemporaryBytes, coverage.DecodedBytes
        };
    }

    // A separate store contains four verbatim segments and a newly sealed
    // fifth segment. Its local geometry is legal. It repeats an ordinal from
    // segment one in place of another ordinal of the exact same physical pack.
    private static object Inject(RepositoryReadView view, IndexStore original, IndexCatalog catalog,
        string path, string target)
    {
        Require(!Directory.Exists(path));
        var shadow = new IndexStore(path, view.Limits.Index);
        var slots = catalog.Entries.ToArray();
        foreach (var slot in slots[..^1])
            File.Copy(original.PathOf(slot.Segment.Id), shadow.PathOf(slot.Segment.Id));
        var first = original.OpenSegment(slots[0].Segment);
        var last = original.OpenSegment(slots[^1].Segment);
        Require(first.Descriptor.Extras == 0 && last.Descriptor.Extras == 0);
        var pack = view.Root.Packs.Single(p => p.PackId.Value.ToHexLower() == target);
        int a = Enumerable.Range(0, first.Descriptor.Keys)
            .First(i => first.PackForRow(i) == pack && first.Frame(i).Ordinal > 10);
        int b = Enumerable.Range(0, last.Descriptor.Keys)
            .First(i => last.PackForRow(i) == pack && last.Frame(i).Ordinal > 10);
        var source = first.Frame(a);
        var rows = new RebuiltLocation[last.Descriptor.Keys];
        for (int i = 0; i < rows.Length; ++i) rows[i] = last.Location(i);
        var before = rows[b].Frame;
        Require(before.Ordinal != source.Ordinal && before.StoredLength == source.StoredLength);
        rows[b] = new(pack.PackId, before with { Ordinal = source.Ordinal, Offset = source.Offset });
        var altered = IndexSegment.Create(rows, view.Root.Packs.ToDictionary(p => p.PackId), view.Limits.Index);
        Require(shadow.Put(altered));
        slots[^1] = new(slots[^1].Level, altered.Descriptor);
        var falseCatalog = IndexCatalog.Create(slots, catalog.Parent, view.Limits.Index);
        shadow.Put(falseCatalog);
        Require(falseCatalog.Id != catalog.Id && falseCatalog.Locations == catalog.Locations);
        var reopened = shadow.OpenCatalog(falseCatalog.Id);
        long locations = 0;
        foreach (var entry in reopened.Entries) locations += shadow.OpenSegment(entry.Segment).Descriptor.Keys;
        Require(locations == Objects);
        return new
        {
            target, original = before.Ordinal, repeated = source.Ordinal, firstRow = a, lastRow = b,
            falseCatalog = falseCatalog.Id.Value.ToHexLower(), acceptedLocally = locations
        };
    }

    private static object Reject(RepositoryReadView view, string path, string id)
    {
        Require(Hash256.TryParseHexLower(id, out var value));
        var shadow = new IndexStore(path, view.Limits.Index);
        var invalid = shadow.OpenCatalog(new CatalogId(value));
        Require(invalid.Locations == Objects && invalid.Id != view.Generation.Catalog);
        try { Inspect(view, shadow, invalid); }
        catch (InvalidDataException ex) when (ex.Message is
            "Repeated deferred frame across ranges." or
            "Missing, repeated or non-contiguous frame across ranges.")
        {
            return new { falseCatalog = id, rejected = true, reason = ex.Message };
        }
        throw new InvalidDataException("Invalid coverage was accepted.");
    }
}
