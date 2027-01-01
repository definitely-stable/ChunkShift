#if HAS_CATALOG
using System.Diagnostics;
using System.Globalization;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Tests;

namespace ChunkShift.Repository.VerificationLab;

// Exercise a real HTTP/1.1 origin with no injected delay or per-chunk
// metadata requests. The pinned direct index, publication and outputs are local.
internal static class RangeTrial
{
    private static readonly int[] Modes = [-2, -1, 0, 16, 64, 256, 1024];
    private const int Size = 96 << 10;
    private const int Count = 32;
    private const int Gap = 8192;
    private const int Parallelism = 2;

    private sealed record Work(string Name, ChunkSlice[] Slices, byte[] Expected, string Digest);
    private sealed record ObjectData(RangePack Pack, string Name, byte[] Bytes);

    private static Work Request(string name, int[] order, byte[][] data, ChunkObjectKey[] keys)
    {
        using var expected = new MemoryStream();
        var slices = new List<ChunkSlice>();
        foreach (int i in order)
        {
            int offset = (i * 43) % 79, length = Size - offset - i * 17;
            slices.Add(new(keys[i], Size, offset, length, (int)expected.Length));
            expected.Write(data[i], offset, length);
        }
        byte[] bytes = expected.ToArray();
        return new(name, slices.ToArray(), bytes, Convert.ToHexStringLower(SHA256.HashData(bytes)));
    }

    internal static async Task RunAsync(bool probe)
    {
        var temp = Directory.CreateTempSubdirectory("range-trial-");
        try { await RunAsync(temp.FullName, probe); }
        finally { temp.Delete(true); }
    }

