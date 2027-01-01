using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.CodecScreen;

internal static class Program
{
    private const int Block = 4096, Capacity = 128, PackBytes = 1 << 20;
    private static readonly PackLimits Limits = new()
    {
        AcceleratedCrc = true, MaxFrames = Capacity, MaxPhysicalBytes = PackBytes,
        MaxIndexBytes = Capacity * 60, MaxMetadataBytes = 128 << 10,
        MaxDecodedBytes = Capacity * Block, MaxRawBytes = Block, MaxStoredBytes = Block,
        MaxCandidateBytes = 2 * Block, MaxMaterializedBytes = Block
    };

    private static async Task Main(string[] args)
    {
        if (args is not [var root, "1" or "2"]) throw new ArgumentException("Expected private directory and suite 1 or 2.");
        bool blake = args[1] == "1";
        var suite = blake ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        string[] families = ["assembly", "archive", "png", "assets", "pages", "repeated", "random"];
        int[] levels = [0, 1, 3];
        var thresholds = new[] { Threshold(suite, 1), Threshold(suite, 3) };
        _ = await Cell(root, "assets", suite, 1, true, warmup: true).ConfigureAwait(false);
        var cells = new List<object>();
        for (int i = 0; i < families.Length; i++)
            for (int j = 0; j < levels.Length; j++)
                cells.Add(await Cell(root, families[i], suite, levels[((blake ? j : 2 - j) + i) % 3],
                    (cells.Count % 2 == 0) == blake)
                    .ConfigureAwait(false));
        using var process = Process.GetCurrentProcess();
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            suite = PackLayout.SuiteCode(suite), runtime = RuntimeInformation.FrameworkDescription,
            arch = RuntimeInformation.ProcessArchitecture.ToString(), crc = RawPackCrc32C.AcceleratedBackend,
            peak = process.PeakWorkingSet64, thresholds, cells
        }));
    }

    private static object Threshold(HashSuiteId suite, int level)
    {
        byte[] raw = new byte[1940];
        var key = new ChunkObjectKey(suite, ChunkDigest.Hash(suite, raw));
        using var probe = new PackEncoder(Limits, level, 0);
        int stored = probe.Prepare(raw, key).StoredLength;
        int bps = 5 * (raw.Length - stored);
        using var equal = new PackEncoder(Limits, level, bps);
        using var above = new PackEncoder(Limits, level, bps + 1);
        Check(stored < raw.Length && equal.Prepare(raw, key).Encoding == PackEncoding.ZstdSingleChunk &&
            above.Prepare(raw, key).Encoding == PackEncoding.Raw);
        return new { level, stored, bps };
    }

    // Exercise the seekable reader contract and count returned bytes above OS buffering.
    private sealed class Meter(string path) : FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read)
    {
        internal long Bytes { get; private set; }

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            int read = await base.ReadAsync(buffer, cancellationToken).ConfigureAwait(false);
            Bytes += read;
            return read;
        }
    }

    private static async Task<object> Cell(string root, string family, HashSuiteId suite, int level, bool copyFirst,
        bool warmup = false)
    {
        string directory = Path.Combine(root, warmup ? "warm" : $"{family}-{level}");
        var calls = new PackCodecActivity();
        var limits = Limits with { Activity = calls };
        var times = new Dictionary<string, object>();
        async Task<T> Measure<T>(string phase, Meter source, Func<Task<T>> run)
        {
            long enc = calls.EncoderCalls, dec = calls.DecoderCalls, read = source.Bytes;
            long allocated = GC.GetTotalAllocatedBytes(true);
            var cpu = Environment.CpuUsage.TotalTime;
            long start = Stopwatch.GetTimestamp();
            var value = await run().ConfigureAwait(false);
            var wall = Stopwatch.GetElapsedTime(start);
            var used = Environment.CpuUsage.TotalTime - cpu;
            times.Add(phase, new
            {
                us = wall.TotalMicroseconds, cpuUs = used.TotalMicroseconds,
                alloc = GC.GetTotalAllocatedBytes(true) - allocated,
                read = source.Bytes - read, enc = calls.EncoderCalls - enc, dec = calls.DecoderCalls - dec
            });
            return value;
        }

        using var input = new Meter(Path.Combine(root, family + ".bin"));
        Check(input.Length is > 0 and <= Capacity * Block);
        var buffer = new byte[Block];
        var ingest = await Measure("ingest", input, async () =>
        {
            using var session = new PackIngest(directory, new()
            {
                CompressionLevel = level, MinimumSavingsBps = 500, TargetBytes = PackBytes, Pack = limits,
                MaxOccurrences = 2 * Capacity, MaxLogicalBytes = 2 * Capacity * Block,
                Budget = new() { MaxPacks = 1, MaxLocations = Capacity }
            });
            for (int pass = 0; pass < 2; pass++)
            {
                input.Position = 0;
                while (input.Position < input.Length)
                {
                    var bytes = buffer.AsMemory(0, (int)Math.Min(Block, input.Length - input.Position));
                    await input.ReadExactlyAsync(bytes).ConfigureAwait(false);
                    var key = new ChunkObjectKey(suite, ChunkDigest.Hash(suite, bytes.Span));
                    await session.AppendAsync(bytes, key).ConfigureAwait(false);
                }
            }
            var result = await session.CompleteAsync().ConfigureAwait(false);
            Check(session.CompressionAttempts == (level == 0 ? 0 : result.Sequence.UniqueChunks));
            return result;
        }).ConfigureAwait(false);
        var descriptor = ingest.Packs.Single();
        var occurrences = ingest.Sequence.GetOccurrences();
        using var file = new Meter(ingest.Paths.Single());
        var opened = await Measure("open", file, () => PackReader.OpenIndexAsync(file, limits)).ConfigureAwait(false);
        var trusted = await Measure("verify", file, () =>
            PackVerification.VerifyAsync(file, limits, descriptor, true, default, batchReads: true)).ConfigureAwait(false);
        var index = trusted.Index;
        Check(trusted.MatchedExpected && opened.FrameCount == descriptor.FrameCount);
        var owners = occurrences.DistinctBy(x => x.Key).ToArray();
        Check(owners.Length == index.FrameCount && ingest.Sequence.LogicalBytes == 2 * input.Length);
        int compressed = await Measure("encode", input, async () =>
        {
            using var encoder = new PackEncoder(limits, level, 500);
            int count = 0;
            foreach (var owner in owners)
            {
                var chunk = buffer.AsMemory(0, owner.Length);
                input.Position = owner.Offset;
                await input.ReadExactlyAsync(chunk).ConfigureAwait(false);
                var prepared = encoder.Prepare(chunk, owner.Key);
                Check(index.TryLocate(owner.Key, out var actual) && actual.Encoding == prepared.Encoding &&
                    actual.StoredLength == prepared.StoredLength);
                if (actual.Encoding == PackEncoding.ZstdSingleChunk) count++;
            }
            return count;
        }).ConfigureAwait(false);
        int[] order = Enumerable.Range(0, index.FrameCount).ToArray();
        new Random(138).Shuffle(order.AsSpan());
        var first = index.At(order[0]);
        long example = await Measure("points", file, async () =>
        {
            long bytes = 0;
            foreach (int i in order)
            {
                var frame = index.At(i);
                long before = file.Bytes;
                _ = await index.ReadVerifiedFrameAsync(frame.Key, frame.RawLength).ConfigureAwait(false);
                Check(file.Bytes - before == frame.StoredLength);
                if (i == first.Ordinal) bytes = file.Bytes - before;
            }
            return bytes;
        }).ConfigureAwait(false);
        long restored = await Measure("restore", file, async () =>
        {
            using var output = new FileStream(Path.Combine(directory, "restore.bin"), FileMode.CreateNew);
            foreach (var item in occurrences)
            {
                var raw = await index.ReadVerifiedFrameAsync(item.Key, item.Length).ConfigureAwait(false);
                await output.WriteAsync(raw).ConfigureAwait(false);
            }
            return output.Length;
        }).ConfigureAwait(false);

        var outputs = new Dictionary<string, object> { ["source"] = Pin(descriptor) };
        foreach (bool copy in new[] { copyFirst, !copyFirst })
        {
            string operation = copy ? "copy" : "recode";
            string path = Path.Combine(directory, operation + ".pack");
            var moved = await Measure(operation, file, async () =>
            {
                using var output = new FileStream(path, FileMode.CreateNew);
                using var writer = new PackWriter(output, suite, limits, PackBytes);
                using var encoder = copy ? null : new PackEncoder(limits, level, 500);
                for (int i = 0; i < index.FrameCount; ++i)
                {
                    if (copy) await trusted.CopyFrameAsync(i, writer).ConfigureAwait(false);
                    else
                    {
                        var frame = index.At(i);
                        var raw = await index.ReadVerifiedFrameAsync(frame.Key, frame.RawLength).ConfigureAwait(false);
                        await writer.AppendAsync(encoder!.Prepare(raw, frame.Key)).ConfigureAwait(false);
                    }
                }
                return await writer.CompleteAsync().ConfigureAwait(false);
            }).ConfigureAwait(false);
            using var target = new Meter(path);
            var proof = await Measure(operation + "Verify", target, () => PackReader.VerifyAsync(target, limits, moved))
                .ConfigureAwait(false);
            Check(proof.MatchedExpected && moved.FrameCount == index.FrameCount && moved.PackId != descriptor.PackId);
            for (int i = 0; i < index.FrameCount; i++)
                Check(copy ? proof.Index.At(i) == index.At(i) : proof.Index.At(i).Key == index.At(i).Key);
            outputs.Add(operation, Pin(moved));
        }
        Check(trusted.CopiedFrames == index.FrameCount && trusted.CopiedStoredBytes == ingest.StoredBytes);
        if (warmup)
        {
            await Reject<PackDescriptorMismatchException>(() =>
                PackReader.VerifyAsync(file, limits, descriptor with { PackDigest = default })).ConfigureAwait(false);
            await Reject<PackLimitException>(() =>
                PackReader.VerifyAsync(file, limits with { MaxDecodedBytes = ingest.UniqueRawBytes - 1 }, descriptor))
                .ConfigureAwait(false);
        }
        return new
        {
            family, level, copyFirst, occurrences = occurrences.Length, restored,
            unique = index.FrameCount, raw = ingest.UniqueRawBytes, stored = ingest.StoredBytes,
            compressed, fallback = level == 0 ? 0 : index.FrameCount - compressed,
            point = new { ordinal = first.Ordinal, raw = first.RawLength, stored = example }, outputs, times
        };
    }

    private static object Pin(PackDescriptor pack) => new
    {
        id = pack.PackId.Value.ToHexLower(), digest = pack.PackDigest.Value.ToHexLower(), bytes = pack.PhysicalBytes
    };

    private static async Task Reject<T>(Func<Task> run) where T : Exception
    {
        try { await run().ConfigureAwait(false); }
        catch (T) { return; }
        throw new InvalidDataException("A negative control passed.");
    }

    private static void Check(bool success)
    {
        if (!success) throw new InvalidDataException("Fixed24 codec screen invariant failed.");
    }
}
