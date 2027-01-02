using System.Collections.Concurrent;
using System.Net.Http.Headers;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Tests;

namespace ChunkShift.Repository.VerificationLab;

internal static class Program
{
    private const int Length = 64 << 10;
    private const int Stride = 1 << 20;
    private const int Gap = Stride - Length;
    private const string Tag = "\"gap-v1\"";
    private static readonly HashSuiteId Suite = HashSuiteIds.Sha256V1;

    private static void Check(bool ok)
    {
        if (!ok) throw new InvalidDataException("Unexpected physical fixture or transfer.");
    }

    private static async Task Main()
    {
        var temp = Directory.CreateTempSubdirectory("repository-gap-");
        try { await RunAsync(temp.FullName); }
        finally { temp.Delete(true); }
    }

    private static async Task RunAsync(string directory)
    {
        var limits = new RepositoryLimits { Index = new() { Pack = new() { AcceleratedCrc = true } } };
        var store = new RepositoryStore(directory, limits);
        var packs = new PackDescriptor[2];
        var images = new byte[2][];
        var expected = new byte[32 * Length];
        var slices = new ChunkSlice[32];
        for (int p = 0; p < packs.Length; ++p)
        {
            var id = new PackId(Hash256.FromBytes(Enumerable.Repeat((byte)(1 + p), 32).ToArray()));
            string path = Path.Combine(directory, id.Value.ToHexLower() + ".pack");
            using (var file = File.Create(path))
            using (var writer = PackWriter.ForFixture(file, Suite, limits.Index.Pack, 16 << 20, id))
            using (var encoder = new PackEncoder(limits.Index.Pack))
            {
                for (int f = 0; f < 31; ++f)
                {
                    bool useful = f % 2 == 0;
                    int i = 16 * p + f / 2;
                    var bytes = new byte[useful ? Length : Gap];
                    bytes.AsSpan().Fill((byte)(useful ? i : 128 + i));
                    var key = new ChunkObjectKey(Suite, ChunkDigest.Hash(Suite, bytes));
                    var row = await writer.AppendAsync(encoder.Prepare(bytes, key));
                    Check(row.StoredLength == bytes.Length && row.Encoding == PackEncoding.Raw);
                    if (!useful) continue;
                    Check(row.Offset == 64 + f / 2 * Stride);
                    slices[i] = new(key, Length, 0, Length, i * Length);
                    bytes.CopyTo(expected, i * Length);
                }
                packs[p] = await writer.CompleteAsync();
            }
            images[p] = await File.ReadAllBytesAsync(path);
        }
        var generation = (await store.PublishAsync("main", null, packs)).Head;
        using var snapshot = new VerifiedRepositorySnapshot(directory, "main", limits);
        Check(snapshot.Head == generation);
        var trials = new List<object>();
        foreach (var (name, price, budget, cap) in new (string, int, int, int)[]
        {
            ("exact", 0, 16 << 20, 4 << 20),
            ("threshold", Gap - 1, 16 << 20, 4 << 20),
            ("zero", Gap, 0, 4 << 20),
            ("bounded", Gap, 2 << 20, 4 << 20),
            ("spare", Gap, 16 << 20, 4 << 20),
            ("smaller", Gap, 16 << 20, 1 << 20),
            ("bounded-repeat", Gap, 2 << 20, 4 << 20)
        })
        {
            var requests = new ConcurrentQueue<(int Pack, long Offset, long Bytes)>();
            await using var server = new RangeLoopback(async (request, stream, ct) =>
            {
                int p = request.Line switch
                {
                    "GET /0 HTTP/1.1" => 0,
                    "GET /1 HTTP/1.1" => 1,
                    _ => throw new InvalidDataException("Unexpected request.")
                };
                var range = RangeHeaderValue.Parse(request.Headers["Range"]).Ranges.Single();
                long first = range.From!.Value;
                requests.Enqueue((p, first, range.To!.Value - first + 1));
                await RangeLoopback.RespondAsync(request, stream, images[p], Tag, null, ct);
            });
            using var http = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 2, maxAttempts: 1,
                maxRangeBytes: cap);
            using var reader = snapshot.BindRanges(pack =>
            {
                int p = pack.Id == packs[0].PackId.Value ? 0 : 1;
                Check(pack.Id == packs[p].PackId.Value && pack.Digest == packs[p].PackDigest.Value);
                return http.BindPack(pack, new Uri(server.Uri, p == 0 ? "/0" : "/1"), Tag);
            }, new(GapBytes: price, ExtraBytes: budget));
            using var output = new MemoryStream(expected.Length);
            var result = await reader.RestoreAsync(slices, output);
            Check(output.GetBuffer().AsSpan(0, checked((int)output.Length)).SequenceEqual(expected));
            Check(result.Ranges == server.Requests && http.Requests == server.Requests && http.Retries == 0);
            Check(result.TransferBytes == http.ReceivedBytes && http.PeakConcurrency is >= 1 and <= 2);
            trials.Add(new
            {
                name, price, budget, cap, result.OutputBytes, result.UniqueFrames, result.Packs,
                result.Ranges, result.TransferBytes, result.VerifiedRepositoryBytes, result.CandidateLocations,
                result.SelectedFrames, result.ReorderBytes, http.Retries, http.Requests, http.PeakConcurrency,
                http.ReceivedBytes, sha256 = Convert.ToHexStringLower(SHA256.HashData(output.ToArray())),
                spans = requests.Order().Select(r => new[] { r.Pack, r.Offset, r.Bytes }).ToArray()
            });
        }
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            runtime = RuntimeInformation.FrameworkDescription, cpu = RuntimeInformation.ProcessArchitecture.ToString(),
            pins = packs.Select(p => p.PackDigest.Value.ToHexLower()), trials
        }));
    }
}
