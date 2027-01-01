#if HAS_RECONSTRUCTION
using System.Buffers.Binary;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Globalization;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Tests;

namespace ChunkShift.Repository.VerificationLab;

// Deterministic corpus, private repository, real TCP. No provider credentials.
internal static class PlanTrial
{
    private sealed record Scenario(string Name, int Slots = 2, bool Local = false, bool Extra = false,
        bool Multipart = false, int Gap = 0, bool Mixed = false, bool First = false, bool PreferLocal = false,
        bool Throttle = false);

    private static readonly Scenario[] Cases =
    [
        new("local", Local: true), new("single"), new("single4", Slots: 4),
        new("merge", Gap: 256 << 10), new("batch", Multipart: true), new("batch4", Slots: 4, Multipart: true),
        new("primary", Extra: true, First: true), new("cover", Extra: true),
        new("mixed", Extra: true, Mixed: true), new("prefer", Extra: true, Mixed: true, PreferLocal: true),
        new("throttle", Multipart: true, Throttle: true)
    ];

    private const int Start = 37, TrimEnd = 73;
    private static readonly HashSuiteId Suite = HashSuiteIds.Sha256V1;
    private sealed record Piece(ChunkObjectKey Key, long Offset, byte[] Bytes);
    private sealed record Fixture(string Directory, RepositoryStore Store, RepositoryHead Strict, RepositoryHead Extra,
        Piece[] Pieces, byte[] Expected, PackDescriptor[] Packs, Dictionary<string, byte[]> Files);

    private static string PathFor(string directory, Hash256 id) => Path.Combine(directory, id.ToHexLower() + ".pack");
    private static string Tag(string name) => "\"" + name + "\"";

    private static byte[] Source()
    {
        var input = new byte[12 << 20];
        Span<byte> counter = stackalloc byte[4];
        for (int i = 0; i < input.Length; i += 32)
        {
            if (i / 4096 % 4 == 3) continue;
            BinaryPrimitives.WriteInt32LittleEndian(counter, i / 32);
            SHA256.HashData(counter, input.AsSpan(i, 32));
        }
        return input;
    }

    private static async Task<Fixture> BuildAsync(string directory)
    {
        var source = Source();
        await File.WriteAllBytesAsync(Path.Combine(directory, "seed"), source);
        List<Piece> rows = [];
        using (var stream = new MemoryStream(source))
            await ChunkScanner.ScanAsync(stream, (chunk, bytes, _) =>
            {
                if (chunk.Index >= 7 && rows.Count < 64 && chunk.Offset + bytes.Length < source.Length)
                    rows.Add(new(new(Suite, chunk.Id), chunk.Offset, bytes.ToArray()));
                return ValueTask.CompletedTask;
            }, new ChunkScanOptions { HashSuite = Suite });
        if (rows.Select(r => r.Key).Distinct().Count() != 64) throw new InvalidDataException("Corpus geometry.");

        var order = rows.Take(32).Concat(rows.Skip(13).Take(8));
        var logical = order.SelectMany(r => r.Bytes).ToArray();
        string csm = Path.Combine(directory, "logical.csm");
        using (var output = File.Create(csm))
        using (var content = new MemoryStream(logical))
            await ChunkManifest.CreateAsync(content, output, new() { HashSuite = Suite, IncludeBlockIndex = true });

        var limits = new RepositoryLimits { Index = new() { Pack = new() { AcceleratedCrc = true } } };
        var store = new RepositoryStore(directory, limits);
        var packs = new PackDescriptor[9];
        Dictionary<string, byte[]> files = [];
        var stored = new int[64];
        for (int slot = 0; slot < packs.Length; ++slot)
        {
            var id = new PackId(Hash256.FromBytes(Enumerable.Repeat((byte)(slot + 1), 32).ToArray()));
            string path = PathFor(directory, id.Value);
            using (var sink = File.Create(path))
            using (var writer = PackWriter.ForFixture(sink, Suite, limits.Index.Pack, 16 << 20, id))
            using (var encoder = new PackEncoder(limits.Index.Pack, 3))
            {
                var indices = slot == 8 ? Enumerable.Range(0, 32) :
                    Enumerable.Range(0, 4).SelectMany(j => new[] { slot + 8 * j, 32 + slot + 8 * j });
                foreach (int i in indices)
                {
                    var item = rows[i];
                    var frame = await writer.AppendAsync(encoder.Prepare(item.Bytes, item.Key));
                    if (stored[i] != 0 && stored[i] != frame.StoredLength)
                        throw new InvalidDataException("Inconsistent alternate lengths.");
                    stored[i] = frame.StoredLength;
                }
                packs[slot] = await writer.CompleteAsync();
            }
            files.Add(id.Value.ToHexLower(), await File.ReadAllBytesAsync(path));
        }
        var strict = await store.PublishAsync("strict", null, packs[..8], [csm]);
        var extra = await store.PublishAsync("extra", null, packs, [csm]);
        var expected = logical[Start..^TrimEnd];
        Console.WriteLine("source\t" + string.Join(',', rows.Select(r => r.Bytes.Length)) +
            "\t" + string.Join(',', stored) + "\t" + Convert.ToHexStringLower(SHA256.HashData(expected)));
        return new(directory, store, strict.Head, extra.Head, rows.ToArray(), expected, packs, files);
    }

