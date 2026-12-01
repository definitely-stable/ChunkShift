using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.CompressionLab;

internal static class CompressionA1C
{
    private static string Sha(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
    private static string[] Keys(CopyThroughSource source, params int[] groups) =>
        groups.SelectMany(i => source.Groups[i].Chunks.Select(c => c.Key)).ToArray();

    // Two 1.5 MiB packs: A begins with eight compressible chunks, B with
    // eight incompressible chunks. Last four invert the pattern.
    private static byte[][] Fixture(int pack)
    {
        var chunks = new byte[12][];
        for (int i = 0; i < chunks.Length; i++)
        {
            byte[] bytes = new byte[131072];
            bool repeat = pack == 0 ? i < 8 : i >= 8;
            if (repeat) Array.Fill(bytes, (byte)(pack * 32 + i + 1));
            else
            {
                byte[] seed = new byte[12];
                BinaryPrimitives.WriteInt32LittleEndian(seed, pack);
                BinaryPrimitives.WriteInt32LittleEndian(seed.AsSpan(4), i);
                for (int offset = 0; offset < bytes.Length; offset += 32)
                {
                    BinaryPrimitives.WriteInt32LittleEndian(seed.AsSpan(8), offset / 32);
                    SHA256.HashData(seed).CopyTo(bytes, offset);
                }
            }
            chunks[i] = bytes;
        }
        return chunks;
    }

    internal static int Run(string output)
    {
        Directory.CreateDirectory(output);
        var rows = new List<object>();
        var negatives = new List<string>();
        foreach (var (name, suite) in new[] { ("sha256", HashSuiteIds.Sha256V1), ("blake3", HashSuiteIds.Blake3256V1) })
        foreach (var (lane, bound, single) in new[] { ("C1", 262144, true), ("C2", 262144, false), ("C3", 1048576, false) })
        {
            string tag = name + "-" + lane;
            string aPath = Path.Combine(output, tag + "-a.cslab2");
            string bPath = Path.Combine(output, tag + "-b.cslab2");
            string dst = Path.Combine(output, tag + "-out.cslab2");
            IndexedLabPackWriter.Write(aPath, suite, bound, single, Fixture(0));
            IndexedLabPackWriter.Write(bPath, suite, bound, single, Fixture(1));
            byte[] aBytes = File.ReadAllBytes(aPath), bBytes = File.ReadAllBytes(bPath);
            using var aStream = new MemoryStream(aBytes, writable: true);
            using var bStream = new MemoryStream(bBytes, writable: true);
            var a = new CopyThroughSource(aStream, suite, Sha(aBytes));
            var b = new CopyThroughSource(bStream, suite, Sha(bBytes));
            int lastA = a.Groups.Length - 1, lastB = b.Groups.Length - 1;
            var selections = new CopyThroughRepack.Selection[]
            {
                new(b, Keys(b, lastB)), new(a, Keys(a, 0, lastA))
            };
            var result = CopyThroughRepack.Write(dst, suite, bound, selections);
            CopyThroughSource.Require(result.Groups == 3 && result.Movements.Any(m => m.Encoding == 0) &&
                result.Movements.Any(m => m.Encoding == 1), "Mixed encoded movement coverage.");
            using (var stream = File.OpenRead(dst))
            using (var reader = new IndexedLabPackReader(stream, suite))
            {
                reader.VerifyAll();
                CopyThroughSource.Require(reader.PhysicalBytes == result.PhysicalBytes &&
                    reader.ChunkCount == result.Chunks && reader.RawBytes == result.RawBytes, "Output ledger.");
                foreach (var input in selections)
                foreach (var group in input.Source.Groups)
                foreach (var chunk in group.Chunks.Where(c => input.Keys.Contains(c.Key)))
                    _ = reader.Read(chunk.Key, chunk.Length, false);
            }
            rows.Add(new { suite = name, lane, input_a_sha256 = a.ImageSha256,
                input_b_sha256 = b.ImageSha256, output_sha256 = Sha(File.ReadAllBytes(dst)), result });

            string rejected = Path.Combine(output, tag + "-rejected");
            void Reject(string label, Action operation)
            {
                try { operation(); }
                catch (InvalidDataException)
                {
                    CopyThroughSource.Require(!File.Exists(rejected), "Failed plan left output.");
                    negatives.Add(tag + ":" + label);
                    return;
                }
                throw new InvalidDataException("Accepted invalid case: " + label);
            }
            Reject("source-digest", () => { _ = new CopyThroughSource(aStream, suite, new string('0', 64)); });
            Reject("empty", () => { _ = CopyThroughRepack.Write(rejected, suite, bound, []); });
            Reject("missing", () => { _ = CopyThroughRepack.Write(rejected, suite, bound, [new(a, [new string('0', 64)])]); });
            Reject("duplicate-request", () => { _ = CopyThroughRepack.Write(rejected, suite, bound,
                [new(a, [a.Groups[0].Chunks[0].Key, a.Groups[0].Chunks[0].Key])]); });
            Reject("duplicate-destination", () => { _ = CopyThroughRepack.Write(rejected, suite, bound,
                [new(a, Keys(a, 0)), new(a, Keys(a, 0))]); });
            if (!single)
                Reject("partial-group", () => { _ = CopyThroughRepack.Write(rejected, suite, bound,
                    [new(a, [a.Groups[0].Chunks[0].Key])]); });
            if (bound == 1048576)
                Reject("destination-bound", () => { _ = CopyThroughRepack.Write(rejected, suite, 262144,
                    [new(a, Keys(a, 0))]); });
            Reject("suite", () => { _ = CopyThroughRepack.Write(rejected,
                suite == HashSuiteIds.Sha256V1 ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1, bound, selections); });
            // Fault after qualification, on the second selected input, after
            // destination creation. Ensure the partial output is removed.
            int at = checked((int)a.Groups[0].Offset);
            aBytes[at] ^= 1;
            Reject("stale-encoded", () => { _ = CopyThroughRepack.Write(rejected, suite, bound, selections); });
            aBytes[at] ^= 1;
            string existing = Path.Combine(output, tag + "-existing");
            File.WriteAllBytes(existing, [1, 2, 3]);
            try
            {
                _ = CopyThroughRepack.Write(existing, suite, bound, selections);
                throw new InvalidDataException("Replaced existing output.");
            }
            catch (IOException ex) when (ex is not InvalidDataException)
            {
                CopyThroughSource.Require(File.ReadAllBytes(existing).AsSpan().SequenceEqual(new byte[] { 1, 2, 3 }),
                    "Existing output changed.");
                negatives.Add(tag + ":existing-output");
            }
            File.Delete(existing);
        }
        File.WriteAllText(Path.Combine(output, "result.json"), JsonSerializer.Serialize(new
        {
            phase = "A1C_COPY_THROUGH_SYNTHETIC_ONLY", rows, negatives
        }));
        return 0;
    }
}
