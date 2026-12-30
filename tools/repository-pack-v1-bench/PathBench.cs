using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.PackV1Bench.Program;
using static ChunkShift.Repository.PackV1Bench.Workloads;

namespace ChunkShift.Repository.PackV1Bench;

internal sealed partial class PathBench
{
    private sealed record FileEntry(string Path, int Start, int Count, long Stored,
        RawPackDescriptor? P0, PackDescriptor? V1)
    {
        internal Hash256 Id => P0?.PackId.Value ?? V1!.Value.PackId.Value;
        internal Hash256 Digest => P0?.PackDigest.Value ?? V1!.Value.PackDigest.Value;
        internal long Physical => P0?.PhysicalBytes ?? V1!.Value.PhysicalBytes;
    }

    internal sealed record WriteResult(Measurement Total, long[] FinalizeTicks, long FinalizeAllocated,
        long? WriterMetadataPeak, int ScratchBytes, int ScratchPeak, int EncodeAttempts, long PeakWorkingSet, int[] Counts,
        long StoredBytes, long PhysicalBytes, int ZstdFrames, string DescriptorSha256);

    internal sealed record Result(WriteResult Write, Measurement Verify, Measurement Rebuild, Access[] Reads,
        Repack[] Transfers, Measurement? Ingest, long BeforeRebuildPeak, long RebuildPeak,
        long ProcessPeak, string SourceSha256);

    private readonly string _prefix;
    private readonly HashSuiteId _suite;
    private readonly Chunk[] _chunks;
    private readonly long _target;
    private readonly bool _legacy;
    private readonly int _level;
    private readonly int _savings;
    private readonly PackLimits _limits;
    private readonly RawPackReadLimits _oldLimits = new(256L << 20, 65536, 8 << 20, 16 << 20);
    private readonly List<FileEntry> _packs = [];
    private readonly string _work;
    private readonly bool _scan;
    private readonly bool _reverse;
    private readonly bool _repack;
    private readonly bool _ingest;
    private readonly bool _historicalProbes;
    private readonly PackCodecActivity _activity = new();
    private readonly PackLocation[] _journal;

    private PathBench(string root, string name, string suite, int target, string lane, string work,
        bool reverse, bool warm)
    {
        Require(target is 16 or 32 or 64 or 128, "Unregistered target");
        Require(lane is "p0" or "raw" or "rawh" or "z1h" or "z3h" or "z3" or
            "rawsize" or "p0size" or "z1size" or "z3size", "Unregistered lane");
        _prefix = Prefix(root, name, suite);
        _suite = CompressionLab.A24dCorpusGenerator.ParseSuite(suite);
        _target = (long)target << 20;
        _legacy = lane is "p0" or "p0size";
        _level = lane switch { "z3" or "z3h" or "z3size" => 3, "z1h" or "z1size" => 1, _ => 0 };
        _savings = lane.EndsWith("size", StringComparison.Ordinal) ? 0 : 500;
        _limits = new PackLimits { AcceleratedCrc = lane.EndsWith('h'), Activity = _activity };
        _scan = name is "mixed" or "low-entropy" or "incompressible" or "tiny-final";
        _historicalProbes = !_scan && name != "dense";
        _repack = !_legacy && target == 32 && name is ("mixed" or "managed-binary-holdout" or "real-dotnet-bins");
        _ingest = name == "mixed" && target == 32;
        _reverse = reverse;
        _work = work;
        _chunks = LoadMap(_prefix, _suite);
        if (warm) _chunks = _chunks[..Math.Min(16, _chunks.Length)];
        _journal = _legacy ? [] : new PackLocation[_chunks.Length];
    }

    internal static async Task<Result> RunAsync(string root, string name, string suite, int target, string lane,
        bool reverse, bool smoke, string directory)
    {
        var warm = new PathBench(root, name, suite, target, lane, directory, reverse, warm: true);
        _ = await warm.RunSampleAsync(16, warmup: true);
        foreach (var pack in warm._packs) File.Delete(pack.Path);
        GC.Collect();
        GC.WaitForPendingFinalizers();
        GC.Collect();
        var run = new PathBench(root, name, suite, target, lane, directory, reverse, warm: false);
        return await run.RunSampleAsync(smoke ? 64 : 1024, warmup: false);
    }

