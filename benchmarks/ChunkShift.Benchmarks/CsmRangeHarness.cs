using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.Json;
using ChunkShift.Hashing;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

namespace ChunkShift.Benchmarks;

// CSM-RANGE-001. Generated metadata only. Measure admission and repeated
// requests separately on the same descriptor. No payload or transport work.
internal static class CsmRangeHarness
{
    private const int ChunkBytes = 4096;
    private static readonly HashSuiteId Suite = HashSuiteIds.Sha256V1;
    private static readonly JsonSerializerOptions Output = new() { WriteIndented = true };

    internal static int Run(string[] args)
    {
        if (args.Length is not (2 or 3) || (args.Length == 3 && args[2] != "indexed") ||
            !int.TryParse(args[0], out int count) ||
            count is not (10_000 or 1_000_000 or 100_000_000) ||
            !int.TryParse(args[1], out int rounds) || rounds is < 1 or > 5)
            return 2;

        RunAsync(count, rounds, args.Length == 3).GetAwaiter().GetResult();
        return 0;
    }

    private static async Task RunAsync(int count, int rounds, bool indexedOnly)
    {
        var ids = new ChunkId[8192];
        var bytes = new byte[ChunkBytes];
        var random = new Random(134);
        for (int i = 0; i < ids.Length; i++)
        {
            random.NextBytes(bytes);
            ids[i] = new ChunkId(HashSuiteHasher.Hash(Suite, bytes));
        }

        using (var warm = new Fixture())
        {
            await WriteAsync(warm, ids, 10_000).ConfigureAwait(false);
            _ = await MeasureAsync(warm, ids, 1).ConfigureAwait(false);
        }

        using var fixture = new Fixture();
        await WriteAsync(fixture, ids, count).ConfigureAwait(false);
        var results = await MeasureAsync(fixture, ids, rounds, indexedOnly).ConfigureAwait(false);
        using var process = Process.GetCurrentProcess();
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            ExperimentId = "CSM-RANGE-001",
            Runtime = RuntimeInformation.FrameworkDescription,
            Architecture = RuntimeInformation.ProcessArchitecture.ToString(),
            HashSuite = Suite.Value,
            Chunks = count,
            IndexedOnly = indexedOnly,
            ChunkBytes,
            IndexEntries = (count + 4095) / 4096,
            ManifestBytes = fixture.Length,
            PeakWorkingSetBytes = process.PeakWorkingSet64,
            Results = results,
        }, Output));
    }

    private static async Task WriteAsync(Fixture fixture, ChunkId[] ids, int count)
    {
        using var encoder = await CsmEncoderSession.CreateAsync(fixture, Suite,
            new ChunkingProfileId("lab.logical.range.v1"), default, true, default).ConfigureAwait(false);
        for (int i = 0; i < count; i++)
            await encoder.AppendAsync(ids[i % ids.Length], ChunkBytes, default).ConfigureAwait(false);
        await encoder.CompleteAsync(default).ConfigureAwait(false);
        await fixture.FlushAsync().ConfigureAwait(false);
        fixture.Position = 0;
    }

    private static async Task<List<Sample>> MeasureAsync(Fixture source, ChunkId[] ids, int rounds,
        bool indexedOnly = false)
    {
        var samples = new List<Sample>();
        long allocated = GC.GetTotalAllocatedBytes(precise: true);
        long began = Stopwatch.GetTimestamp();
        var (verification, index) = await CsmRangeIndex.PrepareAsync(source).ConfigureAwait(false);
        double total = Stopwatch.GetElapsedTime(began).TotalMilliseconds;
        long cost = GC.GetTotalAllocatedBytes(precise: true) - allocated;
        if (!verification.IsValid || index == null || source.BytesRead != source.Length)
            throw new InvalidDataException("Failed CSM admission.");
        var info = index.Manifest;
        samples.Add(new("prepare", 0, "all", 0, 0, 0, source.BytesRead, source.Calls,
            info.ChunkBlockCount, cost, null, total));

        for (int round = 0; round < rounds; round++)
        {
            foreach (long length in new long[] { 1, 8 << 20 })
            {
                foreach (var (position, start) in new[]
                {
                    ("start", 17L),
                    ("middle", (info.ContentLength - length) / 2 + 17),
                    ("end", info.ContentLength - length),
                })
                {
                    bool accelerated = indexedOnly || round % 2 == 0;
                    for (int step = 0; step < (indexedOnly ? 1 : 2); step++)
                    {
                        samples.Add(await QueryAsync(source, ids, index, accelerated,
                            round + 1, position, start, length).ConfigureAwait(false));
                        accelerated = !accelerated;
                    }
                }
            }
        }

        return samples;
    }

    private static async Task<Sample> QueryAsync(Fixture source, ChunkId[] ids, CsmRangeIndex index,
        bool accelerated, int round, string position, long start, long length)
    {
        long before = source.BytesRead, calls = source.Calls, covered = 0, first = 0;
        int slices = 0;
        long allocated = GC.GetTotalAllocatedBytes(precise: true);
        long began = Stopwatch.GetTimestamp();
        long blocks;
        if (accelerated)
        {
            blocks = await index.ReadAsync(start, length, Check).ConfigureAwait(false);
        }
        else
        {
            source.Position = 0;
            var result = await CsmRanges.ReadForwardAsync(source, start, length, Check).ConfigureAwait(false);
            if (!result.IsValid || result.Manifest.ManifestId != index.Manifest.ManifestId ||
                source.BytesRead - before != source.Length)
                throw new InvalidDataException("Wrong forward verdict or read count.");
            blocks = result.Manifest.ChunkBlockCount;
        }

        double elapsed = Stopwatch.GetElapsedTime(began).TotalMilliseconds;
        long cost = GC.GetTotalAllocatedBytes(precise: true) - allocated;
        long blockSize = 4096L * ChunkBytes;
        long firstBlock = start / blockSize;
        long endBlock = (start + length + blockSize - 1) / blockSize;
        if (covered != length || first == 0 || (accelerated && blocks != endBlock - firstBlock))
            throw new InvalidDataException("Incorrect range coverage or CBLK count.");
        return new(accelerated ? "bidx" : "forward", round, position, start, length,
            slices, source.BytesRead - before, source.Calls - calls, blocks, cost,
            Stopwatch.GetElapsedTime(began, first).TotalMilliseconds, elapsed);

        ValueTask Check(CsmSlice slice, CancellationToken _)
        {
            if (slices == 0) first = Stopwatch.GetTimestamp();
            long expected = (start + covered) / ChunkBytes;
            long within = (start + covered) % ChunkBytes;
            if (slice.Chunk.Index != expected || slice.Chunk.Offset != expected * ChunkBytes ||
                slice.Chunk.Length != ChunkBytes || slice.Chunk.Id != ids[expected % ids.Length] ||
                slice.HashSuite != Suite || slice.Offset != within ||
                slice.Length != Math.Min(length - covered, ChunkBytes - within))
                throw new InvalidDataException("Wrong occurrence.");
            covered += slice.Length;
            slices++;
            return ValueTask.CompletedTask;
        }
    }

    private sealed record Sample(string Mode, int Round, string Position, long Start, long Length,
        int Slices, long ReadBytes, long ReadCalls, long DecodedBlocks, long AllocatedBytes, double? FirstMs, double TotalMs);

    private sealed class Fixture() : FileStream(Path.Combine(Path.GetTempPath(), Path.GetRandomFileName()),
        FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None, 1, FileOptions.DeleteOnClose)
    {
        internal long BytesRead { get; private set; }
        internal long Calls { get; private set; }

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            int read = await base.ReadAsync(buffer, cancellationToken).ConfigureAwait(false);
            Calls++;
            BytesRead = checked(BytesRead + read);
            return read;
        }
    }
}
