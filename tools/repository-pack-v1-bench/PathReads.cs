using System.Buffers.Binary;
using System.Diagnostics;
using System.IO.MemoryMappedFiles;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.PackV1Bench.Program;

namespace ChunkShift.Repository.PackV1Bench;

internal sealed partial class PathBench
{
    internal sealed record ReadMemory(long OpenPeak, long RestorePeak, long? IndexTotal,
        int? LargestFrameBuffers, int? LargestVerificationScratch);

    internal sealed record OpenBatch(Measurement Total, long Overhead, int Opens, bool Capped);

    internal sealed record Access(string Method, FileCache.Status Cache, FileCache.Status WarmCache,
        ReadMemory Memory, Measurement FirstOpen, Measurement FirstFramePerPack,
        OpenBatch? Tail, OpenBatch? Parse,
        DirectoryControls.Observation Ordinal, DirectoryControls.Observation Lookup,
        long IndexHighWater, long[] RandomTicks, long Requested, long Fetched, long Decoded,
        long ZstdOutput, int Decodes, long RestoreDecoded, long RestoreDecodes, int PacksTouched,
        long OpenRangeBytes, string ProbeSha256, Measurement RandomTotal, Measurement Restore, string RestoreSha256,
        int? TailReadCalls, long? TailReadBytes, int? OpenReadCalls, long? OpenReadBytes,
        int? FrameReadCalls, long? FrameReadBytes, BinaryProfile? Profile);

    private PackLocation[][] _locations = [];

