using System.Diagnostics;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

// Closed set of deterministic, private lab fixtures. No directory discovery.
internal sealed record V1Scale(int Packs, int Locations, HashSuiteId Suite, bool Copies = false)
{
    internal static V1Scale Profile(string name) => name switch
    {
        "copy-mixed" => new(1, 1, HashSuiteIds.Sha256V1, true),
        "copy-blake" => new(1, 1, HashSuiteIds.Blake3256V1, true),
        "single" => new(1, 65_536, HashSuiteIds.Sha256V1),
        "middle" => new(64, 65_536, HashSuiteIds.Sha256V1),
        "many" => new(1024, 65_536, HashSuiteIds.Sha256V1),
        "mixed" => new(128, 64_000, HashSuiteIds.Sha256V1, true),
        "blake" => new(16, 4_000, HashSuiteIds.Blake3256V1, true),
        "ceiling" => new(1024, 1_000_000, HashSuiteIds.Sha256V1),
        "series" => new(2200, 2_200_000, HashSuiteIds.Sha256V1),
        "layout64" => new(64, 131_072, HashSuiteIds.Sha256V1),
        "layout128" => new(128, 131_072, HashSuiteIds.Sha256V1),
        "layout256" => new(256, 131_072, HashSuiteIds.Sha256V1),
        "layout512" => new(512, 131_072, HashSuiteIds.Sha256V1),
        "layout1024" => new(1024, 131_072, HashSuiteIds.Sha256V1),
        _ => throw new ArgumentException("Unknown scale profile.", nameof(name))
    };

    internal string[] Paths(string directory) =>
        Enumerable.Range(0, Packs).Select(i => Path.Combine(directory, $"{i}.pack")).ToArray();

    internal static PackId Id(string name, int number) =>
        new(Hash256.FromBytes(SHA256.HashData(Encoding.UTF8.GetBytes($"scale-v1/{name}/{number}"))));

    internal static async Task<object> RunAsync(string operation, string name, string directory)
    {
        var spec = Profile(name);
        string[] paths = spec.Paths(directory);
        if (operation == "prepare")
        {
            Directory.CreateDirectory(directory);
            await spec.PrepareAsync(name, paths);
            return new { spec.Packs, spec.Locations };
        }

        new Random(144).Shuffle(paths);
        if (operation == "limits")
        {
            if (name != "many") throw new ArgumentException("Use many for the two aggregate guards.");
            await CheckLimitAsync([.. paths, paths[0]], new());
            await CheckLimitAsync(paths, new() { MaxLocations = spec.Locations - 1 });
            return new { rejected = 2 };
        }
        if (operation != "measure") throw new ArgumentException("Unknown scale operation.", nameof(operation));

        var limits = new PackLimits();
        var budget = new PackSetLimits();
        var before = Memory();
        long allocated = GC.GetTotalAllocatedBytes(precise: true);
        long cpu = Environment.CpuUsage.TotalTime.Ticks;
        long start = Stopwatch.GetTimestamp();
        var result = await PackRebuilder.RebuildAsync(paths, limits, budget);
        var elapsed = Stopwatch.GetElapsedTime(start);
        cpu = Environment.CpuUsage.TotalTime.Ticks - cpu;
        allocated = GC.GetTotalAllocatedBytes(precise: true) - allocated;
        var after = Memory();

        // Digest construction and output are deliberately outside the measured interval.
        if (result.Packs.Count != spec.Packs || result.Locations.Count != spec.Locations ||
            result.IndexBytes != 60L * spec.Locations)
            throw new InvalidDataException("Rebuild totals disagree.");
        return new
        {
            runtime = Environment.Version.ToString(), before, after,
            elapsedMs = elapsed.TotalMilliseconds, cpuMs = cpu / 10000d, allocated,
            frameStride = Unsafe.SizeOf<PackLocation>(), locationStride = Unsafe.SizeOf<RebuiltLocation>(),
            result.IndexBytes, observed = Projection(result)
        };
    }

