using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

internal static class IndexedLabPackSelfTest
{
    internal static int Run(string output)
    {
        Directory.CreateDirectory(output);
        var labels = new List<string>();
        foreach (var (name, suite) in new[] { ("sha256", HashSuiteIds.Sha256V1), ("blake3", HashSuiteIds.Blake3256V1) })
        {
            byte[][] chunks = [Enumerable.Repeat((byte)17, 32768).ToArray(),
                Enumerable.Repeat((byte)39, 65536).ToArray(), Enumerable.Repeat((byte)71, 262144).ToArray()];
            string path = Path.Combine(output, name + "-indexed.cslab2");
            IndexedLabPackWriter.Write(path, suite, 262144, false, chunks);
            byte[] valid = File.ReadAllBytes(path);
            int gs = checked((int)BinaryPrimitives.ReadInt64LittleEndian(valid.AsSpan(40)));
            int groups = BinaryPrimitives.ReadInt32LittleEndian(valid.AsSpan(16));
            int cs = gs + groups * 32, hs = cs + 32 * chunks.Length;
            using (var stream = new MemoryStream(valid, writable: false))
            using (var reader = new IndexedLabPackReader(stream, suite))
            {
                reader.VerifyAll();
                foreach (byte[] chunk in chunks.Reverse())
                {
                    using var digest = new ChunkDigest(suite);
                    digest.Append(chunk);
                    string key = digest.Finish().Value.ToHexLower();
                    if (!reader.Read(key, chunk.Length, false).Bytes.AsSpan().SequenceEqual(chunk))
                        throw new InvalidDataException("Indexed read mismatch.");
                }
            }

            void Reject(string label, byte[] bytes)
            {
                SHA256.HashData(bytes.AsSpan(0, bytes.Length - 32)).CopyTo(bytes, bytes.Length - 32);
                try
                {
                    using var stream = new MemoryStream(bytes, writable: false);
                    using var reader = new IndexedLabPackReader(stream, suite);
                    reader.VerifyAll();
                }
                catch (Exception ex) when (ex is InvalidDataException or EndOfStreamException)
                {
                    labels.Add(name + ":" + label);
                    return;
                }
                throw new InvalidDataException("Accepted malformed index: " + label);
            }
            void Change(string label, int at, int value)
            {
                byte[] b = (byte[])valid.Clone();
                BinaryPrimitives.WriteInt32LittleEndian(b.AsSpan(at), value);
                Reject(label, b);
            }

            Change("count-overflow", 20, int.MaxValue);
            Change("header-index", 40, 0);
            Change("footer-index", valid.Length - 104 + 24, 0);
            Change("group-gap", gs, 65);
            Change("group-stored", gs + 8, int.MaxValue);
            Change("group-raw", gs + 12, 1048577);
            Change("group-count", gs + 20, 0);
            Change("group-encoding", gs + 24, 2);
            Change("group-crc", gs + 28, 0);
            Change("chunk-group", cs, 1);
            Change("chunk-gap", cs + 4, 1);
            Change("chunk-length", cs + 8, 0);
            Change("chunk-reserved", cs + 12, 1);
            Change("hash-ordinal-outside", hs + 32, int.MaxValue);
            Change("hash-ordinal-duplicate", hs + 36 + 32, BinaryPrimitives.ReadInt32LittleEndian(valid.AsSpan(hs + 32)));
            byte[] duplicate = (byte[])valid.Clone();
            duplicate.AsSpan(hs, 32).CopyTo(duplicate.AsSpan(hs + 36, 32));
            Reject("hash-key-duplicate", duplicate);
            byte[] swapped = (byte[])valid.Clone();
            byte[] first = swapped.AsSpan(hs, 36).ToArray();
            swapped.AsSpan(hs + 36, 36).CopyTo(swapped.AsSpan(hs));
            first.CopyTo(swapped, hs + 36);
            Reject("hash-key-unsorted", swapped);
            byte[] wrong = (byte[])valid.Clone();
            int a = BinaryPrimitives.ReadInt32LittleEndian(wrong.AsSpan(hs + 32));
            int bOrdinal = BinaryPrimitives.ReadInt32LittleEndian(wrong.AsSpan(hs + 68));
            BinaryPrimitives.WriteInt32LittleEndian(wrong.AsSpan(hs + 32), bOrdinal);
            BinaryPrimitives.WriteInt32LittleEndian(wrong.AsSpan(hs + 68), a);
            Reject("hash-ordinal-permutation", wrong);
        }
        File.WriteAllText(Path.Combine(output, "indexed-negative.json"), JsonSerializer.Serialize(labels));
        return 0;
    }
}