    private async Task<Access> ReadAsync(int probes, bool mapped, string expected)
    {
        int count = _packs.Count;
        var streams = new Stream[count];
        var views = new MemoryMappedFile?[count];
        var indexes = new PackIndex[count];
        var old = new VerifiedRawPack[count];
        var cache = FileCache.Inspect(_packs.Select(p => p.Path), evict: true);
        try
        {
            var clock = new Clock();
            for (int i = 0; i < count; ++i)
            {
                var pack = _packs[i];
                if (mapped)
                {
                    var view = MemoryMappedFile.CreateFromFile(pack.Path, FileMode.Open, null, 0,
                        MemoryMappedFileAccess.Read);
                    views[i] = view;
                    // A zero view size can expose page-rounded capacity on Windows.
                    streams[i] = view.CreateViewStream(0, pack.Physical, MemoryMappedFileAccess.Read);
                }
                else streams[i] = InputFile(pack.Path);
                Require(streams[i].Length == pack.Physical, "Unexpected file or mapped view length");
                if (_legacy)
                    old[i] = await RawPackReader.VerifyAsync(streams[i], _oldLimits, pack.P0);
                else
                    indexes[i] = await PackReader.OpenIndexAsync(streams[i], _limits);
            }
            var firstOpen = clock.End();
            long openPeak = Peak();
            clock = new Clock();
            for (int i = 0; i < count; i++) _ = await ReadOneAsync(i, _packs[i].Start);
            var firstRead = clock.End();

            // Warm storage pages even when the file is larger than the random schedule touches.
            foreach (var pack in _packs)
                Require(Workloads.Sha(pack.Path) == pack.Digest.ToHexLower(), "Physical digest");

            // Positive control for the residency probe and evidence for the warm pass.
            var warm = FileCache.Inspect(_packs.Select(p => p.Path), evict: false);
            OpenBatch? tail = null, parse = null;
            if (!_legacy)
            {
                tail = await OpenBatchAsync(async i =>
                    (await PackReader.DiscoverTailAsync(streams[i], _limits)).FrameCount,
                    104L * count, probes < 1024);
                parse = await OpenBatchAsync(async i =>
                {
                    indexes[i] = await PackReader.OpenIndexAsync(streams[i], _limits);
                    return indexes[i].FrameCount;
                }, 168L * count + 64L * _chunks.Length, probes < 1024);
            }

            var owners = new int[_chunks.Length];
            _locations = new PackLocation[count][];
            for (int i = 0; i < count; ++i)
            {
                var pack = _packs[i];
                var previous = _legacy ? old[i].GetLocations() : null;
                long end = 64;
                _locations[i] = new PackLocation[pack.Count];
                for (int ordinal = 0; ordinal < pack.Count; ordinal++)
                {
                    int global = pack.Start + ordinal;
                    var loc = previous != null ? FromRaw(previous[ordinal]) : indexes[i].At(ordinal);
                    Require(loc.Ordinal == ordinal && loc.Key == _chunks[global].Key &&
                        loc.RawLength == _chunks[global].Length && loc.Offset == end, "Physical map");
                    Require(_legacy || _journal[global] == loc, "Writer/reader disagreement");
                    end += loc.StoredLength;
                    _locations[i][ordinal] = loc;
                    owners[global] = i;
                }
                Require(end == 64 + pack.Stored, "Payload coverage");
            }

            int[] requests = Schedule(probes);
            var at = DirectoryControls.Batch("ordinal", "production", _chunks.Length, 0,
                probes, () => Locate(false), probes < 1024);
            var lookup = DirectoryControls.Batch("lookup", "production", _chunks.Length, 0,
                probes, () => Locate(true), probes < 1024);
            Require(at.Result / (ulong)at.Repeats == lookup.Result / (ulong)lookup.Repeats, "Lookup parity");

            ulong Locate(bool search)
            {
                ulong checksum = 0;
                foreach (int i in requests)
                {
                    int p = owners[i];
                    PackLocation loc;
                    if (!search)
                    {
                        int ordinal = i - _packs[p].Start;
                        loc = _legacy ? _locations[p][ordinal] : indexes[p].At(ordinal);
                    }
                    else if (_legacy)
                    {
                        if (!old[p].TryLocate(_chunks[i].Key, out var raw)) throw new InvalidDataException();
                        loc = FromRaw(raw);
                    }
                    else if (!indexes[p].TryLocate(_chunks[i].Key, out loc)) throw new InvalidDataException();
                    checksum += (ulong)(loc.Offset ^ loc.StoredLength ^ loc.RawLength ^ loc.Crc32C ^ loc.Ordinal);
                }
                return checksum;
            }

            long logical = 0, fetched = 0, decoded = 0, zstdOutput = 0;
            long previousCalls = _activity.DecoderCalls;
            int decodes = 0;
            var touched = new HashSet<int>();
            var randomTicks = new long[probes];
            using var sha = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            clock = new Clock();
            for (int i = 0; i < probes; ++i)
            {
                int idx = requests[i], p = owners[idx];
                long start = Stopwatch.GetTimestamp();
                byte[] bytes = await ReadOneAsync(p, idx);
                randomTicks[i] = Stopwatch.GetTimestamp() - start;
                sha.AppendData(bytes);
                var loc = _locations[p][idx - _packs[p].Start];
                logical += _chunks[idx].Length;
                fetched += loc.StoredLength;
                decoded += bytes.Length;
                if (loc.Encoding == PackEncoding.ZstdSingleChunk)
                {
                    zstdOutput += bytes.Length;
                    decodes++;
                }
                touched.Add(p);
            }
            var random = clock.End();
            Require(logical == decoded && _activity.DecoderCalls - previousCalls == decodes, "Probe decode");
            string randomSha = Convert.ToHexStringLower(sha.GetHashAndReset());
            previousCalls = _activity.DecoderCalls;
            long total = 0;
            clock = new Clock();
            for (int i = 0; i < _chunks.Length; ++i)
            {
                var bytes = await ReadOneAsync(owners[i], i);
                total += bytes.Length;
                sha.AppendData(bytes);
            }
            var restore = clock.End();
            long restorePeak = Peak();
            long calls = _activity.DecoderCalls - previousCalls;
            Require(total == _chunks.Sum(c => (long)c.Length) &&
                calls == _journal.Count(f => f.Encoding == PackEncoding.ZstdSingleChunk), "Restore decode");
            string digest = Convert.ToHexStringLower(sha.GetHashAndReset());
            Require(expected.Length == 0 || expected == digest, "Restore digest");

            Io? observed = _legacy ? null : await CountReadsAsync(streams);
            var profile = _repack && _historicalProbes && !mapped
                ? await ProfileAsync(indexes, owners, probes < 1024) : null;
            // Exact array extents implied by these frames. Runtime and codec
            // allocations are separate and included in process measurements.
            var memory = new ReadMemory(openPeak, restorePeak, _legacy ? null : indexes.Sum(i => i.MetadataBytes),
                _legacy ? null : _journal.Max(f => f.StoredLength + OutputBytes(f)),
                _legacy ? null : _locations.Max(rows => rows.Max(f => f.StoredLength) + rows.Max(OutputBytes)));
            return new Access(mapped ? "mmap" : "file", cache, warm, memory, firstOpen, firstRead, tail, parse,
                at, lookup, _legacy ? 0 : indexes.Max(idx => idx.MetadataBytes),
                randomTicks, logical, fetched, decoded, zstdOutput, decodes, total, calls, touched.Count,
                touched.Sum(p => 168L + (_legacy ? 68L : 60L) * _packs[p].Count), randomSha, random, restore,
                digest, observed?.TailCalls, observed?.TailBytes, observed?.OpenCalls, observed?.OpenBytes,
                observed?.FrameCalls, observed?.FrameBytes, profile);
        }
        finally
        {
            foreach (var stream in streams)
                if (stream != null) await stream.DisposeAsync();
            foreach (var view in views) view?.Dispose();
        }

        static int OutputBytes(PackLocation loc) => loc.Encoding == PackEncoding.Raw ? 0 : loc.RawLength;

        ValueTask<byte[]> ReadOneAsync(int p, int index)
        {
            var chunk = _chunks[index];
            return _legacy
                ? new ValueTask<byte[]>(old[p].ReadFrameAsync(streams[p], chunk.Key, chunk.Length))
                : indexes[p].ReadVerifiedFrameAsync(chunk.Key, chunk.Length);
        }
    }

