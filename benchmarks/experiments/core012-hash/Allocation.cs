// Allocation-only control, no rate observations. Uses exactly the published API.
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using Blake3;
using ChunkShift;
using ChunkShift.Primitives;

internal static class Program
{
    static string Hex(ReadOnlySpan<byte> b) => Convert.ToHexString(b).ToLowerInvariant();
    const int Batches = 8;

    static Hash256 Compute(ReadOnlySpan<byte> input, bool blake)
    {
        if (blake)
        {
            var digest = Hasher.Hash(input);
            return Hash256.FromBytes(digest.AsSpan());
        }

        Span<byte> bytes = stackalloc byte[32];
        _ = SHA256.HashData(input, bytes);
        return Hash256.FromBytes(bytes);
    }

    static long Direct(byte[] input, ChunkInfo[] records, bool blake)
    {
        long before = GC.GetAllocatedBytesForCurrentThread();
        for (int i = 0; i < Batches; i++)
        {
            foreach (var r in records)
            {
                var computed = Compute(input.AsSpan(checked((int)r.Offset), r.Length), blake);
                if (computed != r.Id.Value) throw new InvalidDataException("wrong chunk ID");
            }
        }
        return GC.GetAllocatedBytesForCurrentThread() - before;
    }

    static async Task<object> Run(byte[] input, bool blake)
    {
        var options = new ChunkScanOptions { HashSuite = blake ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1 };
        using var stream = new MemoryStream(input, writable: false);
        var list = new List<ChunkInfo>();
        await ChunkScanner.ScanAsync(stream, (chunk, data, _) =>
        {
            if (chunk.Length <= 0 || data.Length != chunk.Length || chunk.Index != list.Count ||
                chunk.Offset != (list.Count == 0 ? 0 : list[^1].Offset + list[^1].Length))
                throw new InvalidDataException("control range");
            list.Add(chunk);
            return ValueTask.CompletedTask;
        }, options);
        var records = list.ToArray();
        if (records.Length != 842 || records[^1].Offset + records[^1].Length != input.Length)
            throw new InvalidDataException("unexpected input");
        string ordered = DigestRecords(list).ToHexLower();
        int seen = 0;
        ChunkScanHandler handler = (chunk, data, _) =>
        {
            var r = records[seen++];
            if (chunk.Index != r.Index || chunk.Offset != r.Offset || chunk.Length != r.Length || chunk.Id != r.Id
                || data.Length != r.Length) throw new InvalidDataException("scan record");
            return ValueTask.CompletedTask;
        };
        async Task Pass()
        {
            stream.Position = 0;
            seen = 0;
            await ChunkScanner.ScanAsync(stream, handler, options);
            if (stream.Position != stream.Length || seen != records.Length) throw new InvalidDataException("short scan");
        }

        _ = Direct(input, records, blake);
        await Pass();
        long library = Direct(input, records, blake);
        long allocation = GC.GetTotalAllocatedBytes(precise: true);
        for (int i = 0; i < Batches; i++) await Pass();
        long scanner = GC.GetTotalAllocatedBytes(precise: true) - allocation;
        return new { blake, ordered, records = records.Length, batches = Batches, library, scanner };
    }

    static async Task Main(string[] args)
    {
        byte[] input = File.ReadAllBytes(args[0]);
        string[] names = [
            "Blake3", "ChunkShift",
#if NET10_0
            "ChunkShift.Patching", "ZstdSharp",
#endif
        ];
        var assemblies = names.Select(Assembly.Load).Select(a => new
        {
            name = a.GetName().Name, version = a.GetName().Version?.ToString(),
            path = a.Location, sha256 = Hex(SHA256.HashData(File.ReadAllBytes(a.Location))),
        }).ToArray();
        var rows = new[] { await Run(input, true), await Run(input, false) };
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            runtime = RuntimeInformation.FrameworkDescription, rid = RuntimeInformation.RuntimeIdentifier,
            tfm = AppContext.TargetFrameworkName, input = Hex(SHA256.HashData(input)), assemblies, rows,
        }));
    }

    private static Hash256 DigestRecords(List<ChunkInfo> records)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> data = stackalloc byte[44];
        foreach (var record in records)
        {
            System.Buffers.Binary.BinaryPrimitives.WriteInt64LittleEndian(data, record.Offset);
            System.Buffers.Binary.BinaryPrimitives.WriteInt32LittleEndian(data[8..], record.Length);
            record.Id.Value.CopyTo(data[12..]);
            hash.AppendData(data);
        }
        return Hash256.FromBytes(hash.GetHashAndReset());
    }
}
