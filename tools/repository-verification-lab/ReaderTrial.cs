using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using ChunkShift.Primitives;
#if HAS_CATALOG
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
#endif

namespace ChunkShift.Repository.VerificationLab;

internal static class ReaderTrial
{
    private const int Frames = 64;
    private const int Size = 64 * 1024;
    private const int Capacity = 16;
    private const int MaxBytes = 2 << 20;
    private static readonly VerificationBudget Budget = new(Capacity, MaxBytes);
    private static readonly RawPackReadLimits Limits = new(8 << 20, Frames, 68 * Frames, Size);
    private static readonly string[] Orders = ["BDC", "CDB", "DCB", "BCD", "CBD", "DBC"];

    private sealed class Reader(IDisposable owner, Func<ChunkObjectKey, ValueTask<byte[]>> read) : IDisposable
    {
        internal readonly VerifiedPackSession? Session = owner as VerifiedPackSession;
        internal ValueTask<byte[]> ReadAsync(ChunkObjectKey key) => read(key);
        public void Dispose() => owner.Dispose();
        internal static Reader Wrap(VerifiedPackSession session) => new(session, key => session.ReadAsync(key, Size));
    }

    private sealed record Fixture(string Format, string Suite, string Corpus, string Digest,
        long Physical, int[] Stored, byte[][] Data, ChunkObjectKey[] Keys, Func<char, Task<Reader>> Open);

    private static async Task<Fixture> BuildAsync(string directory, string format, bool blake)
    {
        var suite = blake ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        string algorithm = blake ? "blake3" : "sha256";
        var data = new byte[Frames][];
        var random = new Random(139);
        using var sha = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        for (int i = 0; i < Frames; ++i)
        {
            var bytes = new byte[Size];
            random.NextBytes(bytes);
            if (format == "zstd")
                for (int j = Size / 4; j < Size; j += Size / 4)
                    bytes.AsSpan(0, Size / 4).CopyTo(bytes.AsSpan(j));
            sha.AppendData(bytes);
            data[i] = bytes;
        }
        var generation = Hash256.FromBytes(sha.GetHashAndReset());
        var keys = data.Select(bytes => new ChunkObjectKey(suite, ChunkDigest.Hash(suite, bytes))).ToArray();
        if (keys.Distinct().Count() != Frames) throw new InvalidDataException("Repeated fixture key.");

#if HAS_CATALOG
        if (format == "zstd")
        {
            using var ingest = new PackIngest(directory, new() { CompressionLevel = 3 });
            for (int i = 0; i < Frames; i++) await ingest.AppendAsync(data[i], keys[i]);
            var pack = (await ingest.CompleteAsync()).Packs.Single();
            var limits = new RepositoryLimits { Index = new() { Pack = new() { AcceleratedCrc = true } } };
            var store = new RepositoryStore(directory, limits);
            var head = (await store.PublishAsync("main", null, [pack])).Head;
            var inspection = store.Open(head);
            int[] lengths = keys.Select(key =>
            {
                var location = inspection.Locate(key).Single().Frame;
                if (location.Encoding != PackEncoding.ZstdSingleChunk)
                    throw new InvalidDataException("Unexpected encoding.");
                return location.StoredLength;
            }).ToArray();

            async Task<Reader> CatalogAsync(char lane)
            {
                if (lane != 'B')
                    return Reader.Wrap(await VerifiedPackSession.OpenCatalogAsync(directory, head, pack.PackId,
                        limits, lane == 'C' ? Budget : default));
                var view = store.Open(head);
                var reader = await view.OpenPackAsync(pack.PackId);
                return new(reader, key => reader.ReadAsync(view.Locate(key).Single(), Size));
            }

            return new(format, algorithm, generation.ToHexLower(), pack.PackDigest.Value.ToHexLower(),
                pack.PhysicalBytes, lengths, data, keys, CatalogAsync);
        }
#endif
        if (format != "raw") throw new ArgumentException("This build requires raw.", nameof(format));
        string path = Path.Combine(directory, "raw.pack");
        RawPackDescriptor descriptor;
        await using (var output = File.Create(path))
        using (var writer = new PrivateRawPackWriter(output, new(8 << 20, 8 << 20, Frames, 68 * Frames), suite))
        {
            for (int i = 0; i < Frames; i++)
                if (await writer.AppendMemoryAsync(data[i], keys[i]) != RawPackPlacement.Append)
                    throw new InvalidDataException("Unexpected split.");
            descriptor = await writer.CompleteAsync();
        }

        async Task<Reader> RawAsync(char lane)
        {
            if (lane != 'B')
                return Reader.Wrap(await VerifiedPackSession.OpenLocalAsync(path, generation, descriptor, Limits,
                    lane == 'C' ? Budget : default));
            var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 1,
                FileOptions.Asynchronous | FileOptions.RandomAccess);
            try
            {
                var verified = await RawPackReader.VerifyWithCrcAsync(file, Limits, true, descriptor);
                return new(file, key => new ValueTask<byte[]>(verified.ReadFrameAsync(file, key, Size)));
            }
            catch
            {
                file.Dispose();
                throw;
            }
        }

