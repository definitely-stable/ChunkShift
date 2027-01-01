using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    private sealed record Image(IndexCatalog Catalog, SectionId? Section);

    // One fresh process per arm. Neither arm changes the local head.
    internal static async Task<object> LifecycleAsync(string[] args)
    {
        string mode = args[1], profile = args[2], root = args[5];
        Check(mode is "direct" or "e2" && profile is "mixed" or "blake", "Unknown lifecycle worker.");
        Check(!Directory.Exists(root), "Use a fresh worker directory.");
        bool envelope = mode == "e2";
        var spec = V1Scale.Profile(profile);
        var packs = spec.Paths(args[3]).Select(path => new IndexSource(path)).ToArray();
        var copy = new IndexSource(Path.Combine(args[4], "0.pack"));
        var policy = Policy with
        {
            StableTargetBytes = profile == "mixed" ? 512 << 10 : 32 << 10,
            SortRows = 4096, MergeFanIn = 4, MaxTemporaryBytes = 32 << 20
        };
        var store = new IndexStore(Path.Combine(root, "merge"), policy);
        var (stable, _) = await Build(store, packs.Where((_, i) => i % 2 == 0));
        var (changes, _) = await Build(store, packs.Where((_, i) => i % 2 != 0));
        var (single, _) = await Build(store, [copy]);
        // Warm both spilling and non-spilling paths, admission and a merge.
        var warm = new IndexStore(Path.Combine(root, "warm"), policy);
        var (small, _) = await Build(warm, [packs[0]]);
        var (one, _) = await Build(warm, [copy]);
        _ = Compact(warm, small, one);
        GC.Collect();
        GC.WaitForPendingFinalizers();
        var start = Memory.Read();

        var initial = new IndexStore(Path.Combine(root, "build"), policy);
        var (original, build) = await Build(initial, packs);
        var fresh = new IndexStore(Path.Combine(root, "recover"), policy with { SortRows = 2048 });
        var (restored, recover) = await Build(fresh, packs.Reverse());
        Check(original.Catalog.Id == restored.Catalog.Id && original.Section == restored.Section,
            "Recovery from only the packs changed a pin.");
        var (full, compact) = Compact(store, stable, changes);
        var (sparse, localized) = Compact(store, stable, single);
        Check(full.Catalog.Entries.SequenceEqual(original.Catalog.Entries) &&
            full.Catalog.Locations == spec.Locations && sparse.Catalog.Locations == spec.Locations / 2 + 1,
            "Compaction changed coverage.");
        Check(store.HeadId() == null && !Directory.EnumerateFiles(root, "*.tmp", SearchOption.AllDirectories).Any(),
            "Unexpected head or staging file.");
        return new
        {
            mode, profile, policy.StableTargetBytes, policy.MaxTemporaryBytes, start, finish = Memory.Read(),
            stable = Describe(stable), changes = Describe(changes), single = Describe(single),
            build, recover, compact, localized
        };

        async Task<(Image Image, object Report)> Build(IndexStore output, IEnumerable<IndexSource> sources)
        {
            var timer = new Timer();
            IndexBuild result;
            SectionId? pin = null;
            if (envelope) (result, pin) = await SectionFile.RebuildAsync(output, sources);
            else result = await IndexRebuilder.RebuildAsync(output, sources);
            var cost = timer.Stop();
            var image = new Image(result.Catalog, pin);
            return (image, new
            {
                cost, image = Describe(image), admission = Admit(output, image), result.Packs,
                result.PhysicalBytes, result.DecodedBytes, result.Runs, result.PeakRunReaders,
                result.SpillBytesWritten, result.PeakTemporaryBytes
            });
        }

        (Image Image, object Report) Compact(IndexStore output, Image left, Image right)
        {
            var timer = new Timer();
            IndexCompaction merge;
            SectionId? pin = null;
            if (envelope)
            {
                using var first = SectionFile.Open(output, left.Section!.Value, left.Catalog.Id);
                using var second = SectionFile.Open(output, right.Section!.Value, right.Catalog.Id);
                (merge, pin) = first.Compact(second, output) ??
                    throw new InvalidDataException("Expected a delta.");
            }
            else
            {
                // Both arms start with sealed inputs, compose the same private
                // overlay in memory, then install only the final snapshot.
                var overlay = IndexRebuilder.Overlay(output.OpenCatalog(left.Catalog.Id),
                    output.OpenCatalog(right.Catalog.Id), output.Limits, default);
                merge = IndexRebuilder.Merge(overlay, output.Limits, output.OpenImage, s => output.Put(s), default);
                output.Put(merge.Catalog);
            }
            var cost = timer.Stop();
            var image = new Image(merge.Catalog, pin);
            var prior = left.Catalog.Entries.ToArray().Concat(right.Catalog.Entries.ToArray())
                .Select(s => s.Segment.Id).ToHashSet();
            long reused = merge.Catalog.Entries.ToArray().Where(s => prior.Contains(s.Segment.Id))
                .Sum(s => s.Segment.Bytes);
            return (image, new
            {
                cost, image = Describe(image), admission = Admit(output, image), merge.Inputs, merge.Outputs,
                merge.BytesRead, merge.BytesWritten, reused
            });
        }
    }

    private static object Admit(IndexStore store, Image image)
    {
        var clock = new Timer();
        IndexCoverage coverage;
        if (image.Section is { } pin)
        {
            using var file = SectionFile.Open(store, pin, image.Catalog.Id);
            coverage = file.Validate();
        }
        else coverage = store.Validate(store.OpenCatalog(image.Catalog.Id));
        var cost = clock.Stop();
        Check(coverage.Locations == image.Catalog.Locations &&
            coverage.SegmentsOpened == image.Catalog.Entries.Length, "Incomplete coverage.");
        return new { cost, coverage };
    }

    private static object Describe(Image image)
    {
        var catalog = image.Catalog;
        var entries = catalog.Entries.ToArray();
        return new
        {
            catalog = catalog.Id.Value.ToHexLower(), pin = image.Section?.Value.ToHexLower() ?? "split",
            parent = catalog.Parent?.Value.ToHexLower(), catalog.Locations, sections = entries.Length,
            extras = entries.Sum(e => e.Segment.Extras), directoryBytes = catalog.Bytes + (image.Section == null ? 0 : 64),
            gixBytes = entries.Sum(e => e.Segment.Bytes)
        };
    }
}
