using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.CompressionLab;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.CompressionLab.A24dCorpusGenerator;

namespace ChunkShift.Repository.PackV1Bench;

// All generation and calibration/holdout materialization runs in a separate process.
internal static class Workloads
{
    internal sealed record Input(string Name, string Suite, string Provenance, int Count,
        long Bytes, string PayloadSha256, string SequenceSha256, string MapSha256);
    internal readonly record struct Chunk(ChunkObjectKey Key, int Length);
    internal sealed record Replay(string Name, string Suite, string Variant, int Count, int Groups,
        long Raw, long Stored, long Physical, string ImageSha256);
    internal sealed record Prepared(List<Input> Inputs, List<Replay> Replays);

    internal static async Task<Prepared> PrepareAsync(string root, string sections, string binaries, bool smoke)
    {
        var result = new Prepared([], []);
        var selection = sections.Split(',');
        foreach (string suite in new[] { "blake3", "sha256" })
        {
            if (selection.Contains("matrix")) await Synthetic("mixed", smoke ? 20 : 256);
            if (selection.Contains("stress"))
            {
                await Synthetic("tiny-final", 4);
                await Synthetic("incompressible", smoke ? 1 : 16);
                await Synthetic("low-entropy", smoke ? 1 : 16);
                await Synthetic("dense", 0);
            }
            if (selection.Contains("replay"))
            {
                foreach (string family in Families)
                {
                    if (smoke && family != "managed-binary") continue;
                    var scans = new List<VersionScan>();
                    for (int v = 1; v <= 6; v++) scans.Add(await ScanVersionAsync(family, v, suite));
                    var cal = DeduplicateWindow(scans.Take(3));
                    var holdout = DeduplicateWindow(scans.Skip(3),
                        cal.Select(c => c.KeyHex).ToHashSet(StringComparer.Ordinal));
                    if (!smoke) ReplayCase(family + "-cal", cal);
                    ReplayCase(family + "-holdout", holdout);
                }

                using var binary = new MemoryStream();
                foreach (string name in new[] { "ChunkShift", "ChunkShift.Repository",
                    "ChunkShift.Repository.CompressionLab", "ZstdSharp", "Blake3" })
                    binary.Write(File.ReadAllBytes(Path.Combine(binaries, name + ".dll")));
                var scan = await ScanRawBytesAsync("real-dotnet-bins", 1, suite, binary.ToArray());
                ReplayCase("real-dotnet-bins", DeduplicateWindow([scan]));
            }

            async Task Synthetic(string name, int mib)
            {
                string prefix = Prefix(root, name, suite);
                Generate(prefix, name, mib, smoke);
                if (name == "tiny-final")
                {
                    // The initial EOF is not guaranteed to be a natural cut. Truncate
                    // one byte after the penultimate real boundary, then scan afresh.
                    using var full = File.Open(prefix + ".bin", FileMode.Open, FileAccess.ReadWrite);
                    long last = 0;
                    await ChunkScanner.ScanAsync(full, (info, _, _) =>
                    {
                        last = info.Offset;
                        return ValueTask.CompletedTask;
                    }, new ChunkScanOptions { HashSuite = ParseSuite(suite) });
                    Program.Require(last > 0, "Tiny final boundary");
                    full.SetLength(last + 1);
                }
                using var source = File.OpenRead(prefix + ".bin");
                var items = new List<Chunk>();
                if (name == "dense")
                {
                    byte[] value = new byte[8];
                    while (source.Position < source.Length)
                    {
                        source.ReadExactly(value);
                        using var digest = new ChunkDigest(ParseSuite(suite));
                        digest.Append(value);
                        items.Add(new Chunk(new(ParseSuite(suite), digest.Finish()), 8));
                    }
                }
                else
                {
                    await ChunkScanner.ScanAsync(source, (info, _, _) =>
                    {
                        items.Add(new Chunk(new(ParseSuite(suite), info.Id), info.Length));
                        return ValueTask.CompletedTask;
                    }, new ChunkScanOptions { HashSuite = ParseSuite(suite) });
                    Program.Require(name != "tiny-final" || items[^1].Length == 1, "Tiny final chunk");
                }
                Register(name, name == "dense" ? "declared-objects" : "fastcdc.gear.chunkshift.v1.64k", items);
            }

            void ReplayCase(string name, ChunkRecord[] chunks)
            {
                string path = Prefix(root, name, suite);
                using (var file = File.Create(path + ".bin"))
                    foreach (var chunk in chunks) file.Write(chunk.Bytes);
                Register(name, name == "real-dotnet-bins" ? "Release binaries" : "A2.4d generator",
                    chunks.Select(c => new Chunk(new(ParseSuite(suite),
                        new ChunkId(Hash256.FromBytes(Convert.FromHexString(c.KeyHex)))), c.Bytes.Length)).ToList());

                (string Id, int Kb, int Count, int Level)[] variants = [
                    ("Z1-L1", 256, 1, 1), ("Z1-L3", 256, 1, 3), ("Z1-L6", 256, 1, 6), ("Z1-L9", 256, 1, 9),
                    ("G-C4-L3", 1024, 4, 3), ("G-C16-L3", 4096, 16, 3), ("G-256K-L1", 256, 0, 1),
                    ("G-256K-L3", 256, 0, 3), ("G-1M-L3", 1024, 0, 3)];
                foreach (var x in variants)
                {
                    if (smoke && x.Id is not ("Z1-L3" or "G-C4-L3")) continue;
                    var file = path + ".cslab";
                    var written = A24dPackWriter.Write(file, ParseSuite(suite), chunks,
                        new A24dWriteOptions(x.Kb * 1024, x.Count, x.Level));
                    Program.Require(new FileInfo(file).Length == written.PhysicalBytes &&
                        Sha(file) == written.FileSha256, "CSCLAB03 replay");
                    result.Replays.Add(new(name, suite, x.Id, chunks.Length, written.GroupCount,
                        written.RawTotalBytes, written.PayloadBytes, written.PhysicalBytes, written.FileSha256));
                    File.Delete(file);
                }
            }

            void Register(string name, string provenance, List<Chunk> chunks)
            {
                string prefix = Prefix(root, name, suite);
                using var seq = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
                Span<byte> row = stackalloc byte[36];
                using (var map = File.Create(prefix + ".map"))
                {
                    foreach (var chunk in chunks)
                    {
                        WriteInt32LittleEndian(row, chunk.Length);
                        chunk.Key.ChunkId.Value.CopyTo(row[4..]);
                        map.Write(row);
                        seq.AppendData(row[4..]);
                    }
                }
                long length = new FileInfo(prefix + ".bin").Length;
                Program.Require(chunks.Sum(c => (long)c.Length) == length &&
                    chunks.Select(c => c.Key).Distinct().Count() == chunks.Count, "Input must be unique");
                result.Inputs.Add(new Input(name, suite, provenance, chunks.Count, length, Sha(prefix + ".bin"),
                    Convert.ToHexStringLower(seq.GetHashAndReset()), Sha(prefix + ".map")));
            }
        }
        return result;
    }

