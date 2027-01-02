using System.Buffers.Binary;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.StaticLab;

// Only run inside a fresh private directory. The server and reader do
// not share a working directory, local index, file handles or cache.
internal static class Program
{
    private const int Bytes = (2 << 20) + 77;
    private const int Gap = 8192;
    private static void Require(bool ok)
    {
        if (!ok) throw new InvalidDataException("Unexpected static origin result.");
    }

    private static async Task Main(string[] args)
    {
        using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(30));
        var ct = limit.Token;
        Require(!Directory.EnumerateFileSystemEntries(".").Any());
        object result;
        if (args is ["make"]) result = await MakeAsync(ct);
        else if (args is [var mode, var port, var pin] && mode is "singles" or "join" or "multipart" &&
            ushort.TryParse(port, out var number) && number > 1024 && Hash256.TryParseHexLower(pin, out var id))
            result = await ReadAsync(mode, new Uri($"http://127.0.0.1:{number}/"), new(new(id), 1), ct);
        else throw new ArgumentException("Expected private fixture creation or a local test endpoint.");
        Console.WriteLine(JsonSerializer.Serialize(result));
    }

    private static byte[] Payload()
    {
        var bytes = new byte[Bytes];
        Span<byte> counter = stackalloc byte[8];
        Span<byte> hash = stackalloc byte[32];
        for (int offset = 0; offset < Bytes; offset += 32)
        {
            BinaryPrimitives.WriteInt64LittleEndian(counter, offset / 32);
            SHA256.HashData(counter, hash);
            hash[..Math.Min(32, Bytes - offset)].CopyTo(bytes.AsSpan(offset));
        }
        return bytes;
    }

    private static async Task<object> MakeAsync(CancellationToken ct)
    {
        var suite = HashSuiteIds.Sha256V1;
        string directory = Directory.CreateDirectory("objects").FullName;
        using var source = new MemoryStream(Payload());
        using (var output = File.Create("input.csm"))
            await ChunkManifest.CreateAsync(source, output, new() { HashSuite = suite, IncludeBlockIndex = true }, ct);
        source.Position = 0;
        using var session = new PackIngest(directory, new());
        var lengths = new List<int>();
        await ChunkScanner.ScanAsync(source, async (chunk, data, token) =>
        {
            await session.AppendAsync(data, new(suite, chunk.Id), token);
            lengths.Add(data.Length);
            var filler = new byte[Gap];
            BinaryPrimitives.WriteInt32LittleEndian(filler, lengths.Count);
            var id = new ChunkId(Hash256.FromBytes(SHA256.HashData(filler)));
            await session.AppendAsync(filler, new(suite, id), token);
        }, new ChunkScanOptions { HashSuite = suite }, ct);
        var batch = await session.CompleteAsync(ct);
        var pack = batch.Packs.Single();
        Require(lengths.Count > 8 && pack.FrameCount == lengths.Count * 2 && lengths.Sum() == Bytes);
        var head = (await new RepositoryStore(directory).PublishAsync("main", null,
            [pack], [Path.GetFullPath("input.csm")], ct: ct)).Head;
        return new { head = head.Id.Value.ToHexLower(), bytes = Bytes, gap = Gap,
            lengths, physical = pack.PhysicalBytes };
    }

    private static async Task<object> ReadAsync(string mode, Uri origin, RepositoryHead expected,
        CancellationToken ct)
    {
        using var metadata = new RemoteMetadataCache(Directory.CreateDirectory("cache").FullName, origin);
        using var source = HttpRangeSource.ForRepository(origin, maxConcurrency: 2);
        var reads = new List<object>();
        for (int i = 0; i < 2; ++i)
        {
            int before = source.Requests;
            long prior = source.ReceivedBytes;
            using var pin = await metadata.PinAsync("main", expected, ct: ct);
            string path = Path.GetFullPath($"result-{i}");
            long start = Stopwatch.GetTimestamp();
            var result = await pin.ToNewFileAsync(0, 0, Bytes, path,
                pack => source.BindRepositoryPack(pack, multipart: mode == "multipart"),
                new(Parallelism: 2, GapBytes: mode == "join" ? Gap : 0), ct: ct);
            long restoreTicks = Stopwatch.GetElapsedTime(start).Ticks;
            var restored = await File.ReadAllBytesAsync(path, ct);
            Require(restored.AsSpan().SequenceEqual(Payload()) && pin.Head == expected &&
                result.OutputBytes == Bytes && result.Windows == 1 && result.Packs == 1 &&
                result.InputHits == 0 && result.Rejections == 0 && source.Retries == 0);
            reads.Add(new { requests = source.Requests - before, received = source.ReceivedBytes - prior,
                pin.ImmutableDownloads, pin.CacheHits, pin.MetadataBytesDownloaded, result.Occurrences,
                result.Ranges, result.Fetched, result.OutputBytes, source.MultipartAvailable,
                firstVerifiedTicks = result.FirstVerified.Ticks, longestWaitTicks = result.LongestWaitForKey.Ticks,
                restoreTicks,
                digest = Convert.ToHexStringLower(SHA256.HashData(restored)) });
        }
        Require(source.PeakConcurrency is 1 or 2);
        return new { mode, reads, source.PeakConcurrency };
    }
}
