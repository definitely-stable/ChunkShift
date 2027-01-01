using System.Diagnostics;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    private const int Block = 500_000;
    private const int Frames = 4000;
    private const int PacksPerBlock = Block / Frames;
    private const int AlternateBase = 1_000_000;
    private static readonly HashSuiteId Suite = HashSuiteIds.Sha256V1;
    private static readonly IndexLimits Policy = new() { MaxViewBytes = 64 << 20 };

    // Ordered synthetic metadata only. No synthetic digest claims to authenticate payload.
    private static Hash256 Token(int rank, uint kind)
    {
        Span<byte> bytes = stackalloc byte[32];
        ulong head = ((ulong)rank << 34) | kind;
        WriteUInt64BigEndian(bytes, head);
        WriteUInt64BigEndian(bytes[8..], ~head);
        WriteUInt64BigEndian(bytes[16..], unchecked((ulong)rank * 0x9E3779B97F4A7C15UL));
        WriteUInt64BigEndian(bytes[24..], head ^ 0x3C6EF372FE94F82AUL);
        return Hash256.FromBytes(bytes);
    }

    private static ChunkObjectKey Key(int rank, bool absent = false) => new(Suite, new(Token(rank, absent ? 1u : 0u)));

    private static PackDescriptor Pack(int index, int count) =>
        new(new(Token(index, 2)), new(Token(index, 3)), Suite, 168 + 61L * count, count);

    private static PackLocation Frame(ChunkObjectKey key, int ordinal) =>
        new(key, ordinal, 64L + ordinal, 1, 1, 0x527D5351, PackEncoding.Raw);

    private static SegmentDescriptor Write(IndexStore store, RebuiltLocation[] rows, int part, int period = 0)
    {
        var packs = new Dictionary<PackId, PackDescriptor>();
        int used = 0, extras = 0;
        PackDescriptor primary = default, copy = default;
        for (int i = 0; i < Block; ++i)
        {
            int rank = part * Block + i;
            if (i % Frames == 0)
            {
                primary = Pack(rank / Frames, Frames);
                packs.Add(primary.PackId, primary);
            }
            var key = Key(rank);
            rows[used++] = new(primary.PackId, Frame(key, i % Frames));
            if (period == 0 || i % period != 0) continue;
            if (extras % Frames == 0)
            {
                copy = Pack(AlternateBase + part * PacksPerBlock + extras / Frames,
                    Math.Min(Frames, Block / period - extras));
                packs.Add(copy.PackId, copy);
            }
            rows[used++] = new(copy.PackId, Frame(key, extras++ % Frames));
        }
        var image = IndexSegment.Create(rows.AsSpan(0, used), packs, store.Limits);
        Check(store.Put(image), "Unexpected existing segment.");
        return image.Descriptor;
    }

    private static object Scale(string path)
    {
        var store = new IndexStore(path, Policy);
        var slots = new List<SegmentSlot>();
        var samples = new List<object>();
        var rows = new RebuiltLocation[Block];
        var total = Stopwatch.StartNew();
        double? projectedMs = null;
        foreach (int target in new[] { 2, 20, 200 })
        {
            int initial = slots.Count;
            var clock = new Timer();
            while (slots.Count < target) slots.Add(new(1, Write(store, rows, slots.Count)));
            var generated = IndexCatalog.Create(slots.ToArray(), null, Policy);
            store.Put(generated);
            var build = clock.Stop();
            var before = Memory.Read();
            clock = new Timer();
            var catalog = store.OpenCatalog(generated.Id);
            var open = clock.Stop();
            var inventory = Inventory(store, catalog);
            var points = Points(store, catalog);
            object[] local = [Batch(store, catalog, 1000), Batch(store, catalog, 10_000),
                Batch(store, catalog, 1_000_000)];
            var spread = Batch(store, catalog, 1000, spread: true);
            samples.Add(new
            {
                inventory, newKeys = (target - initial) * Block, build, open,
                before, points, local, spread, after = Memory.Read()
            });
            if (target == 20)
            {
                projectedMs = total.Elapsed.TotalMilliseconds + 10 * (build.Ms + spread.Cost.Ms) + 5000;
                if (projectedMs > 90_000) break;
            }
        }
        return new { samples, projectedMs, elapsedMs = total.Elapsed.TotalMilliseconds };
    }

    private static List<object> Copies(string path)
    {
        var rows = new RebuiltLocation[Block + Block / 10];
        var samples = new List<object>();
        foreach (int period in new[] { 0, 1000, 100, 10 })
        {
            var store = new IndexStore(Path.Combine(path, $"copy-{period}"), Policy);
            var clock = new Timer();
            var generated = IndexCatalog.Create([new(1, Write(store, rows, 0, period)),
                new(1, Write(store, rows, 1, period))], null, Policy);
            store.Put(generated);
            var cost = clock.Stop();
            var catalog = store.OpenCatalog(generated.Id);
            var inventory = Inventory(store, catalog);
            var admission = Admission(store, catalog);
            var batch = Batch(store, catalog, 1_000_000, copyPeriod: period);
            samples.Add(new { period, cost, inventory, admission, batch, memory = Memory.Read() });
        }
        return samples;
    }

    // One physically stored fragment in the worst pack-table projection.
    // The other 1,999 ranges are absent. Do not select this as a generation.
    private static object Fanout(string path)
    {
        const int n = 250_000;
        var store = new IndexStore(path, Policy);
        var clock = new Timer();
        var rows = new RebuiltLocation[Block];
        var packs = new Dictionary<PackId, PackDescriptor>(n);
        for (int i = 0; i < n; ++i)
        {
            var pack = Pack(i, Frames);
            packs.Add(pack.PackId, pack);
            rows[i] = new(pack.PackId, Frame(Key(999_500_000 + i), Frames - 2));
            rows[i + n] = new(pack.PackId, Frame(Key(999_750_000 + i), Frames - 1));
        }
        var image = IndexSegment.Create(rows, packs, Policy);
        Check(store.Put(image), "Unexpected prior fan-out segment.");
        var build = clock.Stop();
        var descriptor = image.Descriptor;
        clock = new Timer();
        var segment = store.OpenSegment(descriptor);
        var open = clock.Stop();
        for (int i = 0; i < Block; ++i)
        {
            var key = Key(999_500_000 + i);
            var hit = segment.Locate(key);
            Check(hit.Count == 1 && segment.PackForRow(hit.Primary) == Pack(i % n, Frames)
                && segment.Frame(hit.Primary) == Frame(key, 3998 + i / n), "Sparse fan-out mismatch.");
        }
        return new
        {
            build, open, verified = Block, descriptor.Keys, descriptor.Packs,
            bytes = new FileInfo(store.PathOf(descriptor.Id)).Length, segment = descriptor.Id.Value.ToHexLower()
        };
    }
}