    private async Task<Result> RunSampleAsync(int probes, bool warmup)
    {
        var write = await BuildAsync(warmup);
        string source = warmup ? string.Empty : Sha(_prefix + ".bin");
        var access = new List<Access>();
        foreach (bool map in _repack ? new[] { _reverse, !_reverse } : [false])
            access.Add(await ReadAsync(probes, map, source));
        var verify = await VerifyAsync();
        var beforeRebuild = Peak();
        var (rebuild, rebuildPeak) = await RebuildAsync();
        var transfers = new List<Repack>();
        if (_repack)
            foreach (bool copy in new[] { !_reverse, _reverse })
                transfers.Add(await RepackAsync(copy));
        var ingest = _ingest ? await IngestAsync(write, warmup) : null;
        return new Result(write, verify, rebuild, access.ToArray(), transfers.ToArray(), ingest,
            beforeRebuild, rebuildPeak, Peak(), source);
    }

    private async Task<Measurement> IngestAsync(WriteResult write, bool warmup)
    {
        string directory = Path.Combine(_work, warmup ? "warm" : "ingest");
        long logical = _chunks.Sum(c => (long)c.Length);
        using var input = Source(warmup);
        var clock = new Clock();
        Measurement timing;
        LogicalOccurrence[] occurrences;
        if (_legacy)
        {
            using var coordinator = new PrivatePackCoordinator(directory, _target, _oldLimits, 16L << 30, 1024);
            await coordinator.BuildDeduplicatedAsync(input, _suite, logical, _chunks.Length, _chunks.Length);
            timing = clock.End();
            Require(coordinator.GetBudget().ReservedBytes == write.PhysicalBytes, "P0 ingest bytes");
            occurrences = coordinator.GetDirectSequence().GetOccurrences();
        }
        else
        {
            using var ingest = new PackIngest(directory, new PackIngestOptions
            {
                Pack = _limits, TargetBytes = _target, CompressionLevel = _level, MinimumSavingsBps = _savings
            });
            await ingest.ScanAsync(input, _suite);
            var result = await ingest.CompleteAsync();
            timing = clock.End();
            Require(result.UniqueRawBytes == logical && result.StoredBytes == write.StoredBytes &&
                result.PhysicalBytes == write.PhysicalBytes && result.Paths.Count == write.Counts.Length,
                "v1 ingest bytes");
            occurrences = result.Sequence.GetOccurrences();
        }
        Require(occurrences.Length == _chunks.Length, "Ingest occurrence count");
        for (int i = 0; i < _chunks.Length; ++i)
            Require(occurrences[i].Key == _chunks[i].Key && occurrences[i].Length == _chunks[i].Length,
                "Ingest occurrence");
        return timing;
    }

    private static long Peak()
    {
        using var process = Process.GetCurrentProcess();
        return process.PeakWorkingSet64;
    }

    private static FileStream Output(string path) => new(path, FileMode.CreateNew, FileAccess.Write, FileShare.None,
        64 << 10, FileOptions.Asynchronous | FileOptions.SequentialScan);

    private static FileStream InputFile(string path) => new(path, FileMode.Open, FileAccess.Read, FileShare.Read,
        1, FileOptions.Asynchronous | FileOptions.RandomAccess);

    private Stream Source(bool warmup)
    {
        if (!warmup)
            return new FileStream(_prefix + ".bin", FileMode.Open, FileAccess.Read, FileShare.Read,
                256 << 10, FileOptions.Asynchronous | FileOptions.SequentialScan);
        using var file = File.OpenRead(_prefix + ".bin");
        byte[] warm = new byte[_chunks.Sum(c => c.Length)];
        file.ReadExactly(warm);
        return new MemoryStream(warm);
    }