    private static void CompareLookup(Fixture f, bool extra, bool reverse)
    {
        var keys = f.Pieces.Take(32).Select(r => r.Key).ToArray();
        Array.Sort(keys, IndexOrder.Compare);
        List<IndexHit>? reference = null;
        for (int i = 0; i < 2; ++i)
        {
            bool batch = (i == 1) != reverse;
            using var view = f.Store.Open(extra ? f.Extra : f.Strict);
            for (int phase = 0; phase < 2; ++phase)
            {
                var hits = new List<IndexHit>(64);
                long before = view.IndexBytesOpened;
                long start = Stopwatch.GetTimestamp();
                if (batch)
                    view.BatchLocate(keys, (_, hit) => hits.Add(hit));
                else
                    foreach (var key in keys) hits.AddRange(view.Locate(key));
                var elapsed = Stopwatch.GetElapsedTime(start);
                reference ??= hits;
                if (hits.Count != (extra ? 64 : 32) || !reference.SequenceEqual(hits))
                    throw new InvalidDataException("Point and batch lookup differ.");
                for (int key = 0; key < keys.Length; ++key)
                {
                    int target = Array.FindIndex(f.Pieces, p => p.Key == keys[key]);
                    var first = hits[key * (extra ? 2 : 1)];
                    if (first.Frame.Key != keys[key] || first.Pack != f.Packs[target % 8] ||
                        extra && hits[key * 2 + 1].Pack != f.Packs[8])
                        throw new InvalidDataException("Wrong primary or alternate.");
                }
                Console.WriteLine(FormattableString.Invariant(
                    $"lookup\t{extra}\t{reverse}\t{batch}\t{phase}\t{hits.Count}\t{view.IndexBytesOpened - before}\t{elapsed.Ticks}"));
            }
        }
    }

    internal static async Task RunAsync()
    {
        string directory = Directory.CreateTempSubdirectory("reconstruction-").FullName;
        try
        {
            var fixture = await BuildAsync(directory);
            for (int round = 0; round < 2; ++round)
            {
                CompareLookup(fixture, false, round != 0);
                CompareLookup(fixture, true, round != 0);
                foreach (var scenario in round == 0 ? Cases : Cases.Reverse())
                    await PairAsync(fixture, scenario, round);
            }
        }
        finally { Directory.Delete(directory, recursive: true); }
    }

