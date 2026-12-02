using System.Buffers.Binary;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

// Prepare once outside measurement. Each read child opens only the selected image.
internal static class CompressionA2RealRead
{
    private const int MiB = 1048576;
    private const int Requests = 256;
    private static readonly RawPackReadLimits Limits = new(40L * MiB, 8192, 8192 * 68, 262144);
    private sealed record Frame(string Key, int Length, long Offset, string Sha256, bool Live);
    private sealed record Plan(string SourceSha256, long RawPhysicalBytes, Frame[] Frames);
    private sealed record Snapshot(long Wall, long Cpu, long Alloc, int Gen0, int Gen1, int Gen2, long WorkingSet, long Peak);
    private sealed record Phase(string Name, long WallTicks, long CpuTicks, long AllocatedBytes,
        int Gen0, int Gen1, int Gen2, long WorkingSetBefore, long WorkingSetAfter, long ProcessPeakAfter);
    private sealed record Reads(int Count, long LogicalBytes, long FetchedBytes, long MaterializedRawBytes,
        string OutputSha256, long[] LatencyTicks);

    private static void Require(bool ok, string why)
    {
        if (!ok) throw new InvalidDataException(why);
    }

    private static HashSuiteId Suite(string name) => name switch
    {
        "sha256" => HashSuiteIds.Sha256V1,
        "blake3" => HashSuiteIds.Blake3256V1,
        _ => throw new InvalidDataException("Suite.")
    };

    private static ChunkObjectKey Key(HashSuiteId suite, string key) =>
        new(suite, new ChunkId(Hash256.FromBytes(Convert.FromHexString(key))));

    private static string Sha(FileStream s)
    {
        s.Position = 0;
        string digest = Convert.ToHexStringLower(SHA256.HashData(s));
        s.Position = 0;
        return digest;
    }

    private static Plan Load(string path)
    {
        Require(new FileInfo(path).Length <= 4L * MiB, "Plan cap.");
        var plan = JsonSerializer.Deserialize<Plan>(File.ReadAllText(path)) ?? throw new InvalidDataException("Plan.");
        var f = plan.Frames;
        Require(f.Length is > 0 and <= 8192 && f.Select(x => x.Key).Distinct(StringComparer.Ordinal).Count() == f.Length &&
            f.All(x => x.Length is > 0 and <= 262144 && x.Offset >= 0) &&
            f.Sum(x => (long)x.Length) <= 32L * MiB &&
            plan.RawPhysicalBytes == f.Sum(x => (long)x.Length) + 168 + 68L * f.Length, "Plan geometry.");
        return plan;
    }

    internal static async Task<int> PrepareAsync(string suiteName, string planPath, string sourcePath, string output)
    {
        var suite = Suite(suiteName);
        var plan = Load(planPath);
        var frames = plan.Frames;
        var data = new List<byte[]>(frames.Length);
        using (var source = File.OpenRead(sourcePath))
        {
            Require(source.Length is > 0 and <= 128L * MiB && Sha(source) == plan.SourceSha256, "Source identity.");
            foreach (var f in frames)
            {
                Require(f.Offset <= source.Length - f.Length, "Source extent.");
                source.Position = f.Offset;
                byte[] bytes = new byte[f.Length];
                source.ReadExactly(bytes);
                using var digest = new ChunkDigest(suite);
                digest.Append(bytes);
                Require(Convert.ToHexStringLower(SHA256.HashData(bytes)) == f.Sha256 &&
                    digest.Finish().Value.FixedTimeEquals(Key(suite, f.Key).ChunkId.Value), "Source key.");
                data.Add(bytes);
            }
            Require(Sha(source) == plan.SourceSha256, "Source postflight.");
        }
        Directory.CreateDirectory(output);
        string rawPath = Path.Combine(output, "source.raw");
        string compPath = Path.Combine(output, "C1-source.cslab2");
        using (var stream = new FileStream(rawPath, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None))
        using (var writer = new PrivateRawPackWriter(stream, new RawPackPolicy(32L*MiB,40L*MiB,8192,8192*68), suite))
        {
            for (int i = 0; i < frames.Length; i++)
            {
                var place = await writer.AppendMemoryAsync(data[i], Key(suite, frames[i].Key)).ConfigureAwait(false);
                Require(place is RawPackPlacement.Append or RawPackPlacement.AppendDedicated, "Raw admission.");
            }
            var descriptor = await writer.CompleteAsync().ConfigureAwait(false);
            var verified = await RawPackReader.VerifyAsync(stream, Limits, descriptor).ConfigureAwait(false);
            Require(verified.GetLocations().Select(x => (x.Key.ChunkId.Value.ToHexLower(), x.Length))
                .SequenceEqual(frames.Select(x => (x.Key, (long)x.Length))), "Raw inventory.");
            Require(stream.Length == plan.RawPhysicalBytes, "Raw extent.");
        }
        IndexedLabPackWriter.Write(compPath, suite, 262144, true, data);
        using (var stream = File.OpenRead(compPath))
        using (var reader = new IndexedLabPackReader(stream, suite))
        {
            reader.VerifyAll();
            Require(reader.ChunkCount == frames.Length && reader.GroupCount == frames.Length, "C1 inventory.");
        }
        return 0;
    }

