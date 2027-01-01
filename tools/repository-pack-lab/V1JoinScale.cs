using System.Globalization;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Collection;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    // One million physical locations per segment. Real A images and
    // membership, synthetic descriptors. No payload or ref is published.
    internal static object JoinScale(string[] args)
    {
        int parts = int.Parse(args[2], CultureInfo.InvariantCulture);
        if (parts is not (1 or 10 or 100)) throw new ArgumentOutOfRangeException(nameof(args));
        string path = args[1];
        if (Directory.Exists(path) || File.Exists(path)) throw new IOException("Use a fresh output directory.");
        Directory.CreateDirectory(path);
        string temporary = Directory.CreateDirectory(Path.Combine(path, "marks")).FullName;
        var start = DateTimeOffset.UtcNow;
        var clock = new Timer();
        using var view = JoinFixture(path, parts);
        var build = clock.Stop();
        int perCopy = parts * PacksPerBlock;
        long physical = 2L * Block * parts;
        long images = Directory.EnumerateFiles(path, "*.gix", SearchOption.AllDirectories)
            .Sum(f => new FileInfo(f).Length);
        Check(images == parts * IndexWire.SegmentBytes(Block, Block, 2 * PacksPerBlock) &&
            view.Root.Locations == physical && view.Root.Packs.Count == 2 * perCopy, "Unexpected metadata footprint.");

        const int runKeys = 1_000_000;
        long statsAllocated = AllocateStats(view.Root.Packs);
        clock = new Timer();
        using var marks = LiveKeySet.Create(JoinInput(perCopy), temporary, runKeys, default);
        var mark = clock.Stop();
        Check(marks.Count == parts * 250_000L && marks.Length == marks.Count * 34, "Wrong logical mark count.");
        clock = new Timer();
        var stats = PackLiveness.Join(view, marks, true, null, default);
        var join = clock.Stop();
        Check(stats.Count == 2 * perCopy, "Unexpected pack statistics.");
        long kept = 0, replaced = 0, retired = 0, retiring = 0, writes = 0, reads = 0, reclaim = 0;
        for (int copy = 0; copy < 2; copy++)
        {
            for (int i = 0; i < perCopy; i++)
            {
                var pack = Pack(copy * AlternateBase + i, Frames);
                var actual = stats[pack.PackId];
                // Independent counts. Each five-pack cycle has two full,
                // one partial, two empty. Every secondary must retire.
                int live = (i % 5) switch { 0 or 1 => Frames, 2 => Frames / 2, _ => 0 };
                int selected = copy == 0 ? live : 0;
                long bytes = selected == 0 ? 0 : 168 + 61L * selected;
                Check(actual.Pack == pack && actual.LiveFrames == live && actual.LiveStoredBytes == live &&
                    actual.SelectedFrames == selected && actual.SelectedStoredBytes == selected &&
                    actual.ReclaimableBytes == pack.PhysicalBytes - bytes, "Incorrect liveness or size.");
                var action = selected switch { 0 => PackAction.Retire, Frames => PackAction.Keep, _ => PackAction.Replace };
                Check(actual.Action == action, "Incorrect pack action.");
                if (action == PackAction.Keep) { kept++; continue; }
                retiring += pack.PhysicalBytes;
                reclaim += actual.ReclaimableBytes;
                if (action == PackAction.Retire) { retired++; continue; }
                replaced++;
                writes += actual.ReplacementBytes;
                reads += pack.PhysicalBytes + actual.SelectedStoredBytes;
            }
        }
        Check(kept == 50L * parts && retired == 175L * parts && replaced == 25L * parts &&
            writes == replaced * (168 + 61L * Frames / 2) && reclaim == retiring - writes, "Wrong aggregate decision.");
        long keys = marks.Count, temporaryPeak = marks.PeakTempBytes, temporaryWrites = marks.BytesWritten;
        marks.Dispose();
        Check(!Directory.EnumerateFileSystemEntries(temporary).Any(), "Leaked temporary files.");
        return new
        {
            start, runtime = Environment.Version.ToString(), physical, keys, images, packs = stats.Count,
            kept, replaced, retired, estimatedBytes = new { retiring, reads, writes, reclaim },
            runKeys, temporaryPeak, temporaryWrites, statsAllocated, build, mark, join,
            markKeysPerSecond = keys * 1000 / mark.Ms, joinRowsPerSecond = physical * 1000 / join.Ms,
            memory = Memory.Read()
        };
    }

    private static RepositoryReadView JoinFixture(string path, int parts)
    {
        var files = new PublicationFiles(path, new() { Index = Policy }, null);
        var space = Token(0, 4);
        var store = files.Index(space, create: true);
        var slots = new SegmentSlot[parts];
        var rows = new RebuiltLocation[Block * 2];
        for (int i = 0; i < parts; i++) slots[i] = new(1, Write(store, rows, i, period: 1));
        var catalog = IndexCatalog.Create(slots, null, Policy);
        store.Put(catalog);
        var packs = new List<PackDescriptor>(parts * 2 * PacksPerBlock);
        for (int copy = 0; copy < 2; copy++)
            for (int i = 0; i < parts * PacksPerBlock; i++)
                packs.Add(Pack(copy * AlternateBase + i, Frames));
        var root = RepositoryRoot.Create(packs, [], files.Limits, default);
        files.Put(files.RootPath(root.Id), root.WriteTo, PublicationPoint.RootInstalled, default);
        var bytes = CatalogGeneration.Encode(null, root.Id, space, catalog.Id);
        var id = new GenerationId(IndexWire.Hash(bytes.AsSpan(^IndexWire.Footer)));
        using var image = new MemoryStream(bytes, writable: false);
        return new(files, CatalogGeneration.Open(image, id), default);
    }

    private static IEnumerable<ChunkObjectKey> JoinInput(int packs)
    {
        for (int start = packs - PacksPerBlock; start >= 0; start -= PacksPerBlock)
            for (int i = start; i < start + PacksPerBlock; i++)
                for (int j = 0; j < Frames; j++)
                    if (i % 5 < 2 || i % 5 == 2 && j % 2 == 0)
                        yield return Key(i * Frames + j);
    }

    // Isolate the same dictionary and records from the segment allocations.
    // This counts construction allocations, not retained heap size.
    private static long AllocateStats(IReadOnlyList<PackDescriptor> packs)
    {
        long before = GC.GetAllocatedBytesForCurrentThread();
        var table = packs.ToDictionary(p => p.PackId, p => new PackLiveness(p));
        long bytes = GC.GetAllocatedBytesForCurrentThread() - before;
        Check(table.Count == packs.Count, "Wrong statistics table size.");
        return bytes;
    }
}
