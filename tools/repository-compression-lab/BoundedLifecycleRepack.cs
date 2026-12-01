using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;

namespace ChunkShift.Repository.CompressionLab;

// Single qualified source pack, bounded group-at-a-time assembly.
// No production publication, retention authority or concurrent source mutation.
internal static class BoundedLifecycleRepack
{
    internal sealed record Result(long PhysicalBytes, long PayloadBytes, long MetadataBytes,
        int Groups, int LiveChunks, int RetainedChunks, long LiveBytes, long DeadRawBytes,
        int CopiedGroups, long CopiedBytes, int RewrittenGroups, long RewriteFetched,
        long RewriteDecoded, long RewriteInput, long OutputWriteBytes, long SealReadBytes,
        int TemporaryImages, string? ImageSha256);
    private sealed record Entry(string Key, int Group, int Offset, int Length);
    private sealed record Group(long Offset, int Stored, int Raw, int First, int Count, int Encoding, uint Crc);
    private sealed record Planned(int Ordinal, CopyThroughSource.Chunk[] Live, bool Copy);

    internal static Result Write(string path, Stream sourceStream, HashSuiteId suite, string expectedImageSha256,
        IReadOnlyList<string> liveKeys, bool keepTouched)
    {
        Require(liveKeys.Count <= 8192, "Live key cap.");
        Require(!File.Exists(path) && !Directory.Exists(path), "Destination already exists.");
        var requested = new HashSet<string>(liveKeys, StringComparer.Ordinal);
        Require(requested.Count == liveKeys.Count, "Duplicate live key.");
        var source = new CopyThroughSource(sourceStream, suite, expectedImageSha256);
        var plan = new List<Planned>();
        long liveBytes = 0, retainedRaw = 0;
        int retainedCount = 0;
        for (int i = 0; i < source.Groups.Count; i++)
        {
            var group = source.Groups[i];
            var live = group.Chunks.Where(c => requested.Remove(c.Key)).ToArray();
            if (live.Length == 0) continue;
            bool copy = keepTouched || live.Length == group.Chunks.Count;
            int n = live.Sum(c => c.Length);
            liveBytes += n;
            retainedRaw += copy ? group.Raw : n;
            retainedCount += copy ? group.Chunks.Count : live.Length;
            plan.Add(new Planned(i, live, copy));
        }
        Require(requested.Count == 0 && retainedRaw <= 32L * 1048576 && retainedCount <= 8192 &&
            plan.Count <= 8192, "Missing key or destination cap.");
        if (plan.Count == 0)
            return new Result(0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,null);

        // A qualified reader is created only when the movement needs mixed
        // group rewriting. Its full verification is separate from movement counters.
        using var reader = plan.Any(p => !p.Copy) ? new IndexedLabPackReader(sourceStream, suite) : null;
        reader?.VerifyAll();
        using var compressor = reader is null ? null : new Compressor(3);
        var groups = new List<Group>(plan.Count);
        var entries = new List<Entry>(retainedCount);
        long copiedBytes = 0, fetched = 0, decoded = 0, rewriteInput = 0, payload = 0;
        int copiedGroups = 0, rewrittenGroups = 0;
        bool created = false;
        try
        {
            using var stream = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
            created = true;
            using var output = new BinaryWriter(stream, System.Text.Encoding.UTF8, leaveOpen: true);
            output.Write(new byte[64]);
            foreach (var item in plan)
            {
                var old = source.Groups[item.Ordinal];
                int first = entries.Count;
                long offset = stream.Position;
                int raw, encoding, stored;
                uint crc;
                if (item.Copy)
                {
                    byte[] body = source.ReadEncoded(item.Ordinal);
                    output.Write(body);
                    raw = old.Raw;
                    stored = body.Length;
                    encoding = old.Encoding;
                    crc = old.Crc;
                    foreach (var c in old.Chunks)
                        entries.Add(new Entry(c.Key, groups.Count, c.Offset, c.Length));
                    copiedGroups++;
                    copiedBytes += stored;
                }
                else
                {
                    raw = item.Live.Sum(c => c.Length);
                    Require(raw > 0 && raw <= source.Bound, "Mixed group extent.");
                    byte[] buffer = new byte[raw];
                    int within = 0;
                    reader!.ClearCache();
                    foreach (var c in item.Live)
                    {
                        var read = reader.Read(c.Key, c.Length, true);
                        Require(read.Bytes.Length == c.Length, "Rewrite length.");
                        read.Bytes.CopyTo(buffer, within);
                        entries.Add(new Entry(c.Key, groups.Count, within, c.Length));
                        within += c.Length;
                        fetched += read.Fetched;
                        decoded += read.Decoded;
                        rewriteInput += read.Bytes.Length;
                    }
                    Require(within == raw, "Mixed group coverage.");
                    byte[] encoded = compressor!.Wrap(buffer.AsSpan()).ToArray();
                    bool compressed = encoded.Length < raw;
                    ReadOnlySpan<byte> body = compressed ? encoded : buffer;
                    encoding = compressed ? 1 : 0;
                    stored = body.Length;
                    crc = ~RawPackCrc32C.Append(uint.MaxValue, body);
                    output.Write(body);
                    rewrittenGroups++;
                }
                payload += stored;
                groups.Add(new Group(offset, stored, raw, first, entries.Count - first, encoding, crc));
            }
            reader?.ClearCache();
            Require(entries.Count == retainedCount && groups.Sum(g => (long)g.Raw) == retainedRaw &&
                entries.Select(e => e.Key).Distinct(StringComparer.Ordinal).Count() == entries.Count,
                "Destination inventory.");
            long metadata = 168L + 68L * entries.Count + 32L * groups.Count;
            long physical = payload + metadata;
            Require(physical <= 40L * 1048576, "Physical cap.");
            long gs = stream.Position;
            Require(gs == 64 + payload, "Payload extent.");
            foreach (var g in groups)
            {
                output.Write(g.Offset); output.Write(g.Stored); output.Write(g.Raw);
                output.Write(g.First); output.Write(g.Count); output.Write(g.Encoding); output.Write(g.Crc);
            }
            long cs = stream.Position;
            foreach (var e in entries)
            {
                output.Write(e.Group); output.Write(e.Offset); output.Write(e.Length);
                output.Write(new byte[20]);
            }
            long hs = stream.Position;
            foreach (var e in entries.Select((entry, ordinal) => (entry.Key, ordinal))
                .OrderBy(e => e.Key, StringComparer.Ordinal))
            {
                output.Write(Convert.FromHexString(e.Key)); output.Write(e.ordinal);
            }
            output.Write("CSCLEND2"u8); output.Write(physical);
            output.Write(gs); output.Write(cs); output.Write(hs);
            output.Write(groups.Count); output.Write(entries.Count); output.Write(checked((int)retainedRaw));
            output.Write(source.Bound); output.Write(new byte[16]); output.Flush();
            long sealAt = stream.Position;
            Require(sealAt == physical - 32, "Seal geometry.");
            stream.Position = 0;
            output.Write("CSCLAB02"u8);
            output.Write(suite == HashSuiteIds.Blake3256V1 ? 1 : suite == HashSuiteIds.Sha256V1 ? 2 :
                throw new InvalidDataException("Suite."));
            output.Write(source.Bound); output.Write(groups.Count); output.Write(entries.Count);
            output.Write(checked((int)retainedRaw)); output.Write(0);
            output.Write(payload); output.Write(gs); output.Write(new byte[16]); output.Flush();
            stream.Position = 0;
            byte[] seal = SHA256.HashData(stream);
            stream.Position = sealAt; output.Write(seal); output.Flush();
            Require(stream.Length == physical, "Output extent.");
            // Full destination verification is mandatory, but is not movement I/O.
            using (var verified = new IndexedLabPackReader(stream, suite))
                verified.VerifyAll();
            stream.Position = 0;
            string imageSha = Convert.ToHexStringLower(SHA256.HashData(stream));
            return new Result(physical,payload,metadata,groups.Count,liveKeys.Count,entries.Count,
                liveBytes,retainedRaw-liveBytes,copiedGroups,copiedBytes,rewrittenGroups,fetched,decoded,
                rewriteInput,physical+64,sealAt,0,imageSha);
        }
        catch
        {
            if (created) File.Delete(path);
            throw;
        }
    }

    private static void Require(bool ok, string why)
    {
        if (!ok) throw new InvalidDataException(why);
    }
}
