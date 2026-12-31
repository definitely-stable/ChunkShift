using System.Globalization;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;

namespace ChunkShift.Repository.PackLab;

/// <summary>Private lab directories only. No listing, root publication or payload edits.</summary>
internal static class V1IndexCommands
{
    internal static async Task<object> RunAsync(string[] args)
    {
        if (args is ["index-compact-probe", var root, var parent, var cut])
            return CompactProbe(root, Parse(parent), cut);
        if (args is ["index-e2-rebuild", var directory, var rows, _, ..])
        {
            if (Directory.Exists(directory)) throw new IOException("Use a fresh E2 output directory.");
            var limits = new IndexLimits();
            if (!int.TryParse(rows, NumberStyles.None, CultureInfo.InvariantCulture, out int max) ||
                max < 1 || max > limits.MaxSegmentLocations)
                throw new ArgumentOutOfRangeException(nameof(args), "Expected a positive segment row cap within policy.");
            var target = new IndexStore(directory, limits with { MaxSegmentLocations = max });
            var (result, pin) = await SectionFile.RebuildAsync(target,
                args.Skip(3).Select(path => new IndexSource(path))).ConfigureAwait(false);
            using var file = SectionFile.Open(target, pin, result.Catalog.Id);
            var coverage = file.Validate();
            return new
            {
                catalog = file.Catalog.Id.Value.ToHexLower(), pin = pin.Value.ToHexLower(),
                file.Bytes, coverage.Packs, rows = coverage.Locations, sections = coverage.SegmentsOpened
            };
        }
        var store = new IndexStore(args[1]);
        IndexCatalog catalog;
        bool? advanced = null;
        switch (args)
        {
            case ["index-rebuild", _, .. var paths]:
                var build = await IndexRebuilder.RebuildAsync(store, paths.Select(path => new IndexSource(path)));
                catalog = build.Catalog;
                break;
            case ["index-verify", _, var id]:
                catalog = store.OpenCatalog(Parse(id));
                store.Validate(catalog);
                break;
            case ["index-delta", _, var basis, var delta]:
                catalog = IndexRebuilder.AddDelta(store, Parse(basis), Parse(delta));
                break;
            case ["index-advance", _, var target]:
                catalog = store.OpenCatalog(Parse(target));
                advanced = store.TryAdvance(catalog.Id);
                break;
            default:
                throw new ArgumentException("Invalid index arguments.", nameof(args));
        }
        return new
        {
            catalog = catalog.Id.Value.ToHexLower(), head = store.HeadId()?.Value.ToHexLower(),
            segments = catalog.Entries.Length, rows = catalog.Locations, advanced
        };
    }

    private static CatalogId Parse(string hex) => Hash256.TryParseHexLower(hex, out var value)
        ? new(value) : throw new ArgumentException("Expected lowercase catalog digest.", nameof(hex));

    // Run only in a disposable child. Exit bypasses managed unwinding.
    private static object CompactProbe(string root, CatalogId parent, string cut)
    {
        int segment = 0;
        var store = new IndexStore(root, new() { MaxSegmentLocations = 2 }, (path, step) =>
        {
            string item = Path.GetExtension(path)[1..];
            if (item == "gix")
            {
                if (step == IndexInstallPoint.Staged) ++segment;
                item += segment;
            }
            if ($"{item}-{step}" == cut) Environment.Exit(73);
        });
        if (store.HeadId() != parent) throw new InvalidDataException("Stale probe parent.");
        var result = IndexRebuilder.Compact(store, parent);
        if (!store.TryAdvance(result.Catalog.Id)) throw new InvalidDataException("Probe lost its parent.");
        return new { catalog = result.Catalog.Id.Value.ToHexLower(), result.Outputs };
    }
}
