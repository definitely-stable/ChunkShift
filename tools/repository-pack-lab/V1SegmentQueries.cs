using System.Diagnostics;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    private static object Points(IndexStore store, IndexCatalog catalog)
    {
        var view = new GlobalIndex(store, catalog);
        var key = Key(0);
        var timer = new Timer();
        var first = view.Locate(key);
        var emptyView = timer.Stop();
        Check(first.Length == 1 && first[0] == new IndexHit(Pack(0, Frames), Frame(key, 0)), "Cold point.");
        // Warm the same image, including a miss inside its range.
        Check(view.Locate(Key(0, true)).Length == 0, "Point miss.");
        var ticks = new long[256];
        for (int i = 0; i < ticks.Length; ++i)
        {
            int rank = i * 7919 % Block;
            bool absent = i % 4 == 3;
            key = Key(rank, absent);
            long start = Stopwatch.GetTimestamp();
            var hits = view.Locate(key);
            ticks[i] = Stopwatch.GetTimestamp() - start;
            Check(absent ? hits.Length == 0 : hits.Length == 1 &&
                hits[0] == new IndexHit(Pack(rank / Frames, Frames), Frame(key, rank % Frames)), "Warm point.");
        }
        Check(view.SegmentsOpened == 1, "Point cache reopened its image.");
        return new
        {
            emptyView, ticks, frequency = Stopwatch.Frequency, view.MaximumResidentBytes,
            view.SegmentsOpened, view.BytesOpened
        };
    }

    private sealed record BatchSample(int Queries, int Hits, Cost Cost, long SegmentsOpened,
        long BytesOpened, long MaximumResidentBytes);

    // Time checked end-to-end resolution. Prebuild sorted queries. The sink
    // consumes full descriptors and coordinates without retaining output rows.
    private static BatchSample Batch(IndexStore store, IndexCatalog catalog, int count,
        bool spread = false, int copyPeriod = -1)
    {
        int perSegment = count / catalog.Entries.Length;
        var queries = new ChunkObjectKey[count];
        for (int i = 0; i < count; ++i) queries[i] = Key(Rank(i), Miss(i));
        var view = new GlobalIndex(store, catalog);
        int next = 0, hits = 0;
        bool alternate = false;
        var clock = new Timer();
        view.BatchLocate(queries, (i, hit) =>
        {
            while (next < count && Miss(next)) ++next;
            Check(i == next, "Missing or unexpected query output.");
            int rank = Rank(i);
            int number = rank / Frames, ordinal = rank % Frames, length = Frames;
            if (alternate)
            {
                int extra = rank % Block / copyPeriod;
                number = AlternateBase + rank / Block * PacksPerBlock + extra / Frames;
                ordinal = extra % Frames;
                length = Math.Min(Frames, Block / copyPeriod - (extra - ordinal));
            }
            Check(hit.Pack == Pack(number, length) && hit.Frame == Frame(queries[i], ordinal),
                "Incorrect physical answer.");
            ++hits;
            alternate = !alternate && copyPeriod > 0 && rank % copyPeriod == 0;
            if (!alternate) ++next;
        });
        var cost = clock.Stop();
        while (next < count && Miss(next)) ++next;
        Check(next == count && !alternate && view.SegmentsOpened == (spread ? catalog.Entries.Length : 2),
            "Incomplete answer or unexpected image count.");
        return new(count, hits, cost, view.SegmentsOpened, view.BytesOpened, view.MaximumResidentBytes);

        bool Miss(int i) => spread ? i % perSegment == perSegment - 1 : copyPeriod < 0 && i % 4 == 3;

        int Rank(int i)
        {
            if (!spread) return (int)(i * 1_000_000L / count);
            int position = Math.Min(i % perSegment, perSegment - 2);
            return i / perSegment * Block + position * (Block - 1) / (perSegment - 2);
        }
    }
}
