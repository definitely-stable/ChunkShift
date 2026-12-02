using System.Buffers.Binary;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

// Calibration of measurement boundaries, not a production benchmark.
// Fresh process per sample; no OS cache eviction or durability claim.
internal static class CompressionA2Calibration
{
    private const int ChunkBytes = 65536;
    private const int ChunkCount = 64;
    private const int Requests = 256;
    private static readonly RawPackReadLimits Limits = new(40L * 1048576, 8192, 8192 * 68, 262144);
    private sealed record Snapshot(long Wall, long Cpu, long Alloc, int Gen0, int Gen1, int Gen2, long WorkingSet, long Peak);
    private sealed record Phase(string Name, long WallTicks, long CpuTicks, long AllocatedBytes,
        int Gen0, int Gen1, int Gen2, long WorkingSetBefore, long WorkingSetAfter, long ProcessPeakAfter);
    private sealed record Reads(int Count, long LogicalBytes, long FetchedBytes, long MaterializedRawBytes,
        string OutputSha256, long[] LatencyTicks);

    private static void Require(bool ok, string why)
    {
        if (!ok) throw new InvalidDataException(why);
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
        Require(p.WallTicks >= 0 && p.CpuTicks >= 0 && p.AllocatedBytes >= 0 &&
            p.Gen0 >= 0 && p.Gen1 >= 0 && p.Gen2 >= 0 && p.WorkingSetBefore > 0 &&
            p.WorkingSetAfter > 0 && p.ProcessPeakAfter > 0, "Invalid process counters.");
        return p;
    }

    private static byte[][] Fixture(string kind)
    {
        Require(kind is "mixed" or "incompressible", "Fixture.");
        var chunks = new byte[ChunkCount][];
        byte[] seed = new byte[8];
        for (int i = 0; i < chunks.Length; i++)
        {
            byte[] data = new byte[ChunkBytes];
            if (kind == "mixed" && i < ChunkCount / 2)
                Array.Fill(data, (byte)(i + 1));
            else
            {
                BinaryPrimitives.WriteInt32LittleEndian(seed, i);
                for (int at = 0; at < data.Length; at += 32)
                {
                    BinaryPrimitives.WriteInt32LittleEndian(seed.AsSpan(4), at / 32);
                    SHA256.HashData(seed).CopyTo(data, at);
                }
            }
            chunks[i] = data;
        }
        return chunks;
    }

