using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

// Closed synthetic workload. Logical occurrences and physically distinct locations
// are deliberately separate. Never infer membership by listing a repository.
internal static class V1Lifecycle
{
    private const int Width = 8;
    private static HashSuiteId Suite => HashSuiteIds.Sha256V1;

    internal static async Task<object> RunAsync(string[] args)
    {
        if (args is not [_, var root, var n, var q] ||
            !int.TryParse(n, out int unique) || unique is < 2 or > 10_000_000 ||
            !int.TryParse(q, out int lookups) || lookups < unique || lookups > 100_000_000 || lookups % unique != 0)
            throw new ArgumentException("Expected 2..10M unique keys and a multiple of that count up to 100M.");
        if (Directory.Exists(root)) throw new IOException("Use a fresh private directory.");
        Directory.CreateDirectory(root);
        var limits = new RepositoryLimits
        {
            Index = new() { MaxSegmentLocations = 250_000, MaxViewBytes = 128 << 20, MaxTemporaryBytes = 2L << 30 }
        };
        var store = new RepositoryStore(root, limits);
        var phases = new List<object>();
        using var process = Process.GetCurrentProcess();
        long started = Stopwatch.GetTimestamp(), previous = started;
        void Record(string phase, RepositoryReadView? view = null)
        {
            long now = Stopwatch.GetTimestamp();
            process.Refresh();
            phases.Add(new
            {
                phase, elapsedMs = Stopwatch.GetElapsedTime(previous, now).TotalMilliseconds, peak = process.PeakWorkingSet64,
                sequence = view?.Generation.Head.Sequence, generation = view?.Generation.Head.Id.Value.ToHexLower(),
                root = view?.Root.Id.Value.ToHexLower(), locations = view?.Root.Locations,
                catalog = view?.Generation.Catalog.Value.ToHexLower()
            });
            previous = now;
        }

        int block = Math.Min(50_000, unique / 2);
        var packs = new PackDescriptor[(unique + block - 1) / block];
        var bytes = new byte[Width];
        for (int p = 0; p < packs.Length; ++p)
        {
            var id = V1Scale.Id("lifecycle-" + unique.ToString(System.Globalization.CultureInfo.InvariantCulture), p);
            using var stream = PublicationFiles.Create(Path.Combine(root, id.Value.ToHexLower() + ".pack"));
            using var writer = PackWriter.ForFixture(stream, Suite, limits.Index.Pack, 32L << 20, id);
            int count = Math.Min(block, unique - p * block);
            for (int i = 0; i < count; ++i)
            {
                WriteInt64LittleEndian(bytes, p * block + i);
                await writer.AppendAsync(PackInput.Raw(bytes, Key(bytes), limits.Index.Pack));
            }
            packs[p] = await writer.CompleteAsync();
        }
        Record("create");

        var first = await store.PublishAsync("main", null, packs[..^1], maxAttempts: 1);
        var pinned = store.Open(first.Head);
        Check(first.Changed && first.Head.Sequence == 1 && pinned.Root.Locations == unique - packs[^1].FrameCount);
        Record("publish", pinned);
        var next = await store.PublishAsync("main", first.Head, [packs[^1]], maxAttempts: 1);
        var appended = store.Open("main");
        Check(next.Changed && next.Head.Sequence == 2 && appended.Generation.Head == next.Head && appended.Root.Locations == unique);
        Record("append", appended);
        Check(pinned.Locate(Key(bytes)).Length == 0);
        Check((await appended.ReadAsync(Key(bytes), Width)).AsSpan().SequenceEqual(bytes));
        Record("read", appended);

        var compact = await store.CompactAsync("main", next.Head, maxAttempts: 1);
        var stable = store.Open("main");
        Check(compact.Changed && compact.Head.Sequence == 3 && stable.Generation.Head == compact.Head &&
            stable.Root.Id == appended.Root.Id);
        Check((await stable.ReadAsync(Key(bytes), Width)).AsSpan().SequenceEqual(bytes));
        Record("compact", stable);

        // Fault injection in the worker's own namespace only. Preserve the old image for inspection.
        Directory.Move(Path.Combine(root, "idx-" + stable.Generation.IndexSpace.ToHexLower()), Path.Combine(root, "offline"));
        store = new RepositoryStore(root, limits);
        try
        {
            _ = store.Open("main");
            throw new InvalidDataException("A fresh open accepted a missing index.");
        }
        catch (DirectoryNotFoundException) { }
        var rebuilt = await store.RebuildAsync("main", compact.Head, maxAttempts: 1);
        var view = new RepositoryStore(root, limits).Open("main");
        Check(rebuilt.Changed && rebuilt.Head.Sequence == 4 && view.Generation.Head == rebuilt.Head &&
            view.Generation.IndexSpace != stable.Generation.IndexSpace && view.Root.Id == stable.Root.Id);
        Record("recover", view);
        await view.VerifyAsync();
        Record("scrub", view);

        string path = Path.Combine(root, "restored.bin");
        int repeats = lookups / unique;
        using (var output = PublicationFiles.Create(path))
        {
            for (int p = 0; p < packs.Length; ++p)
                await RestoreBlockAsync(view, packs[p], p * block, repeats, output);
        }
        Record("restore", view);
        using var input = File.OpenRead(path);
        Check(input.Length == (long)Width * lookups);
        byte[] expected = new byte[block * Width], actual = new byte[block * Width];
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        for (int p = 0; p < packs.Length; ++p)
        {
            int length = packs[p].FrameCount * Width;
            for (int i = 0; i < packs[p].FrameCount; ++i)
                WriteInt64LittleEndian(expected.AsSpan(Width * i), p * block + i);
            for (int repeat = 0; repeat < repeats; ++repeat)
            {
                input.ReadExactly(actual.AsSpan(0, length));
                Check(expected.AsSpan(0, length).SequenceEqual(actual.AsSpan(0, length)));
                digest.AppendData(actual, 0, length);
            }
        }
        Record("compare", view);
        return new
        {
            runtime = Environment.Version.ToString(), unique, lookups, repeats, packCount = packs.Length,
            packBytes = view.Root.PhysicalBytes, restoredBytes = input.Length, sha256 = Convert.ToHexStringLower(digest.GetHashAndReset()),
            elapsedMs = Stopwatch.GetElapsedTime(started).TotalMilliseconds, phases
        };
    }