    private static async Task CheckLimitAsync(string[] paths, PackSetLimits budget)
    {
        try
        {
            _ = await PackRebuilder.RebuildAsync(paths, new(), budget);
        }
        catch (PackLimitException)
        {
            return;
        }
        throw new InvalidDataException("Aggregate rebuild limit was ignored.");
    }

    private static object Memory()
    {
        using var process = Process.GetCurrentProcess();
        return new { rss = process.WorkingSet64, peak = process.PeakWorkingSet64 };
    }

    private async Task PrepareAsync(string name, string[] paths)
    {
        var limits = new PackLimits();
        using var encoder = new PackEncoder(limits, 3);
        byte[] small = new byte[8], large = new byte[1024];
        int start = 0;
        for (int p = 0; p < paths.Length; ++p)
        {
            int count = Locations / Packs + (p < Locations % Packs ? 1 : 0);
            var id = Id(name, p);
            using var file = new FileStream(paths[p], FileMode.CreateNew, FileAccess.Write, FileShare.None,
                64 * 1024, FileOptions.Asynchronous | FileOptions.SequentialScan);
            using var writer = PackWriter.ForFixture(file, Suite, limits, 32L << 20, id);
            for (int i = 0; i < count; ++i)
            {
                // In the two mixed profiles, paired packs have equal counts.
                // Every fifth object has a Raw and a zstd location with the same key.
                bool shared = Copies && i % 5 == 0;
                bool alternate = shared && (p & 1) != 0;
                byte[] raw = shared ? large : small;
                WriteInt64LittleEndian(raw, start + i - (alternate ? count : 0));
                using var hash = new ChunkDigest(Suite);
                hash.Append(raw);
                var key = new ChunkObjectKey(Suite, hash.Finish());
                await writer.AppendAsync(alternate ? encoder.Prepare(raw, key) : PackInput.Raw(raw, key, limits));
            }
            await writer.CompleteAsync();
            start += count;
        }
    }

    // One descriptor and all its frames at a time, in canonical rebuild order.
    internal static object Projection(PackRebuild result)
    {
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> row = stackalloc byte[78];
        int next = 0, zstdFrames = 0;
        foreach (var pack in result.Packs)
        {
            pack.PackId.Value.CopyTo(row);
            pack.PackDigest.Value.CopyTo(row[32..]);
            WriteUInt16LittleEndian(row[64..], PackLayout.SuiteCode(pack.HashSuite));
            WriteInt64LittleEndian(row[66..], pack.PhysicalBytes);
            WriteInt32LittleEndian(row[74..], pack.FrameCount);
            digest.AppendData(row);
            for (int i = 0; i < pack.FrameCount; ++i)
            {
                var (id, frame) = result.Locations[next++];
                if (id != pack.PackId || frame.Ordinal != i || frame.Key.HashSuite != pack.HashSuite)
                    throw new InvalidDataException("Unexpected order or suite.");
                if (frame.Encoding == PackEncoding.ZstdSingleChunk) ++zstdFrames;
                frame.Key.ChunkId.Value.CopyTo(row);
                WriteInt32LittleEndian(row[32..], i);
                WriteInt64LittleEndian(row[36..], frame.Offset);
                WriteInt32LittleEndian(row[44..], frame.RawLength);
                WriteInt32LittleEndian(row[48..], frame.StoredLength);
                WriteUInt32LittleEndian(row[52..], frame.Crc32C);
                WriteUInt16LittleEndian(row[56..], (ushort)frame.Encoding);
                digest.AppendData(row[..58]);
            }
        }
        if (next != result.Locations.Count) throw new InvalidDataException("Unaccounted frame.");
        return new
        {
            mapSha256 = Convert.ToHexStringLower(digest.GetHashAndReset()), packs = result.Packs.Count,
            locations = next, result.PhysicalBytes, result.DecodedBytes, zstdFrames
        };
    }
}