    private static int[] Schedule()
    {
        int[] order = new int[Requests];
        byte[] seed = new byte[8];
        BinaryPrimitives.WriteInt32LittleEndian(seed, 20261202);
        for (int i = 0; i < order.Length; i++)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed.AsSpan(4), i);
            order[i] = SHA256.HashData(seed)[0] % ChunkCount;
        }
        return order;
    }

    private static string Sha(string path)
    {
        using var s = File.OpenRead(path);
        return Convert.ToHexStringLower(SHA256.HashData(s));
    }

    internal static async Task<int> RunAsync(string kind, string suiteName, string lane, string output)
    {
        Require(suiteName is "sha256" or "blake3" && lane is "C0" or "C1" or "C2" or "C3", "Lane/suite.");
        HashSuiteId suite = suiteName == "sha256" ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1;
        int bound = lane == "C3" ? 1048576 : 262144;
        byte[][] chunks = Fixture(kind);
        var keys = new ChunkObjectKey[ChunkCount];
        var textKeys = new string[ChunkCount];
        using var fixtureHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        for (int i = 0; i < ChunkCount; i++)
        {
            using var d = new ChunkDigest(suite);
            d.Append(chunks[i]);
            keys[i] = new ChunkObjectKey(suite, d.Finish());
            textKeys[i] = keys[i].ChunkId.Value.ToHexLower();
            fixtureHash.AppendData(chunks[i]);
        }
        Require(textKeys.Distinct(StringComparer.Ordinal).Count() == ChunkCount, "Unique fixture.");
        string fixtureSha = Convert.ToHexStringLower(fixtureHash.GetHashAndReset());
        int[] random = Schedule();
        int[] sequential = Enumerable.Range(0, ChunkCount).ToArray();
        Directory.CreateDirectory(output);
        string rawPath = Path.Combine(output, "raw.pack");
        string compPath = Path.Combine(output, "candidate.cslab2");
        using var process = Process.GetCurrentProcess();
        // Empty paired snapshots quantify instrumentation resolution/overhead.
        var overhead = new List<Phase>();
        for (int i = 0; i < 16; i++)
            overhead.Add(Delta("empty", Take(process), Take(process)));

        var phases = new List<Phase>();
        Snapshot begin = Take(process);
        Snapshot start = Take(process);
        RawPackDescriptor descriptor;
        using (var stream = new FileStream(rawPath, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None))
        using (var writer = new PrivateRawPackWriter(stream,
            new RawPackPolicy(32L * 1048576, 40L * 1048576, 8192, 8192 * 68), suite))
        {
            for (int i = 0; i < ChunkCount; i++)
                Require(await writer.AppendMemoryAsync(chunks[i], keys[i]).ConfigureAwait(false) == RawPackPlacement.Append,
                    "Raw append.");
            descriptor = await writer.CompleteAsync().ConfigureAwait(false);
        }
        phases.Add(Delta("raw_build", start, Take(process)));
        long rawBytes = new FileInfo(rawPath).Length;
        Require(rawBytes == ChunkCount * (long)ChunkBytes + 168 + 68L * ChunkCount, "Raw extent.");
        start = Take(process);
        using var rawStream = File.OpenRead(rawPath);
        var raw = await RawPackReader.VerifyAsync(rawStream, Limits, descriptor).ConfigureAwait(false);
        phases.Add(Delta("raw_verify", start, Take(process)));
        long candidateBytes = 0;
        if (lane != "C0")
        {
            start = Take(process);
            IndexedLabPackWriter.Write(compPath, suite, bound, lane == "C1", chunks);
            phases.Add(Delta("candidate_build", start, Take(process)));
            candidateBytes = new FileInfo(compPath).Length;
        }
        bool chosenCompressed = candidateBytes > 0 && candidateBytes < rawBytes;
        start = Take(process);
        using var compStream = lane == "C0" ? null : File.OpenRead(compPath);
        using var reader = compStream is null ? null : new IndexedLabPackReader(compStream, suite);
        if (reader is not null)
        {
            reader.VerifyAll();
            Require(reader.ChunkCount == ChunkCount && reader.RawBytes == ChunkCount * ChunkBytes, "Candidate extent.");
            phases.Add(Delta("candidate_verify", start, Take(process)));
        }

        async Task<Reads> ReadSchedule(int[] order, bool cache, bool latency)
        {
            reader?.ClearCache();
            long fetched = 0, materialized = 0, logical = 0;
            long[] times = latency ? new long[order.Length] : [];
            using var restored = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            for (int j = 0; j < order.Length; j++)
            {
                int i = order[j];
                long t = latency ? Stopwatch.GetTimestamp() : 0;
                byte[] bytes;
                if (chosenCompressed)
                {
                    var value = reader!.Read(textKeys[i], ChunkBytes, cache);
                    bytes = value.Bytes;
                    fetched += value.Fetched;
                    materialized += value.Decoded;
                }
                else
                {
                    bytes = await raw.ReadFrameAsync(rawStream, keys[i], ChunkBytes).ConfigureAwait(false);
                    fetched += bytes.Length;
                    materialized += bytes.Length;
                }
                if (latency) times[j] = Stopwatch.GetTimestamp() - t;
                Require(bytes.AsSpan().SequenceEqual(chunks[i]), "Read bytes.");
                restored.AppendData(bytes);
                logical += bytes.Length;
            }
            return new Reads(order.Length, logical, fetched, materialized,
                Convert.ToHexStringLower(restored.GetHashAndReset()), times);
        }

        start = Take(process);
        Reads randomReads = await ReadSchedule(random, false, true).ConfigureAwait(false);
        phases.Add(Delta("random_cache_disabled", start, Take(process)));
        start = Take(process);
        Reads sequentialReads = await ReadSchedule(sequential, true, false).ConfigureAwait(false);
        phases.Add(Delta("sequential_one_group_cache", start, Take(process)));
        Phase envelope = Delta("measured_envelope", begin, Take(process));
        Require(sequentialReads.OutputSha256 == fixtureSha, "Sequential restore.");
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            phase = "A2_0_METROLOGY_ONLY", kind, suite = suiteName, lane,
            pid = Environment.ProcessId, runtime = System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription,
            stopwatch_frequency = Stopwatch.Frequency, stopwatch_high_resolution = Stopwatch.IsHighResolution,
            fixture_sha256 = fixtureSha, keys = textKeys, random_order = random,
            raw_bytes = rawBytes, raw_sha256 = Sha(rawPath),
            candidate_bytes = candidateBytes, candidate_sha256 = lane == "C0" ? null : Sha(compPath),
            chosen = chosenCompressed ? "compressed" : "raw", chosen_bytes = chosenCompressed ? candidateBytes : rawBytes,
            phases, envelope, overhead, random = randomReads, sequential = sequentialReads
        }));
        return 0;
    }
}