    internal static string Prefix(string root, string name, string suite) => Path.Combine(root, suite + "-" + name);

    internal static string Sha(string path)
    {
        using var source = File.OpenRead(path);
        return Convert.ToHexStringLower(SHA256.HashData(source));
    }

    internal static Chunk[] LoadMap(string prefix, HashSuiteId suite)
    {
        using var map = File.OpenRead(prefix + ".map");
        Program.Require(map.Length is > 0 and <= 36L * 65537 && map.Length % 36 == 0, "Workload manifest");
        var chunks = new Chunk[map.Length / 36];
        Span<byte> row = stackalloc byte[36];
        for (int i = 0; i < chunks.Length; ++i)
        {
            map.ReadExactly(row);
            int length = ReadInt32LittleEndian(row);
            Program.Require(length is > 0 and <= 262144, "Workload frame");
            chunks[i] = new Chunk(new ChunkObjectKey(suite, new ChunkId(Hash256.FromBytes(row[4..]))), length);
        }
        return chunks;
    }

    private static void Generate(string prefix, string name, int mib, bool smoke)
    {
        using var file = File.Create(prefix + ".bin");
        if (name == "dense")
        {
            Span<byte> octets = stackalloc byte[8];
            for (int i = 0; i < (smoke ? 512 : 65537); i++)
            {
                WriteInt64LittleEndian(octets, i);
                file.Write(octets);
            }
            return;
        }

        // Preserve the PackSizeMatrixRunner.GenerateWorkloadAsync byte recipe and check its digest.
        var rng = new Random(144001);
        byte[] block = new byte[1 << 20];
        for (int k = 0; k < mib; k++)
        {
            int mode = name switch { "low-entropy" => 0, "incompressible" => 19, _ => k % 20 };
            if (mode < 8)
            {
                for (int i = 0; i < block.Length; i++)
                    block[i] = (byte)(i % 64 == 63 ? '\n' : 'a' + (i + k * 13 + i / 64 * 7) % 26);
                for (int pos = 0; pos < block.Length; pos += 4096)
                    WriteInt32LittleEndian(block.AsSpan(pos), k * 1000 + pos / 4096);
            }
            else
            {
                rng.NextBytes(block.AsSpan());
                if (mode < 15)
                    for (int pos = 0; pos < block.Length; pos += 16)
                    {
                        block[pos] = 0x42;
                        block[pos + 2] = (byte)k;
                        block[pos + 1] = block[pos + 3] = block[pos + 8] = block[pos + 9] = 0;
                    }
            }
            file.Write(block);
        }
    }
}
