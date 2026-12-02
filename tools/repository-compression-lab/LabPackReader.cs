using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;
using ZstdSharp.Unsafe;

namespace ChunkShift.Repository.CompressionLab;

// Independent of writer, with bounded stream reads and no writer-side locations.
internal static class LabPackReader
{
    private const int MiB = 1048576;
    internal sealed record ChunkRow(string Key, int Length, string Sha256);
    internal sealed record Result(long PhysicalBytes, long PayloadBytes, long MetadataBytes,
        int Groups, int RawGroups, int RawBytes, ChunkRow[] Chunks);

    internal static Result Verify(Stream source, HashSuiteId expectedSuite)
    {
        Require(source.CanRead && source.CanSeek && source.Length is >= 125 and <= 40L * MiB, "File extent.");
        long end = source.Length - 32;
        // Seal is internal consistency, not external authenticity.
        source.Position = 0;
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        byte[] window = new byte[65536];
        long left = end;
        while (left > 0)
        {
            int take = (int)Math.Min(left, window.Length);
            source.ReadExactly(window.AsSpan(0, take));
            hash.AppendData(window.AsSpan(0, take));
            left -= take;
        }
        byte[] seal = new byte[32];
        source.ReadExactly(seal);
        Require(CryptographicOperations.FixedTimeEquals(hash.GetHashAndReset(), seal), "File seal.");
        source.Position = 0;
        byte[] header = Take(source, 32, end);
        Require(header.AsSpan(0, 8).SequenceEqual("CSCLAB01"u8), "Magic.");
        HashSuiteId suite = I32(header, 8) switch
        {
            1 => HashSuiteIds.Blake3256V1,
            2 => HashSuiteIds.Sha256V1,
            _ => throw new InvalidDataException("Suite.")
        };
        Require(suite == expectedSuite, "Suite mismatch.");
        int bound = I32(header, 12), groupCount = I32(header, 16), chunkCount = I32(header, 20),
            rawTotal = I32(header, 24);
        Require(bound is 262144 or MiB && groupCount is > 0 and <= 8192 &&
            chunkCount >= groupCount && chunkCount <= 8192 && rawTotal is > 0 and <= 32 * MiB &&
            I32(header, 28) == 0, "Header bounds.");
        Require(end - source.Position >= 24L * groupCount + 36L * chunkCount, "Metadata extent.");
        using var decoder = new Decompressor();
        decoder.SetParameter(ZSTD_dParameter.ZSTD_d_windowLogMax, 20);
        var rows = new List<ChunkRow>(chunkCount);
        var keys = new HashSet<string>(StringComparer.Ordinal);
        long payload = 0;
        int rawSeen = 0, rawGroups = 0;
        for (int g = 0; g < groupCount; g++)
        {
            byte[] gh = Take(source, 24, end);
            int raw = I32(gh, 0), stored = I32(gh, 4), count = I32(gh, 8), encoding = I32(gh, 12);
            Require(raw > 0 && raw <= bound && raw <= rawTotal - rawSeen && stored > 0 && stored <= raw &&
                count > 0 && count <= chunkCount - rows.Count && I32(gh, 20) == 0 &&
                ((encoding == 0 && stored == raw) || (encoding == 1 && stored < raw)), "Group bounds.");
            Require(end - source.Position >= 36L * count + stored, "Group extent.");
            byte[] table = Take(source, 36 * count, end);
            int sum = 0;
            for (int i = 0; i < count; i++)
            {
                int n = I32(table, i * 36 + 32);
                Require(n > 0 && n <= 262144 && n <= raw - sum, "Chunk extent.");
                sum += n;
            }
            Require(sum == raw, "Group coverage.");
            byte[] encoded = Take(source, stored, end);
            Require(~RawPackCrc32C.Append(uint.MaxValue, encoded) ==
                BinaryPrimitives.ReadUInt32LittleEndian(gh.AsSpan(16)), "Stored CRC32C.");
            byte[] decoded;
            if (encoding == 0)
            {
                rawGroups++;
                decoded = encoded;
            }
            else
            {
                LabZstdEnvelope.Validate(encoded, raw);
                decoded = new byte[raw];
                try
                {
                    Require(decoder.Unwrap(encoded, decoded) == raw, "Decoded extent.");
                }
                catch (ZstdException ex)
                {
                    throw new InvalidDataException("Zstd decode.", ex);
                }
            }
            int offset = 0;
            for (int i = 0; i < count; i++)
            {
                int n = I32(table, i * 36 + 32);
                ReadOnlySpan<byte> content = decoded.AsSpan(offset, n);
                using var digest = new ChunkDigest(suite);
                digest.Append(content);
                string key = Convert.ToHexStringLower(table.AsSpan(i * 36, 32));
                Require(digest.Finish().Value.ToHexLower() == key && keys.Add(key), "Logical key or duplicate.");
                rows.Add(new ChunkRow(key, n, Convert.ToHexStringLower(SHA256.HashData(content))));
                offset += n;
            }
            rawSeen += raw;
            payload += stored;
        }
        Require(source.Position == end && source.Length == end + 32 && rows.Count == chunkCount &&
            rawSeen == rawTotal, "Final coverage.");
        long metadata = 64L + 24L * groupCount + 36L * chunkCount;
        Require(source.Length == payload + metadata, "Physical ledger.");
        return new Result(source.Length, payload, metadata, groupCount, rawGroups, rawSeen, rows.ToArray());
    }

    private static byte[] Take(Stream stream, int count, long end)
    {
        Require(count >= 0 && stream.Position <= end && count <= end - stream.Position, "Truncated extent.");
        byte[] result = new byte[count];
        stream.ReadExactly(result);
        return result;
    }

    private static int I32(byte[] data, int at) => BinaryPrimitives.ReadInt32LittleEndian(data.AsSpan(at, 4));

    internal static void Require(bool ok, string reason)
    {
        if (!ok) throw new InvalidDataException(reason);
    }
}