    private static async Task RunAsync(string directory, bool probe)
    {
        var suite = HashSuiteIds.Sha256V1;
        var random = new Random(148);
        var data = new byte[Count][];
        for (int i = 0; i < Count; ++i)
        {
            byte[] frame = data[i] = new byte[Size];
            random.NextBytes(frame);
            if ((i & 1) != 0)
                for (int at = Size / 4; at < Size; at += Size / 4)
                    frame.AsSpan(0, Size / 4).CopyTo(frame.AsSpan(at));
        }
        var keys = data.Select(frame => new ChunkObjectKey(suite, ChunkDigest.Hash(suite, frame))).ToArray();
        Work[] work =
        [
            Request("sparse", [0, 5, 11, 15, 19, 25, 30, 0, 15, 31], data, keys),
            Request("mixed", [0, 1, 2, 3, 7, 9, 10, 11, 15, 16, 17, 18, 19, 25, 28, 29, 30, 31, 9, 1, 19, 30, 2], data, keys)
        ];
        // First two sources contain disjoint halves. The third is a complete
        // alternative. Caller priority is independent of random physical IDs.
        async Task<PackDescriptor> Ingest(int from, int count)
        {
            using var ingest = new PackIngest(directory, new() { CompressionLevel = 3 });
            for (int i = from; i < from + count; ++i) await ingest.AppendAsync(data[i], keys[i]);
            return (await ingest.CompleteAsync()).Packs.Single();
        }
        PackDescriptor[] packs = [await Ingest(0, Count / 2), await Ingest(Count / 2, Count / 2), await Ingest(0, Count)];
        var limits = new RepositoryLimits { Index = new() { Pack = new() { AcceleratedCrc = true } } };
        var store = new RepositoryStore(directory, limits);
        var pinned = (await store.PublishAsync("main", null, packs)).Head;
        var direct = store.Open(pinned);
        var objects = packs.Select((p, i) => new ObjectData(new(pinned.Id.Value, p.PackId.Value,
            p.PackDigest.Value, p.HashSuite, p.PhysicalBytes, p.FrameCount), $"pack{i}",
            File.ReadAllBytes(Path.Combine(directory, p.PackId.Value.ToHexLower() + ".pack")))).ToArray();
        foreach (var pack in packs) File.Delete(Path.Combine(directory, pack.PackId.Value.ToHexLower() + ".pack"));
        var routes = objects.ToDictionary(o => o.Name, o => o.Bytes, StringComparer.Ordinal);
        var full = objects[^1];
        var locations = keys.Select(k => direct.Locate(k).Single(h => h.Pack == packs[^1]).Frame).ToArray();
        if (locations.Count(f => f.Encoding == PackEncoding.ZstdSingleChunk) != Count / 2)
            throw new InvalidDataException("Expected mixed physical encodings.");
        if (!probe)
        {
            Console.Error.WriteLine($"full {full.Pack.Bytes} {full.Pack.Digest.ToHexLower()}");
            Console.Error.WriteLine($"stored {string.Join(',', locations.Select(f => f.StoredLength))}");
            Console.Error.WriteLine($"halves {objects[0].Pack.Digest.ToHexLower()} {objects[1].Pack.Digest.ToHexLower()}");
        }
        var anchors = new Dictionary<int, TrustedBlockRoot>();
        foreach (int block in Modes.Where(m => m > 0))
        {
            var proof = await RangeOutboard.BuildAsync(new MemoryStream(full.Bytes), full.Pack.Id,
                full.Pack.Digest, full.Pack.Bytes, block << 10);
            routes.Add($"proof{block}", proof.Export());
            anchors.Add(block, proof.Anchor);
            if (!probe) Console.Error.WriteLine($"root{block} {proof.Anchor.Root.ToHexLower()}");
        }

        static string Tag(string name) => $"\"{name}-v1\"";
        await using var server = new RangeLoopback((request, stream, ct) =>
        {
            string path = request.Line.Split(' ')[1][1..];
            return RangeLoopback.RespondAsync(request, stream, routes[path], Tag(path), "immutable-v1", ct);
        });

        async Task Pair(Work request, int mode, int sample, int position)
        {
            var origin = server.Uri;
            using var http = new HttpRangeSource(new Uri(origin, full.Name), Tag(full.Name), "immutable-v1", Parallelism);
            RangeRead Read(string path) => http.Bind(new Uri(origin, path), Tag(path), "immutable-v1");
            var buffer = new byte[request.Expected.Length];
            VerifiedRangeReader? reader = null;
            int keep = 0;
            foreach (string phase in new[] { "first", "repeat" })
            {
                Array.Fill(buffer, (byte)0xab);
                using var output = new MemoryStream(buffer);
                int prior = server.Requests, connections = server.Connections, sends = http.Requests;
                long bytes = http.ReceivedBytes;
                long allocated = GC.GetTotalAllocatedBytes(precise: true);
                var cpu = Environment.CpuUsage.TotalTime;
                long start = Stopwatch.GetTimestamp();
                double proofMs = 0;
                if (reader == null)
                {
                    RangeOutboard? proof = null;
                    if (mode > 0)
                    {
                        proof = await RangeOutboard.FetchAsync(anchors[mode], Read($"proof{mode}"));
                        keep = proof.ProofBytes;
                        proofMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                    }
                    var sources = mode < 0
                        ? objects.Select(o => new RangeEndpoint(o.Pack, Read(o.Name))).ToArray()
                        : [new RangeEndpoint(full.Pack, http.ReadAsync, proof)];
                    reader = VerifiedRangeReader.FromCatalog(directory, pinned, limits, sources,
                        new(Parallelism, Gap, PrimaryOnly: mode == -2, RequireProof: mode > 0));
                }
                double setup = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                var result = await reader.RestoreAsync(request.Slices, output);
                double elapsed = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                double cpuMs = (Environment.CpuUsage.TotalTime - cpu).TotalMilliseconds;
                allocated = GC.GetTotalAllocatedBytes(precise: true) - allocated;
                int proofBytes = phase == "first" ? keep : 0;
                int gets = server.Requests - prior;
                if (result.OutputBytes != request.Expected.Length || output.Position != request.Expected.Length ||
                    !buffer.AsSpan().SequenceEqual(request.Expected) || result.RejectedPacks.Length > 0 ||
                    result.Packs != (mode == -2 ? 2 : 1) || result.UniqueFrames != request.Slices.Select(s => s.Key).Distinct().Count() ||
                    http.Retries != 0 || http.PeakConcurrency > Parallelism || gets != http.Requests - sends ||
                    result.Ranges + (proofBytes > 0 ? 1 : 0) != gets ||
                    result.TransferBytes + proofBytes != http.ReceivedBytes - bytes ||
                    result.AuthenticatedBytes != (mode > 0 ? result.TransferBytes : 0))
                    throw new InvalidDataException("Unverified or unexpected transfer.");
                if (sample == 0) continue;
                double firstMs = setup + result.FirstVerified.TotalMilliseconds;
                Console.WriteLine(string.Create(CultureInfo.InvariantCulture,
                    $"{request.Name}\t{sample}\t{position}\t{mode}\t{phase}\t{request.Slices.Length}\t{result.UniqueFrames}\t" +
                    $"{result.OutputBytes}\t{result.Packs}\t{result.Ranges}\t{gets}\t{server.Connections-connections}\t" +
                    $"{http.PeakConcurrency}\t{http.Retries}\t{result.TransferBytes}\t{result.AuthenticatedBytes}\t{proofBytes}\t" +
                    $"{keep}\t{proofMs:F6}\t{setup:F6}\t{firstMs:F6}\t{elapsed:F6}\t{cpuMs:F6}\t{allocated}\t{request.Digest}"));
            }
        }

        if (!probe) Console.WriteLine("work\tsample\tposition\tmode\tphase\tslices\tunique\tlogical\tpacks\tranges\t" +
            "gets\tconnections\tpeak\tretries\tpayload\tauthenticated\tproof\tcached\tproof_ms\tsetup_ms\tfirst_ms\t" +
            "total_ms\tcpu_ms\tallocated\tsha256");
        foreach (var request in work)
        {
            foreach (int mode in Modes) await Pair(request, mode, 0, 0);
            if (probe) continue;
            for (int sample = 0; sample < Modes.Length; ++sample)
                for (int position = 0; position < Modes.Length; ++position)
                    await Pair(request, Modes[(sample + position) % Modes.Length], sample + 1, position + 1);
        }
        if (probe) Console.WriteLine("authenticated HTTP ranges pass");
    }
}
#endif