    private static async Task RespondAsync(Fixture f, bool throttle, RangeLoopback.Request request,
        NetworkStream stream, CancellationToken ct)
    {
        await Task.Delay(2, ct);
        if (throttle && request.Number == 1)
        {
            await stream.WriteAsync("HTTP/1.1 429 Rate Limited\r\nContent-Length: 0\r\n\r\n"u8.ToArray(), ct);
            return;
        }

        string name = request.Line.Split(' ')[1].TrimStart('/');
        var bytes = f.Files[name];
        if (!request.Line.StartsWith("GET /", StringComparison.Ordinal) || request.Headers["If-Match"] != Tag(name))
            throw new InvalidDataException("Expected a pinned GET.");
        var ranges = RangeHeaderValue.Parse(request.Headers["Range"]).Ranges;
        if (ranges.Count == 1)
        {
            await RangeLoopback.RespondAsync(request, stream, bytes, Tag(name), null, ct);
            return;
        }
        using var buffer = new MemoryStream();
        foreach (var range in ranges.Reverse())
        {
            int from = checked((int)range.From!.Value);
            int to = checked((int)range.To!.Value);
            string part = FormattableString.Invariant(
                $"--chunks\r\nContent-Range: bytes {from}-{to}/{bytes.Length}\r\n\r\n");
            buffer.Write(Encoding.ASCII.GetBytes(part));
            buffer.Write(bytes.AsSpan(from, to - from + 1));
            buffer.Write("\r\n"u8);
        }
        buffer.Write("--chunks--\r\n"u8);
        string header = FormattableString.Invariant(
            $"HTTP/1.1 206 Partial Content\r\nContent-Type: multipart/byteranges; boundary=chunks\r\nETag: {Tag(name)}\r\nContent-Length: {buffer.Length}\r\n\r\n");
        await stream.WriteAsync(Encoding.ASCII.GetBytes(header), ct);
        await stream.WriteAsync(buffer.GetBuffer().AsMemory(0, checked((int)buffer.Length)), ct);
    }

