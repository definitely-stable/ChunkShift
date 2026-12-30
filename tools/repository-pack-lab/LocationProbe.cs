using System.Diagnostics;
using System.IO.MemoryMappedFiles;
using System.Security.Cryptography;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

// Measure resolving the same sorted unique queries to all physical copies.
// Scratch and the final result buffers are reused across candidates.
internal sealed class LocationProbe(LocationColumns columns, string[] paths, ChunkObjectKey[] queries)
{
    private readonly LocationColumns.Match[] _matches = new LocationColumns.Match[queries.Length + columns.Copies];
    private readonly RebuiltLocation[] _output = new RebuiltLocation[queries.Length + columns.Copies];
    private readonly int[] _order = new int[queries.Length + columns.Copies];
    private readonly int[] _starts = new int[paths.Length];
    private int _count;

    // A skipped write must not inherit the previous candidate's answer.
    internal void Reset()
    {
        Array.Clear(_matches);
        Array.Clear(_output);
        _count = 0;
    }

    private sealed class Cache(int capacity) : IDisposable
    {
        private readonly List<Stream> _views = new(capacity);
        internal PackIndex?[] Entries { get; } = new PackIndex?[capacity];
        internal long MetadataBytes { get; private set; }
        internal int Opened => _views.Count;

        internal async Task<PackIndex> LoadAsync(int pack, string path, PackDescriptor expected)
        {
            using var file = MemoryMappedFile.CreateFromFile(path, FileMode.Open, null, 0, MemoryMappedFileAccess.Read);
            var view = file.CreateViewStream(0, 0, MemoryMappedFileAccess.Read);
            _views.Add(view); // Keep each view leased while its index can be used.
            var index = await PackReader.OpenAsync(view, new(), expected, false, default);
            Entries[pack] = index;
            MetadataBytes += index.MetadataBytes;
            return index;
        }

        public void Dispose()
        {
            foreach (var source in _views) source.Dispose();
        }
    }

    // Counting sort by pack ordinal. _starts then holds the exclusive
    // end of every pack group and _order scatters back to query order.
    private void Group()
    {
        _count = columns.Locate(queries, _matches);
        Array.Clear(_starts);
        for (int i = 0; i < _count; ++i) ++_starts[columns.Pack(_matches[i].Row)];
        int sum = 0;
        for (int i = 0; i < _starts.Length; ++i)
        {
            int n = _starts[i];
            _starts[i] = sum;
            sum += n;
        }
        for (int i = 0; i < _count; ++i) _order[_starts[columns.Pack(_matches[i].Row)]++] = i;
    }

    // The local filesystem is warm. Only the PackIndex cache starts empty.
    private async Task FillAsync(Cache cache)
    {
        Group();
        for (int i = 0; i < _count; ++i)
        {
            int position = _order[i];
            var (q, row) = _matches[position];
            int pack = columns.Pack(row);
            var index = cache.Entries[pack] ?? await cache.LoadAsync(pack, paths[pack], columns.Table[pack]);
            _output[position] = columns.Indirect(row, queries[q], index);
        }
    }

    internal async ValueTask ResolveAsync(BoundedIndexCache cache, bool residentFirst, int[] pending)
    {
        Group();
        int current = 0, queued = 0;
        Action<PackIndex> consume = index =>
        {
            int begin = current == 0 ? 0 : _starts[current - 1];
            for (int i = begin; i < _starts[current]; ++i)
            {
                int position = _order[i];
                var (q, row) = _matches[position];
                _output[position] = columns.Indirect(row, queries[q], index);
            }
        };
        // In the resident-first control no miss is admitted until all
        // previously cached groups have been used. Each group visits once.
        for (int p = 0; p < _starts.Length; ++p)
        {
            if (_starts[p] == (p == 0 ? 0 : _starts[p - 1])) continue;
            if (residentFirst && !cache.Contains(p)) pending[queued++] = p;
            else
            {
                current = p;
                await cache.VisitAsync(p, consume);
            }
        }
        for (int i = 0; i < queued; ++i)
        {
            current = pending[i];
            await cache.VisitAsync(current, consume);
        }
    }

