using System.Diagnostics;
using System.Globalization;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    // Bounded-disk scale probe. The generated GIC is for this probe only.
    // It is never published. A rolled-out segment is regenerated on demand.
    internal static object Billion(string[] args)
    {
        int count = int.Parse(args[2], CultureInfo.InvariantCulture);
        if (count is < 1 or > 2000) throw new ArgumentOutOfRangeException(nameof(args));
        if (Directory.Exists(args[1]) || File.Exists(args[1])) throw new IOException("Use a fresh directory.");
        var metrics = new IndexReadMetrics();
        var limits = Policy with { ReadMetrics = metrics };
        var store = new IndexStore(args[1], limits);
        var started = DateTimeOffset.UtcNow;
        var total = Stopwatch.StartNew();
        var clock = new Timer();
        var slots = new SegmentSlot[count];

        // All local ranks use the same ordinal, extent, encoding and checksum
        // columns. Use the real writer for the template, then relocate every
        // key and descriptor in each subsequent synthetic image before sealing.
        var first = Write(store, new RebuiltLocation[Block], 0);
        var image = File.ReadAllBytes(store.PathOf(first.Id));
        slots[0] = new(1, first);
        for (int i = 1; i < count; ++i)
        {
            Relocate(i);
            var id = new SegmentId(IndexWire.Seal(image));
            slots[i] = new(1, first with
            {
                Id = id, First = Token(i * Block, 0), Last = Token((i + 1) * Block - 1, 0)
            });
        }
        var generation = IndexCatalog.Create(slots, null, limits);
        store.Put(generation);
        var seal = clock.Stop();
        var catalog = store.OpenCatalog(generation.Id);
        Check(catalog.Locations == (long)count * Block, "Wrong catalog size.");

        void Relocate(int slot)
        {
            for (int i = 0; i < Block; ++i)
                Token(slot * Block + i, 0).CopyTo(image.AsSpan(IndexWire.Header + 32 * i));
            int table = image.Length - IndexWire.Footer - IndexWire.PackBytes * PacksPerBlock;
            for (int p = 0; p < PacksPerBlock; ++p)
                IndexWire.PackRow(image.AsSpan(table + p * IndexWire.PackBytes), Pack(slot * PacksPerBlock + p, Frames));
        }

        // Every segment passes through a real file and production full-image
        // authentication. Keep only the first, middle and last for replay.
        // Never install a head or infer physical media bandwidth from this.
        int nextSlot = 0;
        long generatedBytes = image.Length;
        Stream Open(int slot)
        {
            Check(slot == nextSlot++, "Unexpected segment access pattern.");
            var id = catalog.Entries[slot].Segment.Id;
            if (slot == 0) return store.OpenImage(id);
            Relocate(slot);
            id.Value.CopyTo(image.AsSpan(image.Length - IndexWire.Footer));
            string path = store.PathOf(id);
            using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write)) file.Write(image);
            generatedBytes += image.Length;
            return slot == count / 2 || slot == count - 1
                ? store.OpenImage(id)
                : new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, FileOptions.DeleteOnClose);
        }

        // Include interior misses, both inclusive boundaries, and a miss
        // between consecutive segments (after the final key for the last).
        int[] ranks = [0, 0, Frames - 1, Frames, Block / 2, Block / 2, Block - 1, Block - 1];
        var queries = new ChunkObjectKey[count * ranks.Length];
        for (int i = 0; i < queries.Length; ++i)
            queries[i] = Key(Rank(i), Miss(i));
        int Rank(int i) => i / ranks.Length * Block + ranks[i % ranks.Length];
        bool Miss(int i) => i % ranks.Length is 1 or 5 or 7;

        // Commit to the ordered outputs for a separate Python oracle.
        using var witness = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        int next = 0, hits = 0;
        var view = new GlobalIndex(limits, catalog, Open);
        clock = new Timer();
        view.BatchLocate(queries, (i, hit) =>
        {
            while (next < queries.Length && Miss(next)) ++next;
            Check(i == next++, "Wrong output position.");
            int rank = Rank(i);
            Check(hit == new IndexHit(Pack(rank / Frames, Frames), Frame(queries[i], rank % Frames)),
                "Wrong direct address.");
            Span<byte> row = stackalloc byte[138];
            WriteInt32LittleEndian(row, i);
            hit.Frame.Key.ChunkId.Value.CopyTo(row[4..]);
            IndexWire.PackRow(row[36..], hit.Pack);
            WriteInt32LittleEndian(row[112..], hit.Frame.Ordinal);
            WriteInt64LittleEndian(row[116..], hit.Frame.Offset);
            WriteInt32LittleEndian(row[124..], hit.Frame.RawLength);
            WriteInt32LittleEndian(row[128..], hit.Frame.StoredLength);
            WriteUInt32LittleEndian(row[132..], hit.Frame.Crc32C);
            WriteUInt16LittleEndian(row[136..], (ushort)hit.Frame.Encoding);
            witness.AppendData(row);
            ++hits;
        });
        var replay = clock.Stop();
        Check(next == queries.Length - 1 && hits == count * 5, "Incomplete output.");
        Check(nextSlot == count && view.SegmentsOpened == count && generatedBytes == view.BytesOpened &&
            metrics.ImageBytes == generatedBytes && metrics.ParsedBytes == generatedBytes, "Missing verification.");
        var finish = Memory.Read();
        Check(view.MaximumResidentBytes == image.Length && finish.Peak <= 1L << 30, "Resource gate failed.");
        return new
        {
            started, runtime = Environment.Version.ToString(), segments = count, keys = catalog.Locations,
            packRows = count * PacksPerBlock, packTableBytes = count * PacksPerBlock * IndexWire.PackBytes,
            catalog = catalog.Id.Value.ToHexLower(), catalogBytes = catalog.Bytes, generatedBytes,
            logicalIndexBytes = generatedBytes + catalog.Bytes, retainedFiles = Directory.GetFiles(args[1], "*.gix").Length,
            queries = queries.Length, hits, misses = queries.Length - hits, view.MaximumResidentBytes,
            view.SegmentsOpened, view.BytesOpened, metrics.ImageBytes, metrics.ParsedBytes,
            outputSha256 = Convert.ToHexStringLower(witness.GetHashAndReset()),
            frequency = Stopwatch.Frequency, metrics.HashTicks, metrics.StructureTicks, metrics.OpenTicks,
            metrics.ReadTicks, seal, replay, finish, elapsedMs = total.Elapsed.TotalMilliseconds
        };
    }
}
