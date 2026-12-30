using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift;
using ChunkShift.Primitives;

internal static partial class Program
{
    // A real FileStream subclass selects the sequential integrity path without
    // changing processor count, buffer settings or the underlying file.
    private sealed class SequentialFile(string path)
        : FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read) { }

    private sealed class ScanControl
    {
        public readonly List<ChunkInfo> Records = [];
        public Hash256 Digest;
    }

    private static async Task<Session> CoreAsync(
        string root, string work, HashSuiteId suite, int repeat)
    {
        var parts = work.Split('-');
        string op = parts[0];
        string input = parts[1];
        bool indexed = !parts.Contains("plain");
        bool eight = input == "eight";
        bool tree = input == "tree";
        string[] paths = input switch
        {
            "tree" => Directory.GetFiles(Path.Combine(root, "tree"), "*.bin").Order(StringComparer.Ordinal).ToArray(),
            "eight" => Enumerable.Range(0, 8).Select(i => Path.Combine(root, $"part-{i}.bin")).ToArray(),
            "empty" or "4k" => [Path.Combine(root, "seq-1.bin")],
            "mem16" => [Path.Combine(root, "seq-16.bin")],
            "file64" => [Path.Combine(root, "seq-64.bin")],
            "file256" => [Path.Combine(root, "seq-256.bin")],
            "file384" => [Path.Combine(root, "seq-384.bin")],
            _ => throw new ArgumentOutOfRangeException(nameof(work)),
        };
        Check(!tree || paths.Length == 2048, "wrong tree");
        byte[]? memory = input switch
        {
            "empty" => [],
            "4k" => File.ReadAllBytes(paths[0])[..4096],
            "mem16" => File.ReadAllBytes(paths[0]),
            _ => null,
        };
        var options = new ManifestCreationOptions { HashSuite = suite, IncludeBlockIndex = indexed };
        var scanner = new ChunkScanOptions { HashSuite = suite };
        var results = new Result[checked(paths.Length * repeat)];
        var manifests = new (byte[] Bytes, ManifestInfo Info)[paths.Length];
        var scans = new ScanControl[paths.Length];
        if (op == "scan")
        {
            for (int i = 0; i < paths.Length; i++)
            {
                scans[i] = new ScanControl();
                using Stream source = Open(i);
                var records = scans[i].Records;
                await ChunkScanner.ScanAsync(source, (chunk, data, _) =>
                {
                    Check(chunk.Length == data.Length && data.Length > 0 && chunk.Index == records.Count
                        && chunk.Offset == (records.Count == 0 ? 0 : records[^1].Offset + records[^1].Length),
                        "noncontiguous control scan");
                    records.Add(chunk);
                    return ValueTask.CompletedTask;
                }, scanner);
                Check((records.Count == 0 ? 0 : records[^1].Offset + records[^1].Length) == source.Length,
                    "short control scan");
                scans[i].Digest = DigestRecords(records);
            }
        }
        else if (op != "create")
        {
            for (int i = 0; i < paths.Length; i++)
            {
                manifests[i] = await ManifestAsync(paths[i], suite, indexed, memory);
                Check(input != "file384" || manifests[i].Info.ChunkBlockCount > 1, "not a multi-block manifest");
            }
        }

        Stream Open(int i) => memory != null ? new MemoryStream(memory, writable: false)
            : op == "wrapped" ? new SequentialFile(paths[i]) : File.OpenRead(paths[i]);

        async Task RunOne(int index, int position)
        {
            if (op == "scan")
            {
                using Stream source = Open(index);
                var control = scans[index];
                int seen = 0;
                long first = 0;
                long start = Stopwatch.GetTimestamp();
                await ChunkScanner.ScanAsync(source, (chunk, data, _) =>
                {
                    if (seen == 0)
                    {
                        first = Stopwatch.GetTimestamp() - start;
                    }
                    var record = control.Records[seen++];
                    Check(record.Index == chunk.Index && record.Offset == chunk.Offset &&
                        record.Length == chunk.Length && chunk.Length == data.Length && record.Id == chunk.Id,
                        "ordered scan changed");
                    return ValueTask.CompletedTask;
                }, scanner);
                Check(seen == control.Records.Count && source.Position == source.Length, "scan incomplete");
                results[position] = new Result(true, source.Length, 0, seen, control.Digest, default, first);
                return;
            }

            if (op == "create")
            {
                using Stream source = Open(index);
                using var sink = new Sink();
                long start = Stopwatch.GetTimestamp();
                ManifestInfo created = await ChunkManifest.CreateAsync(source, sink, options);
                Check(created.PhysicalLength == sink.Length && created.HasBlockIndex == indexed
                    && created.ContentLength == source.Length && created.HashSuite == suite
                    && (input != "file384" || created.ChunkBlockCount > 1), "creation changed");
                results[position] = new Result(true, created.ContentLength, created.PhysicalLength,
                    created.ChunkCount, created.ManifestId.Value, created.FileDigest, sink.First - start);
                return;
            }

            var (encoded, expected) = manifests[index];
            using var manifest = new MemoryStream(encoded, writable: false);
            ManifestVerificationResult? result;
            long delivered = 0;
            if (op == "manifest")
            {
                result = await ChunkManifest.VerifyManifestAsync(manifest);
            }
            else if (op == "reader")
            {
                var batch = new ChunkInfo[256];
                long start = Stopwatch.GetTimestamp();
                await using var reader = await ManifestReader.OpenAsync(manifest);
                long total = 0;
                int read;
                while ((read = await reader.ReadAsync(batch)) != 0)
                {
                    if (total == 0)
                    {
                        delivered = Stopwatch.GetTimestamp() - start;
                    }
                    Check(batch[0].Index == total, "reader order");
                    total += read;
                }
                Check(total == expected.ChunkCount, "reader coverage");
                result = reader.VerificationResult;
            }
            else
            {
                using Stream source = Open(index);
                result = op switch
                {
                    "strict" => await ChunkManifest.VerifyAsync(source, manifest),
                    "direct" or "wrapped" when Integrity != null => await Integrity(source, manifest, default),
                    _ => throw new NotSupportedException(work),
                };
                Check(source.Position == source.Length, "content position");
            }
            Check(result != null && result.IsValid && result.Manifest.ManifestId == expected.ManifestId &&
                  result.Manifest.FileDigest == expected.FileDigest && manifest.Position == manifest.Length &&
                  (Boundaries == null || Boundaries(result) == (op == "strict")), "unexpected verdict or flags");
            results[position] = new Result(true, op is "manifest" or "reader" ? encoded.Length : expected.ContentLength,
                0, expected.ChunkCount, expected.ManifestId.Value, expected.FileDigest, delivered);
        }

        async Task Batch(int count)
        {
            if (eight)
            {
                for (int i = 0; i < count; i += 8)
                {
                    Task[] tasks = new Task[8];
                    for (int n = 0; n < tasks.Length; n++)
                    {
                        tasks[n] = RunOne(n, i + n);
                    }
                    await Task.WhenAll(tasks);
                }
            }
            else
            {
                for (int n = 0; n < count; n++)
                {
                    await RunOne(n % paths.Length, n);
                }
            }
        }

        int warm = tree ? 64 : eight ? 8 : repeat >= 1024 ? 128 : 1;
        async Task Warm()
        {
            await Batch(warm);
            Array.Clear(results);
        }

        return new Session(Warm, () => { if (memory == null) { PreRead(paths); } },
            () => Batch(results.Length), results, () => { },
            () => new { indexed, parallelFiles = eight ? 8 : 1, warm, input, memory = memory != null });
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