    private static async Task RestoreBlockAsync(RepositoryReadView view, PackDescriptor pack, int start,
        int repeats, FileStream output)
    {
        int count = pack.FrameCount;
        var keys = new ChunkObjectKey[count];
        int[] positions = new int[count];
        byte[] bytes = new byte[Width];
        for (int i = 0; i < count; ++i)
        {
            WriteInt64LittleEndian(bytes, start + i);
            keys[i] = Key(bytes);
            positions[i] = i;
        }
        Array.Sort(keys, positions, Comparer<ChunkObjectKey>.Create(IndexOrder.Compare));
        int seen = 0;
        var hits = new IndexHit[count];
        void Accept(int query, IndexHit hit)
        {
            Check(query == seen++ && hit.Pack == pack && hit.Frame.Key == keys[query] &&
                hit.Frame.Ordinal == positions[query] && hit.Frame.RawLength == Width &&
                hit.Frame.Encoding == PackEncoding.Raw && hit.Frame.StoredLength == Width);
            if (hits[hit.Frame.Ordinal].Frame.RawLength == 0) hits[hit.Frame.Ordinal] = hit;
            else Check(hits[hit.Frame.Ordinal].Frame == hit.Frame);
        }

        // Resolve every logical occurrence. Verify and read the payload once per distinct
        // physical address, then replay only private bytes under the same pinned reader.
        using var reader = await view.OpenPackAsync(pack.PackId);
        byte[] restored = new byte[Width * count];
        view.BatchLocate(keys, Accept);
        Check(seen == count);
        for (int i = 0; i < count; ++i)
        {
            var frame = await reader.ReadAsync(hits[i], Width);
            frame.CopyTo(restored, Width * i);
        }
        output.Write(restored);
        for (int repeat = 1; repeat < repeats; ++repeat)
        {
            seen = 0;
            view.BatchLocate(keys, Accept);
            Check(seen == count);
            output.Write(restored);
        }
    }

    private static ChunkObjectKey Key(ReadOnlySpan<byte> raw) =>
        new(Suite, new ChunkId(Hash256.FromBytes(SHA256.HashData(raw))));

    private static void Check(bool success)
    {
        if (!success) throw new InvalidDataException("Repository lifecycle invariant failed.");
    }
}