    internal void Direct() => Resolve(null);

    private void Resolve(Cache? cache)
    {
        _count = columns.Locate(queries, _matches);
        for (int i = 0; i < _count; ++i)
        {
            var (q, row) = _matches[i];
            _output[i] = cache is null
                ? columns.Direct(row, queries[q])
                : columns.Indirect(row, queries[q], cache.Entries[columns.Pack(row)]!);
        }
    }

    private double Hot(Cache? cache, int iterations)
    {
        long start = Stopwatch.GetTimestamp();
        for (int pass = 0; pass < iterations; ++pass) Resolve(cache);
        return Stopwatch.GetElapsedTime(start).TotalMicroseconds / iterations;
    }

    internal sealed record Answer(int Queries, int Hits, int Locations, int Packs,
        long IndexBytes, long CacheBytes, string ResultSha256);

    internal Answer Project()
    {
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> data = stackalloc byte[58];
        var packs = new HashSet<int>();
        int hits = 0, at = 0;
        for (int q = 0; q < queries.Length; ++q)
        {
            int first = at;
            while (at < _count && _matches[at].Query == q) ++at;
            if (at > first) ++hits;
            WriteUInt16LittleEndian(data, PackLayout.SuiteCode(queries[q].HashSuite));
            queries[q].ChunkId.Value.CopyTo(data[2..]);
            WriteInt32LittleEndian(data[34..], at - first);
            digest.AppendData(data[..38]);
            for (int i = first; i < at; ++i)
            {
                var (id, frame) = _output[i];
                if (frame.Key != queries[q]) throw new InvalidDataException("Incorrect output key.");
                packs.Add(columns.Pack(_matches[i].Row));
                id.Value.CopyTo(data);
                WriteInt32LittleEndian(data[32..], frame.Ordinal);
                WriteInt64LittleEndian(data[36..], frame.Offset);
                WriteInt32LittleEndian(data[44..], frame.RawLength);
                WriteInt32LittleEndian(data[48..], frame.StoredLength);
                WriteUInt32LittleEndian(data[52..], frame.Crc32C);
                WriteUInt16LittleEndian(data[56..], (ushort)frame.Encoding);
                digest.AppendData(data);
            }
        }
        if (at != _count) throw new InvalidDataException("Unaccounted answer.");
        long n = packs.Sum(p => (long)columns.Table[p].FrameCount);
        long bytes = packs.Count * 168L + 60 * n;
        return new(queries.Length, hits, at, packs.Count, bytes, bytes + 4 * n,
            Convert.ToHexStringLower(digest.GetHashAndReset()));
    }

    internal async Task<object> MeasureAsync()
    {
        int iterations = queries.Length == 1 ? 4096 : 2;
        var samples = new List<object>();
        Answer? answer = null;
        for (int pass = -1; pass < 4; ++pass)
        {
            using var cache = new Cache(paths.Length);
            Reset();
            long start = Stopwatch.GetTimestamp();
            await FillAsync(cache);
            double fillUs = Stopwatch.GetElapsedTime(start).TotalMicroseconds;
            answer ??= Project();
            if (cache.Opened != answer.Packs || cache.MetadataBytes != answer.CacheBytes || Project() != answer)
                throw new InvalidDataException("Empty-cache answer or cache accounting changed.");
            double directUs = 0, cachedUs = 0;
            bool directFirst = pass is 0 or 3;
            for (int step = 0; step < 2; ++step)
            {
                Reset();
                if ((step == 0) == directFirst) directUs = Hot(null, iterations);
                else cachedUs = Hot(cache, iterations);
                if (Project() != answer) throw new InvalidDataException("Hot answer changed.");
            }
            if (pass >= 0) samples.Add(new { directFirst, directUs, cachedUs, fillUs, cache.Opened, cache.MetadataBytes });
        }
        return new { answer, iterations, samples };
    }
}