    private static Snapshot Take(Process process)
    {
        process.Refresh();
        return new Snapshot(Stopwatch.GetTimestamp(), process.TotalProcessorTime.Ticks,
            GC.GetTotalAllocatedBytes(precise: true), GC.CollectionCount(0), GC.CollectionCount(1),
            GC.CollectionCount(2), process.WorkingSet64, process.PeakWorkingSet64);
    }

    private static Phase Delta(string name, Snapshot start, Snapshot end)
    {
        var p = new Phase(name, end.Wall - start.Wall, end.Cpu - start.Cpu, end.Alloc - start.Alloc,
            end.Gen0 - start.Gen0, end.Gen1 - start.Gen1, end.Gen2 - start.Gen2,
            start.WorkingSet, end.WorkingSet, end.Peak);
        Require(p.WallTicks >= 0 && p.CpuTicks >= 0 && p.AllocatedBytes >= 0 && p.Gen0 >= 0 &&
            p.Gen1 >= 0 && p.Gen2 >= 0 && p.WorkingSetBefore > 0 && p.WorkingSetAfter > 0 &&
            p.ProcessPeakAfter > 0, "Process counters.");
        return p;
    }

    private static int[] Schedule(int count)
    {
        var order = new int[Requests];
        byte[] seed = new byte[8];
        BinaryPrimitives.WriteInt32LittleEndian(seed, 20261202);
        for (int i = 0; i < order.Length; i++)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed.AsSpan(4), i);
            order[i] = (int)(BinaryPrimitives.ReadUInt32LittleEndian(SHA256.HashData(seed)) % (uint)count);
        }
        return order;
    }

    internal static async Task<int> ReadAsync(string suiteName, string lane, string mode, string representation,
        string planPath, string imagePath, string expectedImageSha, bool reuseSingleChunkBuffers = false, bool profileOperations = false, bool acceleratedCrc = false)
    {
        Require(lane is "C0" or "C1" && mode is "first" or "warmed" &&
            representation is "raw" or "compressed" && (lane != "C0" || representation == "raw"), "Condition.");
        var suite = Suite(suiteName);
        var plan = Load(planPath);
        var frames = plan.Frames;
        var keys = frames.Select(f => Key(suite, f.Key)).ToArray();
        int[] random = Schedule(frames.Length);
        int[] sequential = Enumerable.Range(0, frames.Length).ToArray();
        using var process = Process.GetCurrentProcess();
        var phases = new List<Phase>();
        Require(!profileOperations || reuseSingleChunkBuffers, "Profiling requires B1.");
        Require(!acceleratedCrc || reuseSingleChunkBuffers, "Accelerated CRC requires B1 or matched raw.");
        var profile = profileOperations ? new ReaderOperationProfile() : null;
        var profilePhases = new Dictionary<string, ReaderOperationProfile.Counter[]>();
        long[]? timerPairs = profileOperations ? ReaderOperationProfile.TimerPairs() : null;
        void Finish(string name, Snapshot phaseStart)
        {
            phases.Add(Delta(name, phaseStart, Take(process)));
            if (profile is not null)
                profilePhases.Add(name, profile.Drain());
        }
        Snapshot begin = Take(process);
        Snapshot start = Take(process);
        long profileStart = profile is null ? 0 : Stopwatch.GetTimestamp();
        using var stream = File.OpenRead(imagePath);
        Require(stream.Length is > 0 and <= 40L * MiB && Sha(stream) == expectedImageSha, "Image identity.");
        long physical = stream.Length;
        profile?.Record(ReaderOperationProfile.Stage.ImageSha, profileStart, physical);
        profileStart = profile is null ? 0 : Stopwatch.GetTimestamp();
        var raw = representation == "raw" ? await RawPackReader.VerifyAsync(stream, Limits, acceleratedCrc: acceleratedCrc).ConfigureAwait(false) : null;
        if (raw is not null)
            profile?.Record(ReaderOperationProfile.Stage.RawVerify, profileStart);
        profileStart = profile is null ? 0 : Stopwatch.GetTimestamp();
        using var reader = representation == "compressed" ? new IndexedLabPackReader(stream, suite, reuseSingleChunkBuffers, profile, acceleratedCrc) : null;
        if (reader is not null)
            profile?.Record(ReaderOperationProfile.Stage.CompressedOpen, profileStart);
        reader?.VerifyAll();
        profileStart = profile is null ? 0 : Stopwatch.GetTimestamp();
        if (raw is not null)
        {
            Require(raw.Descriptor.HashSuite == suite && stream.Length == plan.RawPhysicalBytes &&
                raw.GetLocations().Select(x => (x.Key.ChunkId.Value.ToHexLower(), x.Length))
                .SequenceEqual(frames.Select(x => (x.Key, (long)x.Length))), "Raw selected inventory.");
        }
        else
        {
            Require(reader!.ChunkCount == frames.Length && reader.GroupCount == frames.Length &&
                reader.RawBytes == frames.Sum(f => f.Length) && physical < plan.RawPhysicalBytes, "C1 selected inventory.");
        }
        Require(reader is null || (reuseSingleChunkBuffers
            ? reader.PayloadScratchBytes is > 0 and <= 524288
            : reader.PayloadScratchBytes == 0), "Workspace selection.");
        profile?.Record(ReaderOperationProfile.Stage.Inventory, profileStart);
        Finish("qualify_open", start);

        async Task<Reads> ReadSchedule(int[] order, bool cache, bool latency)
        {
            reader?.ClearCache();
            long fetched = 0, materialized = 0, logical = 0;
            long[] times = latency ? new long[order.Length] : [];
            using var restored = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            for (int j = 0; j < order.Length; j++)
            {
                int i = order[j];
                var f = frames[i];
                long t = latency ? Stopwatch.GetTimestamp() : 0;
                byte[] bytes;
                if (raw is not null)
                {
                    bytes = await raw.ReadFrameAsync(stream, keys[i], f.Length).ConfigureAwait(false);
                    fetched += bytes.Length;
                    materialized += bytes.Length;
                }
                else
                {
                    var value = reader!.Read(f.Key, f.Length, cache);
                    bytes = value.Bytes;
                    fetched += value.Fetched;
                    materialized += value.Decoded;
                }
                if (latency) times[j] = Stopwatch.GetTimestamp() - t;
                Require(bytes.Length == f.Length && Convert.ToHexStringLower(SHA256.HashData(bytes)) == f.Sha256,
                    "Independent logical SHA256.");
                restored.AppendData(bytes);
                logical += bytes.Length;
            }
            return new Reads(order.Length, logical, fetched, materialized,
                Convert.ToHexStringLower(restored.GetHashAndReset()), times);
        }

        Reads? warmRandom = null, warmSequential = null;
        if (mode == "warmed")
        {
            start = Take(process);
            warmRandom = await ReadSchedule(random, false, false).ConfigureAwait(false);
            Finish("warm_random", start);
            start = Take(process);
            warmSequential = await ReadSchedule(sequential, true, false).ConfigureAwait(false);
            Finish("warm_sequential", start);
        }
        start = Take(process);
        var randomReads = await ReadSchedule(random, false, true).ConfigureAwait(false);
        Finish("random_cache_disabled", start);
        start = Take(process);
        var sequentialReads = await ReadSchedule(sequential, true, false).ConfigureAwait(false);
        Finish("sequential_one_group_cache", start);
        Phase envelope = Delta("measured_envelope", begin, Take(process));
        Require(Sha(stream) == expectedImageSha, "Image postflight.");
        var result = new
        {
            phase = "A2_1A_REAL_READ_PILOT_ONLY", suite = suiteName, lane, mode, representation,
            pid = Environment.ProcessId, runtime = System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription,
            stopwatch_frequency = Stopwatch.Frequency, stopwatch_high_resolution = Stopwatch.IsHighResolution,
            image_sha256 = expectedImageSha, physical_bytes = physical, random_order = random,
            phases, envelope, random = randomReads, sequential = sequentialReads,
            warm_random = warmRandom, warm_sequential = warmSequential
        };
        if (reuseSingleChunkBuffers)
        {
            var report = JsonSerializer.SerializeToNode(result)!.AsObject();
            report["reuse_requested"] = true;
            report["payload_scratch_bytes"] = reader?.PayloadScratchBytes ?? 0;
            if (acceleratedCrc)
                report["crc_backend"] = RawPackCrc32C.AcceleratedBackend;
            if (profile is not null)
            {
                report["profile_phases"] = JsonSerializer.SerializeToNode(profilePhases);
                report["timer_pair_ticks"] = JsonSerializer.SerializeToNode(timerPairs);
            }
            Console.WriteLine(report.ToJsonString());
        }
        else
            Console.WriteLine(JsonSerializer.Serialize(result));
        return 0;
    }
}