        return new(format, algorithm, generation.ToHexLower(), descriptor.PackDigest.Value.ToHexLower(),
            descriptor.PhysicalBytes, Enumerable.Repeat(Size, Frames).ToArray(), data, keys, RawAsync);
    }

    // The ordinal schedule is deliberately reproducible across runtimes and independently
    // replayed by the Python audit. Every worker reads a different deterministic order.
    internal static int[] Schedule(int reader, string phase)
    {
        if (phase == "first") return Enumerable.Range(0, Frames).ToArray();
        uint state = 139u + (uint)reader + (phase == "mixed" ? 100u : 0u);
        var order = new int[phase == "hot" ? 384 : 128];
        for (int i = 0; i < order.Length; ++i)
        {
            state = unchecked(state * 1664525u + 1013904223u);
            order[i] = phase == "hot" ? Frames - Capacity + (int)(state >> 28) : (int)(state >> 26);
        }
        return order;
    }

    private static async Task ReadAsync(Reader reader, Fixture fixture, int[] order)
    {
        foreach (int i in order)
        {
            var actual = await reader.ReadAsync(fixture.Keys[i]);
            if (!actual.AsSpan().SequenceEqual(fixture.Data[i]))
                throw new InvalidDataException("Unexpected returned bytes.");
        }
    }

    private static async Task TogetherAsync(int count, Func<int, Task> work)
    {
        var start = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        async Task WorkerAsync(int i)
        {
            await start.Task;
            await work(i);
        }
        var workers = Enumerable.Range(0, count).Select(WorkerAsync).ToArray();
        start.SetResult();
        await Task.WhenAll(workers);
    }

    private static async Task MeasureAsync(Fixture f, int count, int sample, int position, char lane)
    {
        var readers = new Reader[count];
        using var process = Process.GetCurrentProcess();
        long lastVerified = 0, lastHits = 0, lastAvoided = 0;
        try
        {
            foreach (string phase in new[] { "open", "first", "hot", "mixed" })
            {
                bool opening = phase == "open";
                var orders = Enumerable.Range(0, count)
                    .Select(i => opening ? Array.Empty<int>() : Schedule(i, phase)).ToArray();
                int requests = orders.Sum(o => o.Length);
                long logical = (long)requests * Size;
                long stored = opening ? f.Physical * count : orders.Sum(o => o.Sum(i => (long)f.Stored[i]));
                long allocated = GC.GetTotalAllocatedBytes(precise: true);
                var cpu = Environment.CpuUsage.TotalTime;
                long start = Stopwatch.GetTimestamp();
                if (opening)
                    await TogetherAsync(count, async i => readers[i] = await f.Open(lane));
                else
                    await TogetherAsync(count, i => ReadAsync(readers[i], f, orders[i]));
                double ms = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                double cpuMs = (Environment.CpuUsage.TotalTime - cpu).TotalMilliseconds;
                allocated = GC.GetTotalAllocatedBytes(precise: true) - allocated;

                var hits = readers.Sum(r => r.Session?.Hits ?? 0);
                var verified = lane == 'B' ? lastVerified + logical : readers.Sum(r => r.Session!.VerifiedBytes);
                var avoided = readers.Sum(r => r.Session?.AvoidedBytes ?? 0);
                var retained = readers.Sum(r => r.Session?.RetainedBytes ?? 0);
                int entries = readers.Sum(r => r.Session?.Count ?? 0);
                if (verified - lastVerified + avoided - lastAvoided != logical ||
                    avoided - lastAvoided != Size * (hits - lastHits) ||
                    readers.Any(r => r.Session?.RetainedBytes > MaxBytes || r.Session?.Count > Capacity))
                    throw new InvalidDataException("Incorrect verification accounting or retention.");
                process.Refresh();
                var rss = process.WorkingSet64;
                long live = phase == "mixed" ? GC.GetTotalMemory(forceFullCollection: true) : 0;
                GC.KeepAlive(readers);
                if (sample > 0)
                    Console.WriteLine(string.Create(CultureInfo.InvariantCulture,
                        $"{f.Format}\t{f.Suite}\t{count}\t{sample}\t{position}\t{lane}\t{phase}\t{requests}\t{logical}\t{stored}\t" +
                        $"{ms:F6}\t{cpuMs:F6}\t{allocated}\t{rss}\t{live}\t{hits - lastHits}\t{verified - lastVerified}\t" +
                        $"{avoided - lastAvoided}\t{entries}\t{retained}\t{f.Physical}\t{f.Corpus}\t{f.Digest}"));
                (lastHits, lastVerified, lastAvoided) = (hits, verified, avoided);
            }
        }
        finally
        {
            foreach (var reader in readers) reader?.Dispose();
        }
    }

    private static async Task ProbeAsync(bool native)
    {
        if (System.Runtime.CompilerServices.RuntimeFeature.IsDynamicCodeSupported == native)
            throw new InvalidOperationException("Unexpected execution mode.");
#if HAS_CATALOG
        string[] formats = ["raw", "zstd"];
#else
        string[] formats = ["raw"];
#endif
        foreach (var format in formats)
        foreach (bool blake in new[] { false, true })
        {
            var directory = Directory.CreateTempSubdirectory("verification-probe-");
            try
            {
                var f = await BuildAsync(directory.FullName, format, blake);
                using var reader = await f.Open('C');
                var state = reader.Session!;
                byte[] original = await reader.ReadAsync(f.Keys[0]);
                if (!original.AsSpan().SequenceEqual(f.Data[0])) throw new InvalidDataException("Miss differs.");
                original[0] ^= 1;
                await ReadAsync(reader, f, [0]);
                await state.ScrubAsync();
                if (state.Hits != 1 || state.AvoidedBytes != Size || state.VerifiedBytes != Size)
                    throw new InvalidDataException("Wrong verification state.");
                var restored = new byte[3 * Size];
                await state.RestoreWindowAsync(new RestoreRequest[]
                    { new(f.Keys[0], Size), new(f.Keys[1], Size), new(f.Keys[0], Size) }, restored);
                for (int i = 0; i < 3; ++i)
                    if (!restored.AsSpan(i * Size, Size).SequenceEqual(f.Data[i % 2]))
                        throw new InvalidDataException("Restore differs.");
                Console.WriteLine($"{format} {f.Suite} {f.Corpus} pass");
            }
            finally
            {
                directory.Delete(recursive: true);
            }
        }
    }

    private static async Task Main(string[] args)
    {
        Console.Error.WriteLine($"{RuntimeInformation.FrameworkDescription} {RuntimeInformation.ProcessArchitecture}");
#if HAS_RECONSTRUCTION
        if (args is ["plan"])
        {
            await PlanTrial.RunAsync();
            return;
        }
#endif
#if HAS_CATALOG
        if (args is ["ranges"])
        {
            await RangeTrial.RunAsync(probe: false);
            return;
        }
#endif
#if HAS_REFERENCE
        if (args is ["restore", string dataset, string corpus, string trace])
        {
            await RestoreTrial.RunAsync(dataset, corpus, trace);
            return;
        }
#endif
        if (args is ["probe", "aot" or "jit"])
        {
            await ProbeAsync(args[1] == "aot");
#if HAS_CATALOG
            await RangeTrial.RunAsync(probe: true);
#endif
            return;
        }
        if (args is ["ordinals"])
        {
            OrdinalTrial.Run(Console.Out);
            return;
        }
        if (args is not [string format] || format is not ("raw" or "zstd"))
            throw new ArgumentException("Expected raw, zstd (with #645), or ordinals.", nameof(args));

        Console.WriteLine("format\tsuite\treaders\tsample\tposition\tlane\tphase\trequests\tlogical_bytes\tpack_read_bytes\t" +
                          "wall_ms\tcpu_ms\talloc_bytes\trss_bytes\tlive_bytes\thits\tverified_bytes\tavoided_bytes\t" +
                          "entries\tretained_bytes\tphysical_bytes\tcorpus_sha256\tpack_sha256");
        foreach (bool blake in new[] { false, true })
        {
            var directory = Directory.CreateTempSubdirectory("verification-lab-");
            try
            {
                var fixture = await BuildAsync(directory.FullName, format, blake);
                Console.Error.WriteLine($"{fixture.Suite} {string.Join(',', fixture.Stored)}");
                foreach (int count in new[] { 1, 4 })
                {
                    foreach (char lane in Orders[0]) await MeasureAsync(fixture, count, 0, 0, lane);
                    for (int i = 0; i < Orders.Length; ++i)
                        for (int j = 0; j < Orders[i].Length; ++j)
                            await MeasureAsync(fixture, count, i + 1, j + 1, Orders[i][j]);
                }
            }
            finally
            {
                directory.Delete(recursive: true);
            }
        }
    }
}
