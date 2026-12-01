using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

internal static class CompressionA1
{
    internal static int Run(string output)
    {
        Directory.CreateDirectory(output);
        int[] lengths = [32768, 65536, 32768, 262144, 65536, 131072, 16384];
        var chunks = lengths.Select((n, i) => Fixture(n, i)).ToArray();
        var rows = new List<object>();
        var negatives = new List<string>();
        foreach (var (name, suite) in new[] { ("sha256", HashSuiteIds.Sha256V1), ("blake3", HashSuiteIds.Blake3256V1) })
        {
            foreach (var (lane, bound, single, raw) in new[]
            {
                ("R0", 262144, true, true), ("C1", 262144, true, false),
                ("C2", 262144, false, false), ("C3", 1048576, false, false)
            })
            {
                string fileName = $"{name}-{lane}.cslab";
                string path = Path.Combine(output, fileName);
                LabPackWriter.Write(path, suite, bound, single, raw, chunks);
                LabPackReader.Result result;
                using (var stream = File.OpenRead(path)) result = LabPackReader.Verify(stream, suite);
                LabPackReader.Require(result.Chunks.Length == chunks.Length && result.RawBytes == lengths.Sum() &&
                    result.Chunks.Select(c => c.Sha256).SequenceEqual(chunks.Select(c =>
                        Convert.ToHexStringLower(SHA256.HashData(c)))), "Fixture oracle.");
                rows.Add(new { suite = name, lane, file = fileName, result });
                if (lane == "C1") RejectCases(File.ReadAllBytes(path), suite, name, negatives);
            }
        }
        File.WriteAllText(Path.Combine(output, "result.json"), JsonSerializer.Serialize(new
        {
            phase = "A1A_SYNTHETIC_ONLY", rows, negatives
        }));
        return 0;
    }

    // Independent Python auditor regenerates these exact bytes, without storing sources.
    private static byte[] Fixture(int n, int index)
    {
        var data = new byte[n];
        if ((index & 1) == 0)
        {
            Array.Fill(data, (byte)(index + 1));
            return data;
        }
        byte[] seed = new byte[8];
        BinaryPrimitives.WriteInt32LittleEndian(seed, index);
        for (int offset = 0; offset < n; offset += 32)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed.AsSpan(4), offset / 32);
            SHA256.HashData(seed).CopyTo(data, offset);
        }
        return data;
    }

    private static void RejectCases(byte[] valid, HashSuiteId suite, string name, List<string> results)
    {
        void Reject(string label, byte[] bytes, bool reseal)
        {
            if (reseal) SHA256.HashData(bytes.AsSpan(0, bytes.Length - 32)).CopyTo(bytes, bytes.Length - 32);
            using var input = new MemoryStream(bytes, writable: false);
            try
            {
                _ = LabPackReader.Verify(input, suite);
            }
            catch (Exception ex) when (ex is InvalidDataException or EndOfStreamException)
            {
                results.Add(name + ":" + label);
                return;
            }
            throw new InvalidDataException("Accepted malformed fixture: " + label);
        }
        void Change(string label, int at, int value)
        {
            byte[] bytes = (byte[])valid.Clone();
            BinaryPrimitives.WriteInt32LittleEndian(bytes.AsSpan(at, 4), value);
            Reject(label, bytes, true);
        }
        byte[] bad = (byte[])valid.Clone();
        bad[^1] ^= 1;
        Reject("seal", bad, false);
        Reject("truncated", valid[..^1], false);
        Change("magic", 0, 0);
        Change("suite", 8, 99);
        Change("suite-mismatch", 8, suite == HashSuiteIds.Sha256V1 ? 1 : 2);
        Change("bound", 12, 1048577);
        Change("group-count", 16, int.MaxValue);
        Change("chunk-count", 20, int.MaxValue);
        Change("total-raw", 24, int.MaxValue);
        Change("header-reserved", 28, 1);
        Change("group-raw", 32, 0);
        Change("group-stored", 36, int.MaxValue);
        Change("group-chunks", 40, int.MaxValue);
        Change("encoding", 44, 2);
        Change("group-crc", 48, 0);
        Change("group-reserved", 52, 1);
        Change("chunk-length", 88, 0);
        bad = (byte[])valid.Clone();
        bad[56] ^= 1;
        Reject("logical-key", bad, true);
        // First C1 group is compressible; payload at 32+24+36. Reseal CRC
        // and outer seal, so the zstd envelope guard is actually exercised.
        int stored = BinaryPrimitives.ReadInt32LittleEndian(valid.AsSpan(36, 4));
        LabPackReader.Require(BinaryPrimitives.ReadInt32LittleEndian(valid.AsSpan(44, 4)) == 1, "Expected compressed fixture.");
        bad = (byte[])valid.Clone();
        bad[92] ^= 1;
        BinaryPrimitives.WriteUInt32LittleEndian(bad.AsSpan(48, 4),
            ~RawPackCrc32C.Append(uint.MaxValue, bad.AsSpan(92, stored)));
        Reject("zstd-magic-resealed", bad, true);
        // Insert trailing byte in the compressed extent; repair outer lengths,
        // CRC and seal. Single-frame envelope must reject.
        bad = new byte[valid.Length + 1];
        valid.AsSpan(0, 92 + stored).CopyTo(bad);
        valid.AsSpan(92 + stored).CopyTo(bad.AsSpan(93 + stored));
        BinaryPrimitives.WriteInt32LittleEndian(bad.AsSpan(36, 4), stored + 1);
        BinaryPrimitives.WriteUInt32LittleEndian(bad.AsSpan(48, 4),
            ~RawPackCrc32C.Append(uint.MaxValue, bad.AsSpan(92, stored + 1)));
        Reject("zstd-trailing-resealed", bad, true);
        // Add bytes after the last group and recompute seal.
        bad = new byte[valid.Length + 1];
        valid.AsSpan(0, valid.Length - 32).CopyTo(bad);
        Reject("pack-trailing-resealed", bad, true);
    }
}
