using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;

namespace ChunkShift.Repository.LocalRanges;

internal static class Program
{
    private sealed record Lane(string Name, Mode Mode, Input? Read = null, Output? Write = null);
    private static readonly Mode Sync = new("sync", false, 1);
    private static readonly string[] Columns = new[] { "WallTicks", "Cpu100ns", "AllocBytes", "Calls", "Peak", "Copies", "CopyBytes" };
    private const int Warmups = 2, Rounds = 21;

    public static async Task Main(string[] args)
    {
        if (args is not ["check" or "sample" or "trace"])
            throw new ArgumentException("Expected one of check, sample, trace.");
        string directory = Directory.CreateTempSubdirectory("e1-").FullName;
        try
        {
            var fixture = await Fixture.Build(directory);
            bool sample = args[0] == "sample";
            var controls = args[0] == "check" ? await Controls.Run(fixture, directory) : [];
            List<object> cases = [];
            foreach (var work in fixture.Cases)
                cases.Add(await Run(fixture, work, directory, sample, args[0] == "trace"));
            using var process = Process.GetCurrentProcess();
            var pack = fixture.Cases[0].Pack;
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                Experiment = "REPO-REMOTE-001", Command = args[0],
                RuntimeInformation.FrameworkDescription, RuntimeInformation.OSDescription,
                Arch = RuntimeInformation.ProcessArchitecture.ToString(), Environment.ProcessorCount,
                Tiered = Environment.GetEnvironmentVariable("DOTNET_TieredCompilation"),
                Warmups = sample ? Warmups : 0, Rounds = sample ? Rounds : 1,
                Stopwatch.Frequency, process.PeakWorkingSet64,
                Catalog = pack.Generation.ToHexLower(), Pack = pack.Digest.ToHexLower(), pack.Bytes, pack.Frames,
                Controls = controls, Cases = cases,
                Columns
            }));
        }
        finally { Directory.Delete(directory, recursive: true); }
    }

    private static IEnumerable<Lane> Lanes(Work work)
    {
        foreach (var mode in new Mode[] { Sync, new("async", true, 1), new("async4", true, 4) })
        {
            foreach (var input in Enum.GetValues<Input>())
            {
                if (mode.Depth > 1 && work.Extents.Length == 1 && input != Input.Individual) continue;
                yield return new($"read.{work.Name}-{input}-{mode.Name}", mode, Read: input);
            }
            foreach (var output in Enum.GetValues<Output>())
            {
                if (mode.Depth > 1 && output != Output.Offset) continue;
                yield return new($"write.{work.Name}-{output}-{mode.Name}", mode, Write: output);
            }
        }
    }

    private static async Task<object> Run(Fixture fixture, Work work, string directory, bool sample, bool trace)
    {
        // Prepare once, outside measurement. Compare read and output stages independently.
        using var source = File.OpenHandle(fixture.Path);
        var verified = await Transfer.Read(source, work, Input.Contiguous, Sync, new(), default);
        CheckRead(work, fixture.Image, verified);
        var lanes = Lanes(work).ToArray();
        var rows = lanes.ToDictionary(lane => lane, _ => new List<long[]>());
        for (int round = sample ? -Warmups : 0; round < (sample ? Rounds : 1); round++)
        {
            for (int j = 0; j < lanes.Length; j++)
            {
                int slot = ((round & 1) == 0 ? j : lanes.Length - 1 - j);
                var lane = lanes[(slot + Math.Max(0, round) / 2) % lanes.Length];
                string file = System.IO.Path.Combine(directory, lane.Name + ".e1");
                long[] row;
                if (lane.Read is { } input)
                {
                    if (trace) File.Copy(fixture.Path, file); // Filter individual descriptors in strace only.
                    using var handle = File.OpenHandle(trace ? file : fixture.Path, options: lane.Mode.Options);
                    var stats = new Counters();
                    var start = Clock.Start();
                    var actual = await Transfer.Read(handle, work, input, lane.Mode, stats, default);
                    row = start.Finish(stats);
                    CheckRead(work, fixture.Image, actual);
                }
                else
                {
                    using (var output = new FileStream(file, FileMode.Create, FileAccess.Write,
                        FileShare.None, bufferSize: 1, lane.Mode.Options))
                    {
                        var stats = new Counters();
                        var start = Clock.Start();
                        await Transfer.Write(output, verified, lane.Write!.Value, lane.Mode, stats, default);
                        row = start.Finish(stats);
                        if (RandomAccess.GetLength(output.SafeFileHandle) != work.Expected.Length)
                            throw new InvalidDataException("Stale output.");
                    }
                    if (!File.ReadAllBytes(file).AsSpan().SequenceEqual(work.Expected))
                        throw new InvalidDataException("Output mismatch.");
                }
                ValidateRow(work, lane, row);
                if (round >= 0) rows[lane].Add(row);
            }
        }
        return new
        {
            work.Name, work.Selected, work.Transfer, Gap = work.Transfer - work.Selected,
            Output = work.Expected.Length, OutputHash = Convert.ToHexStringLower(SHA256.HashData(work.Expected)),
            Ranges = work.Extents.Select(e => new { e.Range.Offset, e.Range.Length, e.Pieces }),
            Lanes = rows.Select(pair => Summarize(pair.Key, pair.Value, sample)),
        };
    }

    private static void ValidateRow(Work work, Lane lane, long[] row)
    {
        int count = work.Window.Occurrences.Values.Sum(s => s.Count);
        int pieces = work.Extents.Sum(e => e.Pieces.Length);
        int reads = lane.Read == Input.Individual ? pieces : work.Extents.Length;
        int writes = lane.Write is Output.Ordered or Output.Offset ? count : 1;
        int copies = lane.Read != null ? lane.Read == Input.Contiguous ? work.Extents.Length : pieces
            : lane.Write == Output.Assemble ? count : 0;
        int bytes = lane.Read != null ? work.Transfer : lane.Write == Output.Assemble ? work.Expected.Length : 0;
        if ((lane.Read != null ? row[3] < reads : row[3] != writes) ||
            row[4] < 1 || row[4] > lane.Mode.Depth || row[5] != copies || row[6] != bytes)
            throw new InvalidDataException($"Invalid IO accounting in {lane.Name}.");
    }

    private static void CheckRead(Work work, byte[] image, VerifiedWindow result)
    {
        for (int i = 0; i < work.Extents.Length; i++)
        {
            var range = work.Extents[i].Range;
            if (!image.AsSpan((int)range.Offset, range.Length).SequenceEqual(result.Images[i]))
                throw new InvalidDataException("Transferred bytes differ, including gap.");
        }
        if (result.Physical.SequenceEqual(result.Ordered)) throw new InvalidDataException("Trivial write order.");
        foreach (var slice in result.Ordered)
            if (!slice.Bytes.Span.SequenceEqual(work.Expected.AsSpan(slice.Offset, slice.Bytes.Length)))
                throw new InvalidDataException("Logical slice mismatch.");
    }

    private static object Summarize(Lane lane, List<long[]> rows, bool sample)
    {
        long Rank(int column, int p) => rows.Select(r => r[column]).Order().ElementAt((rows.Count * p - 1) / 100);
        double Us(int p) => Math.Round(Rank(0, p) * 1e6 / Stopwatch.Frequency, 2);
        // Trace and functional controls are never timing results.
        return new
        {
            lane.Name, lane.Mode.Depth,
            MaxInFlight = rows.Max(r => r[4]), Calls = rows.Max(r => r[3]),
            Copies = rows[0][5], CopyBytes = rows[0][6],
            Sample = sample ? new
            {
                WallUsP50 = Us(50), WallUsP95 = Us(95),
                CpuUsP50 = Rank(1, 50) / 10.0, CpuUsP95 = Rank(1, 95) / 10.0,
                AllocP50 = Rank(2, 50), AllocP95 = Rank(2, 95), Rows = rows
            } : null,
        };
    }

    private readonly record struct Clock(long Alloc, long Cpu, long Wall)
    {
        internal static Clock Start() =>
            new(GC.GetTotalAllocatedBytes(true), Environment.CpuUsage.TotalTime.Ticks, Stopwatch.GetTimestamp());

        internal long[] Finish(Counters stats)
        {
            long wall = Stopwatch.GetTimestamp() - Wall;
            long cpu = Environment.CpuUsage.TotalTime.Ticks - Cpu;
            long alloc = GC.GetTotalAllocatedBytes(true) - Alloc;
            return [wall, cpu, alloc, stats.Calls, stats.Peak, stats.Copies, stats.CopyBytes];
        }
    }
}
