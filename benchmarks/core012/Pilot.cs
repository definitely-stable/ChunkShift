using System.Security.Cryptography;
using ChunkShift;
using ChunkShift.Primitives;

internal static partial class Program
{
    private sealed class DelayedReads(byte[] data, int length) : MemoryStream(data, 0, length, false)
    {
        public override async ValueTask<int> ReadAsync(
            Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            await Task.Yield();
            int requested = Position % 3 == 0 ? 257 : 8191;
            return await base.ReadAsync(buffer[..Math.Min(requested, buffer.Length)], cancellationToken);
        }
    }

    private static async Task PilotAsync(string root)
    {
        const int mib = 1 << 20;
        int[] sizes = [0, 4096, 65536, mib, 4 * mib - 1, 4 * mib, 4 * mib + 1, 16 * mib, 64 * mib];
        byte[] all = await File.ReadAllBytesAsync(Path.Combine(root, "seq-64.bin"));
        string path = Path.GetTempFileName();
        try
        {
            foreach (int length in sizes)
            {
                await using (var file = File.Create(path))
                {
                    await file.WriteAsync(all.AsMemory(0, length));
                }

                foreach (var suite in new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 })
                {
                    var records = new List<ChunkInfo>();
                    using var memory = new MemoryStream(all, 0, length, false);
                    var options = new ChunkScanOptions { HashSuite = suite };
                    await ChunkScanner.ScanAsync(memory, (chunk, data, _) =>
                    {
                        Check(chunk.Index == records.Count && data.Length == chunk.Length && chunk.Length > 0 &&
                            chunk.Offset == (records.Count == 0 ? 0 : records[^1].Offset + records[^1].Length),
                            "memory scan");
                        records.Add(chunk);
                        return ValueTask.CompletedTask;
                    }, options);
                    Check(memory.Position == length, "memory short scan");
                    foreach (bool delayed in new[] { false, true })
                    {
                        using Stream input = delayed ? new DelayedReads(all, length) : File.OpenRead(path);
                        int i = 0;
                        long covered = 0;
                        await ChunkScanner.ScanAsync(input, async (chunk, value, _) =>
                        {
                            await Task.Yield();
                            var expected = records[i++];
                            Check(chunk.Index == expected.Index && chunk.Offset == covered &&
                                chunk.Offset == expected.Offset && chunk.Id == expected.Id &&
                                chunk.Length == expected.Length &&
                                value.Span.SequenceEqual(all.AsSpan((int)covered, chunk.Length)), "async scan");
                            covered += value.Length;
                        }, options);
                        Check(i == records.Count && covered == length, "async coverage");
                    }

                    ManifestInfo? plain = null;
                    foreach (bool index in new[] { false, true })
                    {
                        var (encoded, info) = await ManifestAsync(path, suite, index);
                        plain ??= info;
                        Check(plain.ManifestId == info.ManifestId && info.HasBlockIndex == index &&
                              info.ChunkCount == records.Count && info.PhysicalLength == encoded.Length,
                              "manifest identity");
                        using var fragmented = new DelayedReads(all, length);
                        using var second = new MemoryStream();
                        await ChunkManifest.CreateAsync(fragmented, second, new ManifestCreationOptions
                            { HashSuite = suite, IncludeBlockIndex = index });
                        Check(encoded.SequenceEqual(second.ToArray()), "fragmentation changed CSM");
                        using var manifest = new MemoryStream(encoded, writable: false);
                        using var source = File.OpenRead(path);
                        var strict = await ChunkManifest.VerifyAsync(source, manifest);
                        Check(strict.IsValid && strict.Manifest.FileDigest == info.FileDigest &&
                            (Boundaries == null || Boundaries(strict)), "strict verification");
                        if (Integrity != null)
                        {
                            source.Position = manifest.Position = 0;
                            var result = await Integrity(source, manifest, default);
                            Check(result.IsValid && result.Manifest.ManifestId == info.ManifestId &&
                                result.Manifest.FileDigest == info.FileDigest && !Boundaries!(result) &&
                                source.Position == length, "file integrity");
                            manifest.Position = 0;
                            using var shortReads = new DelayedReads(all, length);
                            var sequential = await Integrity(shortReads, manifest, default);
                            Check(sequential.IsValid && !Boundaries!(sequential) &&
                                shortReads.Position == length, "sequential integrity");
                        }
                        Emit(new
                        {
                            kind = "pilot", length, index, suite = suite.Value,
                            records = records.Count, sequence = DigestRecords(records).ToHexLower(),
                            id = info.ManifestId.ToString(), digest = info.FileDigest.ToHexLower(),
                            bytes = encoded.Length, csm = Hex(SHA256.HashData(encoded)),
                        });
                    }
                }
            }
        }
        finally
        {
            File.Delete(path);
        }
    }
}
