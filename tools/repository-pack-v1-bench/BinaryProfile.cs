using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.PackV1Bench.Program;
using static ChunkShift.Repository.PackV1Bench.DirectoryControls;

namespace ChunkShift.Repository.PackV1Bench;

internal sealed partial class PathBench
{
    internal sealed record BinaryProfile(int GlobalOrdinal, int RawLength, int StoredLength, string Encoding,
        Observation Crc, Observation Key, Observation Fresh, Observation Reused);

    // A matched single-record diagnostic, outside the end-to-end timers. The
    // first largest logical record is selected without reference to encoding.
    private async Task<BinaryProfile> ProfileAsync(PackIndex[] indexes, int[] owners, bool smoke)
    {
        int global = Enumerable.Range(0, _chunks.Length).MaxBy(i => _chunks[i].Length);
        int pack = owners[global];
        var index = indexes[pack];
        var frame = index.At(global - _packs[pack].Start);
        byte[] raw = await index.ReadVerifiedFrameAsync(frame.Key, frame.RawLength);
        byte[] stored = new byte[frame.StoredLength];
        await index.ReadStoredAsync(frame, stored, default);
        byte[] output = frame.Encoding == PackEncoding.Raw ? stored : new byte[frame.RawLength];
        using var shared = new PackDecoder(_limits);
        var crc = Batch("crc", "binary", 1, stored.Length, 1, () =>
            ~RawPackCrc32C.Append(uint.MaxValue, stored, _limits.AcceleratedCrc), smoke);
        var key = Batch("key", "binary", 1, raw.Length, 1, () =>
        {
            PackInput.VerifyKey(frame.Key, raw);
            return (ulong)raw.Length + raw[0];
        }, smoke);
        var first = Verify(_reverse);
        var second = Verify(!_reverse);
        Require(crc.Result / (ulong)crc.Repeats == frame.Crc32C && output.AsSpan().SequenceEqual(raw),
            "Binary profile mismatch");
        return new(global, raw.Length, stored.Length, frame.Encoding.ToString(), crc, key,
            _reverse ? second : first, _reverse ? first : second);

        Observation Verify(bool reuse) => Batch("verify", reuse ? "reused" : "fresh", 1, stored.Length, 1,
            () =>
            {
                using var decoder = reuse ? null : new PackDecoder(_limits);
                (decoder ?? shared).Verify(frame, stored, output);
                return (ulong)output.Length + output[0];
            }, smoke);
    }
}
