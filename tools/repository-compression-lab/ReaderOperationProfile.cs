using System.Diagnostics;

namespace ChunkShift.Repository.CompressionLab;

// Optional diagnostic elapsed-time attribution, not sampling CPU or an
// acceptance benchmark. Stages are disjoint; no per-call record allocation.
// The reader is single-owner, as before. Drain occurs outside phase timing.
internal sealed class ReaderOperationProfile
{
    internal enum Stage
    {
        ImageSha, CompressedOpen, RawVerify, Inventory, Lookup, PayloadRead,
        StoredCrc, ZstdEnvelope, ZstdDecode, LogicalHash, OutputAlloc, OutputCopy
    }

    internal sealed record Counter(string Name, long Calls, long Bytes, long Ticks);

    private readonly long[] _calls = new long[Enum.GetValues<Stage>().Length];
    private readonly long[] _bytes = new long[Enum.GetValues<Stage>().Length];
    private readonly long[] _ticks = new long[Enum.GetValues<Stage>().Length];

    internal void Record(Stage stage, long start, long bytes = 0)
    {
        long elapsed = Stopwatch.GetTimestamp() - start;
        if (elapsed < 0 || bytes < 0)
            throw new InvalidDataException("Profile counter.");
        int i = (int)stage;
        checked
        {
            _calls[i]++;
            _bytes[i] += bytes;
            _ticks[i] += elapsed;
        }
    }

    internal Counter[] Drain()
    {
        var counters = new List<Counter>();
        foreach (Stage stage in Enum.GetValues<Stage>())
        {
            int i = (int)stage;
            if (_calls[i] != 0)
                counters.Add(new Counter(stage.ToString(), _calls[i], _bytes[i], _ticks[i]));
        }
        Array.Clear(_calls);
        Array.Clear(_bytes);
        Array.Clear(_ticks);
        return counters.ToArray();
    }

    internal static long[] TimerPairs()
    {
        var ticks = new long[64];
        for (int i = 0; i < ticks.Length; i++)
        {
            long start = Stopwatch.GetTimestamp();
            ticks[i] = Stopwatch.GetTimestamp() - start;
        }
        return ticks;
    }
}
