using System.Diagnostics;

namespace ChunkShift.Repository.PackV1Bench;

internal sealed record Measurement(long Elapsed, long Cpu100ns, long Allocated);

internal readonly struct Clock
{
    internal static readonly long Cost = TimestampCost();
    private readonly long _elapsed;
    private readonly long _cpu;
    private readonly long _allocated;

    public Clock()
    {
        _cpu = Environment.CpuUsage.TotalTime.Ticks;
        _allocated = GC.GetTotalAllocatedBytes(precise: true);
        _elapsed = Stopwatch.GetTimestamp();
    }

    internal Measurement End()
    {
        long elapsed = Stopwatch.GetTimestamp() - _elapsed;
        long allocated = GC.GetTotalAllocatedBytes(precise: true) - _allocated;
        long cpu = Environment.CpuUsage.TotalTime.Ticks - _cpu;
        return new Measurement(elapsed, cpu, allocated);
    }

    private static long TimestampCost()
    {
        long[] times = new long[10001];
        for (int i = 0; i < times.Length; ++i)
        {
            long start = Stopwatch.GetTimestamp();
            times[i] = Stopwatch.GetTimestamp() - start;
        }
        Array.Sort(times);
        return times[5000];
    }
}
