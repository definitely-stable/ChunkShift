using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;

namespace ChunkShift.Repository.CompressionLab;

// Private synthetic laboratory format only, not a Repository wire contract.
internal static class LabPackWriter
{
    internal static void Write(string path, HashSuiteId suite, int bound, bool single,
        bool forceRaw, IReadOnlyList<byte[]> chunks)
    {
        if (bound is not (262144 or 1048576) || chunks.Count is < 1 or > 8192 ||
            chunks.Any(c => c.Length is < 1 or > 262144) || chunks.Sum(c => (long)c.Length) > 32L * 1048576)
            throw new InvalidDataException("Writer input outside fixture limits.");

        var groups = new List<(int Start, int Count, int Bytes)>();
        int start = 0, count = 0, total = 0;
        foreach (byte[] chunk in chunks)
        {
            if (count != 0 && (single || chunk.Length > bound - total))
            {
                groups.Add((start, count, total));
                start += count;
                count = 0;
                total = 0;
            }
            count++;
            total += chunk.Length;
        }
        groups.Add((start, count, total));

        using var file = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
        using var output = new BinaryWriter(file, System.Text.Encoding.UTF8, leaveOpen: true);
        using var compressor = new Compressor(3);
        output.Write("CSCLAB01"u8);
        output.Write(suite == HashSuiteIds.Blake3256V1 ? 1 : suite == HashSuiteIds.Sha256V1 ? 2 :
            throw new InvalidDataException("Unknown suite."));
        output.Write(bound);
        output.Write(groups.Count);
        output.Write(chunks.Count);
        output.Write(chunks.Sum(c => c.Length));
        output.Write(0);
        foreach (var group in groups)
        {
            byte[] raw = new byte[group.Bytes];
            int offset = 0;
            for (int i = group.Start; i < group.Start + group.Count; i++)
            {
                chunks[i].CopyTo(raw, offset);
                offset += chunks[i].Length;
            }
            byte[] encoded = forceRaw ? raw : compressor.Wrap(raw).ToArray();
            bool compressed = !forceRaw && encoded.Length < raw.Length;
            byte[] stored = compressed ? encoded : raw;
            output.Write(raw.Length);
            output.Write(stored.Length);
            output.Write(group.Count);
            output.Write(compressed ? 1 : 0);
            output.Write(~RawPackCrc32C.Append(uint.MaxValue, stored));
            output.Write(0);
            for (int i = group.Start; i < group.Start + group.Count; i++)
            {
                using var digest = new ChunkDigest(suite);
                digest.Append(chunks[i]);
                byte[] key = Convert.FromHexString(digest.Finish().Value.ToHexLower());
                output.Write(key);
                output.Write(chunks[i].Length);
            }
            output.Write(stored);
        }
        output.Flush();
        file.Position = 0;
        byte[] seal = SHA256.HashData(file);
        output.Write(seal);
        output.Flush();
    }
}