    private async Task<OpenBatch> OpenBatchAsync(Func<int, ValueTask<int>> visit, long bytes, bool smoke)
    {
        // Cap the sum of index/tail backing arrays in one batch at 32 MiB,
        // even on fast mappings. Repeated open CPU and allocation deltas
        // include production async overhead. Empty dispatch corrects wall time.
        int max = (int)Math.Clamp((32L << 20) / bytes, 1, 131072);
        long target = Stopwatch.Frequency / (smoke ? 1000 : 50);
        _ = await RunAsync(visit, 2);
        int repeats = 1;
        while (repeats < max && ((await RunAsync(visit, repeats)).Total.Elapsed < target / 2 ||
            (await RunAsync(visit, repeats)).Total.Elapsed < target / 2))
            repeats = Math.Min(2 * repeats, max);
        repeats = Math.Min(2 * repeats, max);

        long[] baseline = new long[5];
        for (int i = 0; i < baseline.Length; ++i)
            baseline[i] = (await RunAsync(static _ => ValueTask.FromResult(1), repeats)).Total.Elapsed;
        Array.Sort(baseline);
        var result = await RunAsync(visit, repeats);
        Require(result.Count == (long)_chunks.Length * repeats && result.Total.Elapsed > baseline[2],
            "Unresolved open batch or wrong frame count");
        return new(result.Total, baseline[2], _packs.Count * repeats, repeats == max);

        async Task<(Measurement Total, long Count)> RunAsync(Func<int, ValueTask<int>> operation, int count)
        {
            long sum = 0;
            var timing = new Clock();
            for (int cycle = 0; cycle < count; ++cycle)
                for (int i = 0; i < _packs.Count; ++i)
                    sum += await operation(i);
            return (timing.End(), sum);
        }
    }

