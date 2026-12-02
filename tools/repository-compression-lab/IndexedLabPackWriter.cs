using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;

namespace ChunkShift.Repository.CompressionLab;

// CSCLAB02 is a private size/lookup experiment, not a persisted Repository format.
internal static class IndexedLabPackWriter
{
    private sealed record Group(long Offset, int Stored, int Raw, int First, int Count, int Encoding, uint Crc);
    private sealed record Entry(string Key, int Group, int Offset, int Length);

    internal static void Write(string path, HashSuiteId suite, int bound, bool single, IReadOnlyList<byte[]> chunks)
    {
        if (bound is not (262144 or 1048576) || chunks.Count is < 1 or > 8192 ||
            chunks.Any(c => c.Length is < 1 or > 262144) || chunks.Sum(c => (long)c.Length) > 32L * 1048576)
            throw new InvalidDataException("Writer input limits.");
        int suiteId = suite == HashSuiteIds.Blake3256V1 ? 1 : suite == HashSuiteIds.Sha256V1 ? 2 :
            throw new InvalidDataException("Unsupported suite.");
        var groups = new List<Group>();
        var entries = new List<Entry>();
        using var stream = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
        using var output = new BinaryWriter(stream, System.Text.Encoding.UTF8, leaveOpen: true);
        using var compressor = new Compressor(3);
        output.Write(new byte[64]);
        byte[] raw = new byte[bound];
        int used = 0, first = 0, count = 0;

        void Flush()
        {
            if (count == 0) return;
            byte[] encoded = compressor.Wrap(raw.AsSpan(0, used)).ToArray();
            bool compressed = encoded.Length < used;
            ReadOnlySpan<byte> stored = compressed ? encoded : raw.AsSpan(0, used);
            groups.Add(new Group(stream.Position, stored.Length, used, first, count, compressed ? 1 : 0,
                ~RawPackCrc32C.Append(uint.MaxValue, stored)));
            output.Write(stored);
            first += count;
            count = 0;
            used = 0;
        }

        foreach (byte[] chunk in chunks)
        {
            if (count != 0 && (single || chunk.Length > bound - used)) Flush();
            using var digest = new ChunkDigest(suite);
            digest.Append(chunk);
            entries.Add(new Entry(digest.Finish().Value.ToHexLower(), groups.Count, used, chunk.Length));
            chunk.CopyTo(raw, used);
            used += chunk.Length;
            count++;
        }
        Flush();
        if (entries.Select(e => e.Key).Distinct(StringComparer.Ordinal).Count() != entries.Count)
            throw new InvalidDataException("Duplicate chunk.");

        long groupStart = stream.Position;
        foreach (Group g in groups)
        {
            output.Write(g.Offset);
            output.Write(g.Stored);
            output.Write(g.Raw);
            output.Write(g.First);
            output.Write(g.Count);
            output.Write(g.Encoding);
            output.Write(g.Crc);
        }
        long chunkStart = stream.Position;
        foreach (Entry e in entries)
        {
            output.Write(e.Group);
            output.Write(e.Offset);
            output.Write(e.Length);
            output.Write(new byte[20]);
        }
        long hashStart = stream.Position;
        foreach (var e in entries.Select((entry, ordinal) => (entry.Key, ordinal)).OrderBy(e => e.Key, StringComparer.Ordinal))
        {
            output.Write(Convert.FromHexString(e.Key));
            output.Write(e.ordinal);
        }
        long footer = stream.Position;
        int rawTotal = chunks.Sum(c => c.Length);
        output.Write("CSCLEND2"u8);
        output.Write(footer + 104);
        output.Write(groupStart);
        output.Write(chunkStart);
        output.Write(hashStart);
        output.Write(groups.Count);
        output.Write(entries.Count);
        output.Write(rawTotal);
        output.Write(bound);
        output.Write(new byte[16]);
        output.Flush();
        long sealAt = stream.Position;
        stream.Position = 0;
        output.Write("CSCLAB02"u8);
        output.Write(suiteId);
        output.Write(bound);
        output.Write(groups.Count);
        output.Write(entries.Count);
        output.Write(rawTotal);
        output.Write(0);
        output.Write(groupStart - 64);
        output.Write(groupStart);
        output.Write(new byte[16]);
        output.Flush();
        stream.Position = 0;
        byte[] seal = SHA256.HashData(stream);
        stream.Position = sealAt;
        output.Write(seal);
        output.Flush();
        if (stream.Length != footer + 104)
            throw new InvalidDataException("Writer extent.");
    }
}
