using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.CompressionLab;

// Matched live-set experiment, NOT production GC or publication.
internal static class CompressionA1D
{
    private sealed record SourceGroup(int Ordinal, int Live, int Count, int Stored, int Raw);
    private sealed record Row(string Suite, string Lane, string Schedule, string Policy, string File,
        string ImageSha256, string LiveSha256, int LiveChunks, int RetainedChunks,
        long LiveBytes, long RetainedRawBytes, long DeadRawBytes, long PhysicalBytes,
        long PayloadBytes, long MetadataBytes, int Groups, int SourceFullGroups,
        int SourcePartialGroups, int SourceDeadGroups, int OriginalCopiedGroups,
        long OriginalCopiedBytes, int RewriteGroups, long RewriteSourceFetched,
        long RewriteSourceDecoded, long RewriteInputBytes, long TemporaryPhysicalBytes,
        SourceGroup[] SourceGroups);

    private static void Require(bool ok, string why)
    {
        if (!ok) throw new InvalidDataException(why);
    }

    private static string Sha(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

    private static byte[][] Fixture()
    {
        var chunks = new byte[16][];
        for (int i = 0; i < chunks.Length; i++)
        {
            byte[] data = new byte[131072];
            if (i < 8) Array.Fill(data, (byte)(i + 1));
            else
            {
                byte[] seed = new byte[8];
                BinaryPrimitives.WriteInt32LittleEndian(seed, i);
                for (int at = 0; at < data.Length; at += 32)
                {
                    BinaryPrimitives.WriteInt32LittleEndian(seed.AsSpan(4), at / 32);
                    SHA256.HashData(seed).CopyTo(data, at);
                }
            }
            chunks[i] = data;
        }
        return chunks;
    }

    internal static int Run(string output)
    {
        Directory.CreateDirectory(output);
        var fixture = Fixture();
        var rows = new List<Row>();
        foreach (var (name, suite) in new[] { ("sha256", HashSuiteIds.Sha256V1), ("blake3", HashSuiteIds.Blake3256V1) })
        foreach (var (lane, bound, single) in new[] { ("C1", 262144, true), ("C2", 262144, false), ("C3", 1048576, false) })
        {
            string tag = name + "-" + lane;
            string sourceFile = Path.Combine(output, tag + "-source.cslab2");
            IndexedLabPackWriter.Write(sourceFile, suite, bound, single, fixture);
            using var stream = File.OpenRead(sourceFile);
            var source = new CopyThroughSource(stream, suite, Sha(File.ReadAllBytes(sourceFile)));
            using var reader = new IndexedLabPackReader(stream, suite);
            reader.VerifyAll();
            var keys = source.Groups.SelectMany(g => g.Chunks).Select(c => c.Key).ToArray();
            Require(keys.Length == fixture.Length, "Fixture coverage.");
            foreach (var (schedule, indices) in new (string, int[])[]
            {
                ("all", Enumerable.Range(0, 16).ToArray()),
                ("clustered-half", Enumerable.Range(0, 8).ToArray()),
                ("alternating-half", Enumerable.Range(0, 16).Where(i => i % 2 == 0).ToArray()),
                ("sparse-quarter", [0, 4, 8, 12])
            })
            {
                var live = indices.Select(i => keys[i]).ToHashSet(StringComparer.Ordinal);
                byte[] expected = indices.SelectMany(i => fixture[i]).ToArray();
                var geometry = source.Groups.Select((g, i) => new SourceGroup(i,
                    g.Chunks.Count(c => live.Contains(c.Key)), g.Chunks.Count, g.Stored, g.Raw)).ToArray();
                int full = geometry.Count(g => g.Live == g.Count);
                int partial = geometry.Count(g => g.Live > 0 && g.Live < g.Count);
                int dead = geometry.Count(g => g.Live == 0);
                foreach (string policy in new[] { "R", "H", "K" })
                {
                    string file = tag + "-" + schedule + "-" + policy + ".cslab2";
                    string path = Path.Combine(output, file);
                    var plan = new List<CopyThroughRepack.Selection>();
                    var retained = new List<string>();
                    var rewrite = new List<byte[]>();
                    var temporary = new List<(string Path, FileStream Stream)>();
                    long fetched = 0, decoded = 0, input = 0, copied = 0, tempBytes = 0;
                    int copiedGroups = 0, rewritten = 0;
                    reader.ClearCache();
                    try
                    {
                        for (int g = 0; g < source.Groups.Count; g++)
                        {
                            var group = source.Groups[g];
                            var selected = group.Chunks.Where(c => live.Contains(c.Key)).ToArray();
                            if (selected.Length == 0) continue;
                            if (policy == "K" || (policy == "H" && selected.Length == group.Chunks.Count))
                            {
                                string[] groupKeys = group.Chunks.Select(c => c.Key).ToArray();
                                plan.Add(new(source, groupKeys));
                                retained.AddRange(groupKeys);
                                copied += group.Stored;
                                copiedGroups++;
                                continue;
                            }
                            var data = new List<byte[]>();
                            foreach (var chunk in selected)
                            {
                                var read = reader.Read(chunk.Key, chunk.Length, true);
                                data.Add(read.Bytes);
                                fetched += read.Fetched;
                                decoded += read.Decoded;
                                input += read.Bytes.Length;
                                retained.Add(chunk.Key);
                            }
                            rewritten++;
                            if (policy == "R")
                            {
                                rewrite.AddRange(data);
                            }
                            else
                            {
                                string temp = Path.Combine(output, tag + "-" + schedule + "-" + g + ".partial");
                                IndexedLabPackWriter.Write(temp, suite, bound, single, data);
                                var tempStream = File.OpenRead(temp);
                                temporary.Add((temp, tempStream));
                                tempBytes += tempStream.Length;
                                var qualified = new CopyThroughSource(tempStream, suite, Sha(File.ReadAllBytes(temp)));
                                Require(qualified.Groups.Count == 1, "Partial rewrite must produce one group.");
                                plan.Add(new(qualified, selected.Select(c => c.Key).ToArray()));
                            }
                        }
                        if (policy == "R")
                            IndexedLabPackWriter.Write(path, suite, bound, single, rewrite);
                        else
                            _ = CopyThroughRepack.Write(path, suite, bound, plan);

                        using var destStream = File.OpenRead(path);
                        using var dest = new IndexedLabPackReader(destStream, suite);
                        dest.VerifyAll();
                        var inventory = new CopyThroughSource(destStream, suite, Sha(File.ReadAllBytes(path)));
                        Require(inventory.Groups.SelectMany(g => g.Chunks).Select(c => c.Key).SequenceEqual(retained),
                            "Destination exact inventory/order.");
                        using var restored = new MemoryStream();
                        foreach (int i in indices)
                            restored.Write(dest.Read(keys[i], fixture[i].Length, false).Bytes);
                        Require(restored.ToArray().AsSpan().SequenceEqual(expected), "Matched live restore.");
                        long deadRaw = dest.RawBytes - expected.Length;
                        Require(deadRaw >= 0 && (policy == "K" || deadRaw == 0), "Dead byte contract.");
                        rows.Add(new Row(name, lane, schedule, policy, file, inventory.ImageSha256, Sha(expected),
                            indices.Length, dest.ChunkCount, expected.Length, dest.RawBytes, deadRaw,
                            dest.PhysicalBytes, dest.PayloadBytes, dest.MetadataBytes, dest.GroupCount,
                            full, partial, dead, copiedGroups, copied, rewritten, fetched, decoded, input, tempBytes, geometry));
                    }
                    finally
                    {
                        foreach (var item in temporary)
                        {
                            item.Stream.Dispose();
                            File.Delete(item.Path);
                        }
                    }
                }
            }
        }
        File.WriteAllText(Path.Combine(output, "result.json"), JsonSerializer.Serialize(new
        {
            phase = "A1D_MATCHED_LIVE_SET_SYNTHETIC_ONLY", rows
        }));
        return 0;
    }
}