    private static async Task PairAsync(Fixture f, Scenario scenario, int round)
    {
        var head = scenario.Extra ? f.Extra : f.Strict;
        using var view = f.Store.Open(head);
        using var windows = await ManifestWindows.OpenAsync(view, 0);
        if (windows.Manifest.ChunkCount != 40) throw new InvalidDataException("CSM occurrence count.");
        await using var server = new RangeLoopback((r, s, token) => RespondAsync(f, scenario.Throttle, r, s, token));
        long start = 0;
        var attempts = new ConcurrentQueue<(long At, HttpRangeAttempt Report)>();
        using var http = new HttpRangeSource(server.Uri, "\"fixture\"", maxConcurrency: scenario.Slots,
            observe: report => attempts.Enqueue((Stopwatch.GetElapsedTime(start).Ticks, report)));
        long localBytes = 0;
        int localReads = 0;
        RangeEndpoint Bind(RangePack pack)
        {
            if (scenario.Local || scenario.Mixed && f.Packs.Take(2).Any(p => p.PackId.Value == pack.Id))
            {
                async ValueTask Read(long offset, long total, Memory<byte> output, CancellationToken ct)
                {
                    using var file = File.OpenHandle(PathFor(f.Directory, pack.Id), FileMode.Open, FileAccess.Read,
                        FileShare.Read, FileOptions.Asynchronous | FileOptions.RandomAccess);
                    await RangeEndpoint.FromFile(pack, file).Read(offset, total, output, ct);
                    Interlocked.Add(ref localBytes, output.Length);
                    Interlocked.Increment(ref localReads);
                }
                return new(pack, Read);
            }
            string name = pack.Id.ToHexLower();
            return http.BindPack(pack, new Uri(server.Uri, "/" + name), Tag(name), multipart: scenario.Multipart);
        }

        int seeds = 0, cached = 0;
        void Observe(InputObservation observation)
        {
            if (observation.Status != InputStatus.Verified) return;
            if (observation.Kind == InputKind.Seed) ++seeds;
            else ++cached;
        }
        var keys = f.Pieces.Take(32).ToArray();
        using var seed = File.OpenHandle(Path.Combine(f.Directory, "seed"), FileMode.Open, FileAccess.Read);
        var extents = keys.Where((_, i) => i % 8 == 3).Select(p => new SeedExtent(p.Key, p.Offset, p.Bytes.Length)).ToArray();
        var cache = keys.Where((_, i) => i % 8 == 6).ToDictionary(p => p.Key, p => p.Bytes);
        ValueTask<InputRead> ReadCache(RestoreRequest request, int attempt, Memory<byte> data, CancellationToken ct)
        {
            ct.ThrowIfCancellationRequested();
            if (!cache.TryGetValue(request.Key, out var value)) return ValueTask.FromResult(new InputRead(InputStatus.NotFound));
            value.CopyTo(data);
            return ValueTask.FromResult(new InputRead(InputStatus.Supplied, value.Length));
        }
        RestoreInputs? inputs = scenario.Mixed ? new([
            RestoreInput.FromFile(InputKind.Seed, seed, extents), new(InputKind.ChunkCache, ReadCache)], Observe) : null;
        var policy = new FetchPolicy(Parallelism: scenario.Slots, GapBytes: scenario.Gap,
            PrimaryOnly: scenario.First, PreferLocal: scenario.PreferLocal);
        using var reader = VerifiedRangeReader.BindCatalog(f.Directory, head, view.Limits, Bind, policy);
        using var process = Process.GetCurrentProcess();
        for (int phase = 0; phase < 2; ++phase)
        {
            attempts.Clear();
            int gets = server.Requests, connections = server.Connections, retries = http.Retries;
            long entity = http.ReceivedBytes;
            localBytes = 0;
            seeds = cached = localReads = 0;
            using var output = new MemoryStream(f.Expected.Length);
            RangeResult? metrics = null;
            long allocations = GC.GetTotalAllocatedBytes(precise: true);
            var cpu = process.TotalProcessorTime;
            start = Stopwatch.GetTimestamp();
            var summary = await ManifestRestore.ToStreamAsync(windows, reader, Start, f.Expected.Length, output,
                inputs, observe: item => metrics = item);
            var total = Stopwatch.GetElapsedTime(start);
            cpu = process.TotalProcessorTime - cpu;
            allocations = GC.GetTotalAllocatedBytes(precise: true) - allocations;
            if (metrics == null || !output.GetBuffer().AsSpan(0, checked((int)output.Length)).SequenceEqual(f.Expected) ||
                summary.Windows != 1 || summary.Rejections != 0 || summary.Occurrences != 40 || summary.WindowKeys != 32 ||
                summary.InputHits != seeds + cached || server.Requests - gets != attempts.Count)
                throw new InvalidDataException("Restore differs from reference.");
            string trace = string.Join(',', attempts.Select(item => FormattableString.Invariant(
                $"{item.At}:{item.Report.Number}:{item.Report.Parts}:{item.Report.Concurrency}:{item.Report.Limit}:{item.Report.Outcome}:{item.Report.Elapsed.Ticks}")));
            string counters = string.Join('\t', new long[]
            {
                summary.OutputBytes, summary.Occurrences, summary.WindowKeys, seeds, cached, summary.Packs,
                metrics.CandidateLocations, metrics.SelectedFrames, summary.Ranges, localReads, localBytes,
                server.Requests - gets, server.Connections - connections, http.ReceivedBytes - entity, http.Retries - retries,
                summary.Fetched, metrics.VerifiedRepositoryBytes, metrics.SegmentBytesOpened, metrics.ReorderBytes,
                metrics.FirstVerified.Ticks, total.Ticks, cpu.Ticks, allocations
            });
            Console.WriteLine(FormattableString.Invariant(
                $"restore\t{round}\t{scenario.Name}\t{phase}\t{counters}\t{Convert.ToHexStringLower(SHA256.HashData(output.GetBuffer().AsSpan(0, f.Expected.Length)))}\t{trace}"));
        }
    }
}
#endif