    private async Task<WriteResult> BuildAsync(bool warmup)
    {
        var finalizations = new List<long>();
        long finalizedAlloc = 0, metadata = 0, payload = 0;
        int encoded = 0, count = 0, start = 0, scratchPeak = 0;
        var clock = new Clock();
        using var encoder = _legacy ? null : new PackEncoder(_limits, _level, _savings);
        var policy = new RawPackPolicy(_target, _limits.MaxPhysicalBytes, _limits.MaxFrames, _limits.MaxIndexBytes);
        PrivateRawPackWriter? old = null;
        PackWriter? writer = null;
        FileStream? output = null;
        try
        {
            await using var source = Source(warmup);
            if (_scan)
                await ChunkScanner.ScanAsync(source, (info, raw, _) =>
                    AppendAsync(new ChunkObjectKey(_suite, info.Id), raw), new ChunkScanOptions { HashSuite = _suite });
            else
            {
                byte[] buffer = new byte[262144];
                foreach (var chunk in _chunks)
                {
                    var bytes = buffer.AsMemory(0, chunk.Length);
                    await source.ReadExactlyAsync(bytes);
                    await AppendAsync(chunk.Key, bytes);
                }
            }
            await CloseAsync();
        }
        finally
        {
            old?.Dispose();
            writer?.Dispose();
            if (output != null) await output.DisposeAsync();
        }
        var total = clock.End();
        long peak = Peak();
        using var descriptors = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> digest = stackalloc byte[32];
        foreach (var pack in _packs)
        {
            pack.Digest.CopyTo(digest);
            descriptors.AppendData(digest);
            Require(pack.Physical == new FileInfo(pack.Path).Length &&
                pack.Physical == 168 + pack.Stored + (_legacy ? 68L : 60L) * pack.Count &&
                pack.Physical <= _target && pack.Count is > 0 and <= 65536, "Admission or byte accounting");
        }
        Require(start == _chunks.Length, "Workload count");
        Require(_activity.EncoderCalls == (encoder?.Attempts ?? 0), "Encoder activity");
        return new(total, finalizations.ToArray(), finalizedAlloc, _legacy ? null : metadata,
            encoder?.ScratchBytes ?? 0, scratchPeak, encoder?.Attempts ?? 0, peak,
            _packs.Select(p => p.Count).ToArray(), _packs.Sum(p => p.Stored), _packs.Sum(p => p.Physical),
            encoded, Convert.ToHexStringLower(descriptors.GetHashAndReset()));

        async ValueTask AppendAsync(ChunkObjectKey key, ReadOnlyMemory<byte> bytes)
        {
            if (_legacy)
            {
                if (old != null && policy.Evaluate(_suite, payload, count, _suite, bytes.Length) != RawPackPlacement.Append)
                    await CloseAsync();
                old ??= new PrivateRawPackWriter(output = Output(Next()), policy, _suite);
                var placement = await old.AppendMemoryAsync(bytes, key);
                Require(placement == RawPackPlacement.Append, "P0 append");
                payload += bytes.Length;
            }
            else
            {
                int previous = encoder!.ScratchBytes;
                var input = encoder.Prepare(bytes, key);
                if (previous != encoder.ScratchBytes)
                    scratchPeak = Math.Max(scratchPeak, previous + encoder.ScratchBytes);
                if (writer != null && !writer.CanAppend(input)) await CloseAsync();
                writer ??= new PackWriter(output = Output(Next()), _suite, _limits, _target);
                // Record the writer's return value once, independently of reader and rebuild.
                _journal[start + count] = await writer.AppendAsync(input);
                payload += input.StoredLength;
                if (input.Encoding == PackEncoding.ZstdSingleChunk) encoded++;
            }
            count++;
        }

        string Next() => Path.Combine(_work, $"{_packs.Count}.pack");

        async ValueTask CloseAsync()
        {
            long before = GC.GetTotalAllocatedBytes(precise: true);
            long startTime = Stopwatch.GetTimestamp();
            PackDescriptor? desc = writer == null ? null : await writer.CompleteAsync();
            RawPackDescriptor? p0 = old == null ? null : await old.CompleteAsync();
            long elapsed = Stopwatch.GetTimestamp() - startTime;
            finalizedAlloc += GC.GetTotalAllocatedBytes(precise: true) - before;
            metadata = Math.Max(metadata, writer?.PeakMetadataBytes ?? 0);
            finalizations.Add(elapsed);
            old?.Dispose();
            writer?.Dispose();
            await output!.DisposeAsync();
            _packs.Add(new(Next(), start, count, payload, p0, desc));
            start += count;
            count = 0;
            payload = 0;
            old = null;
            writer = null;
            output = null;
        }
    }
}
