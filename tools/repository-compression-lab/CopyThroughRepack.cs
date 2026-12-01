using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.CompressionLab;

// A private experimental repack. No codec invocation in this class.
// The output is not published; caller must independently verify it first.
internal static class CopyThroughRepack
{
    internal sealed record Selection(CopyThroughSource Source, IReadOnlyList<string> Keys);
    internal sealed record Movement(int Source, int Group, string EncodedSha256, int Stored, int Raw, int Encoding);
    internal sealed record Result(long PayloadReadBytes, long PayloadWrittenBytes, long MetadataWrittenBytes,
        long PhysicalBytes, long OutputWriteBytes, long DestinationSealReadBytes, int Groups, int Chunks, int RawBytes,
        Movement[] Movements);

    private sealed record Planned(int Source, int Ordinal, CopyThroughSource.Group Group);
    private sealed record Entry(string Key, int Group, int Offset, int Length);

    internal static Result Write(string path, HashSuiteId suite, int bound, IReadOnlyList<Selection> inputs)
    {
        CopyThroughSource.Require(bound is 262144 or 1048576 && inputs.Count is > 0 and <= 32, "Plan bounds.");
        var planned = new List<Planned>();
        var keys = new HashSet<string>(StringComparer.Ordinal);
        long raw = 0, payload = 0;
        for (int s = 0; s < inputs.Count; s++)
        {
            Selection input = inputs[s];
            CopyThroughSource.Require(input.Source.Suite == suite && input.Keys.Count is > 0 and <= 8192,
                "Selection suite/count.");
            var requested = new HashSet<string>(input.Keys, StringComparer.Ordinal);
            CopyThroughSource.Require(requested.Count == input.Keys.Count, "Duplicate requested key.");
            for (int g = 0; g < input.Source.Groups.Count; g++)
            {
                var group = input.Source.Groups[g];
                int selected = group.Chunks.Count(c => requested.Contains(c.Key));
                if (selected == 0) continue;
                CopyThroughSource.Require(selected == group.Chunks.Count, "Partial group requires rewrite.");
                CopyThroughSource.Require(group.Raw <= bound, "Destination group bound.");
                foreach (var chunk in group.Chunks)
                {
                    CopyThroughSource.Require(requested.Remove(chunk.Key) && keys.Add(chunk.Key),
                        "Duplicate logical key in destination.");
                }
                raw += group.Raw;
                payload += group.Stored;
                planned.Add(new Planned(s, g, group));
                CopyThroughSource.Require(raw <= 32L * 1048576 && keys.Count <= 8192 && planned.Count <= 8192,
                    "Destination limits.");
            }
            CopyThroughSource.Require(requested.Count == 0, "Missing requested key.");
        }
        CopyThroughSource.Require(planned.Count > 0, "Empty plan.");
        long metadata = 168L + 68L * keys.Count + 32L * planned.Count;
        long physical = payload + metadata;
        CopyThroughSource.Require(physical <= 40L * 1048576, "Physical limit.");

        bool created = false;
        try
        {
            using var stream = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
            created = true;
            using var output = new BinaryWriter(stream, System.Text.Encoding.UTF8, leaveOpen: true);
            output.Write(new byte[64]);
            var entries = new List<Entry>();
            var offsets = new List<long>();
            var movements = new List<Movement>();
            long moved = 0;
            for (int i = 0; i < planned.Count; i++)
            {
                Planned p = planned[i];
                byte[] body = inputs[p.Source].Source.ReadEncoded(p.Ordinal);
                offsets.Add(stream.Position);
                output.Write(body);
                moved += body.Length;
                foreach (var chunk in p.Group.Chunks)
                    entries.Add(new Entry(chunk.Key, i, chunk.Offset, chunk.Length));
                movements.Add(new Movement(p.Source, p.Ordinal, p.Group.EncodedSha256,
                    p.Group.Stored, p.Group.Raw, p.Group.Encoding));
            }
            CopyThroughSource.Require(moved == payload && entries.Count == keys.Count, "Copy ledger.");
            long gs = stream.Position;
            int first = 0;
            for (int i = 0; i < planned.Count; i++)
            {
                var group = planned[i].Group;
                output.Write(offsets[i]);
                output.Write(group.Stored);
                output.Write(group.Raw);
                output.Write(first);
                output.Write(group.Chunks.Count);
                output.Write(group.Encoding);
                output.Write(group.Crc);
                first += group.Chunks.Count;
            }
            long cs = stream.Position;
            foreach (Entry e in entries)
            {
                output.Write(e.Group);
                output.Write(e.Offset);
                output.Write(e.Length);
                output.Write(new byte[20]);
            }
            long hs = stream.Position;
            foreach (var e in entries.Select((entry, ordinal) => (entry.Key, ordinal))
                .OrderBy(e => e.Key, StringComparer.Ordinal))
            {
                output.Write(Convert.FromHexString(e.Key));
                output.Write(e.ordinal);
            }
            output.Write("CSCLEND2"u8);
            output.Write(physical);
            output.Write(gs);
            output.Write(cs);
            output.Write(hs);
            output.Write(planned.Count);
            output.Write(entries.Count);
            output.Write(checked((int)raw));
            output.Write(bound);
            output.Write(new byte[16]);
            output.Flush();
            long sealAt = stream.Position;
            CopyThroughSource.Require(sealAt == physical - 32, "Seal geometry.");
            stream.Position = 0;
            output.Write("CSCLAB02"u8);
            output.Write(suite == HashSuiteIds.Blake3256V1 ? 1 : suite == HashSuiteIds.Sha256V1 ? 2 :
                throw new InvalidDataException("Suite."));
            output.Write(bound);
            output.Write(planned.Count);
            output.Write(entries.Count);
            output.Write(checked((int)raw));
            output.Write(0);
            output.Write(payload);
            output.Write(gs);
            output.Write(new byte[16]);
            output.Flush();
            stream.Position = 0;
            byte[] seal = SHA256.HashData(stream);
            stream.Position = sealAt;
            output.Write(seal);
            output.Flush();
            CopyThroughSource.Require(stream.Length == physical, "Output extent.");
            return new Result(moved, moved, metadata, physical, physical + 64, sealAt, planned.Count,
                entries.Count, checked((int)raw), movements.ToArray());
        }
        catch
        {
            if (created) File.Delete(path);
            throw;
        }
    }
}