    private int[] Schedule(int probes)
    {
        if (!_historicalProbes)
        {
            var rng = new Random(991144);
            return Enumerable.Range(0, probes).Select(_ => rng.Next(_chunks.Length)).ToArray();
        }
        // A2.4d schedule, extended beyond its original 256 requests.
        int[] requests = new int[probes];
        Span<byte> seed = stackalloc byte[8], digest = stackalloc byte[32];
        BinaryPrimitives.WriteInt32LittleEndian(seed, 20261227);
        for (int i = 0; i < probes; ++i)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed[4..], i);
            SHA256.HashData(seed, digest);
            requests[i] = (int)(BinaryPrimitives.ReadUInt32LittleEndian(digest) % (uint)_chunks.Length);
        }
        return requests;
    }

    private static PackLocation FromRaw(RawPackLocation row) => new(row.Key, row.Ordinal, row.Offset,
        (int)row.Length, (int)row.Length, row.Crc32C, PackEncoding.Raw);

    private sealed record Io(int TailCalls, long TailBytes, int OpenCalls, long OpenBytes,
        int FrameCalls, long FrameBytes);

    private async Task<Io> CountReadsAsync(Stream[] streams)
    {
        int tailCalls = 0, openCalls = 0, frameCalls = 0;
        long tailBytes = 0, openBytes = 0, frameBytes = 0;
        for (int i = 0; i < _packs.Count; ++i)
        {
            var pack = _packs[i];
            using var meter = new Meter(streams[i]);
            _ = await PackReader.DiscoverTailAsync(meter, _limits);
            tailCalls += meter.Calls;
            tailBytes += meter.Check((pack.Physical - 104, 104));
            var index = await PackReader.OpenIndexAsync(meter, _limits);
            openCalls += meter.Calls;
            openBytes += meter.Check((0, 64), (64 + pack.Stored, 60 * pack.Count), (pack.Physical - 104, 104));
            var last = index.At(pack.Count - 1);
            _ = await index.ReadVerifiedFrameAsync(last.Key, last.RawLength);
            frameCalls += meter.Calls;
            frameBytes += meter.Check((last.Offset, last.StoredLength));
        }
        return new(tailCalls, tailBytes, openCalls, openBytes, frameCalls, frameBytes);
    }

    // A separate instrumentation pass on the same underlying source. Counts API calls, not syscalls.
    private sealed class Meter(Stream source) : Stream
    {
        private readonly List<(long Offset, int Size)> _reads = [];
        internal int Calls => _reads.Count;
        public override long Length => source.Length;
        public override long Position { get => source.Position; set => source.Position = value; }
        public override bool CanRead => true;
        public override bool CanSeek => true;
        public override bool CanWrite => false;
        public override long Seek(long offset, SeekOrigin origin) => source.Seek(offset, origin);
        public override void Flush() => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override int Read(byte[] buffer, int offset, int count)
        {
            long start = Position;
            int got = source.Read(buffer, offset, count);
            _reads.Add((start, got));
            return got;
        }

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            long start = Position;
            int got = await source.ReadAsync(buffer, cancellationToken);
            _reads.Add((start, got));
            return got;
        }

        internal long Check(params (long Offset, int Size)[] expected)
        {
            _reads.Sort();
            int i = 0;
            long total = 0;
            foreach (var (offset, size) in expected)
            {
                int consumed = 0;
                while (consumed < size)
                {
                    var read = _reads[i++];
                    Require(read.Offset == offset + consumed && read.Size > 0 && read.Size <= size - consumed,
                        "Unexpected read interval");
                    consumed += read.Size;
                }
                total += consumed;
            }
            Require(i == Calls, "Extra read");
            _reads.Clear();
            return total;
        }
    }
}
