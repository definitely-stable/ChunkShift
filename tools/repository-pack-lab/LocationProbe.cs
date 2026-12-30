using System.Diagnostics;
using System.IO.MemoryMappedFiles;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

internal enum GroupLayout { Positions, Frame32, Frame16 }

// Measure resolving the same sorted unique queries to all physical copies.
// Scratch and the final result buffers are reused across batches.
internal sealed class LocationProbe(LocationColumns columns, string[] paths, ChunkObjectKey[] queries,
    BatchPlan plan, GroupLayout layout = GroupLayout.Positions)
{
    // One slot per returned location, including alternate copies. Position
    // addresses the result and the match, not necessarily the query.
    private readonly record struct FrameTarget(int Ordinal, int Position);

    private readonly LocationColumns.Match[] _matches = new LocationColumns.Match[columns.Capacity(queries.Length)];
    private readonly RebuiltLocation[] _output = new RebuiltLocation[columns.Capacity(queries.Length)];
    private readonly int[] _order = layout == GroupLayout.Frame32 ? [] : new int[columns.Capacity(queries.Length)];
    private readonly FrameTarget[]? _targets = layout == GroupLayout.Frame32
        ? new FrameTarget[columns.Capacity(queries.Length)] : null;
    internal bool Compact { get; } = layout == GroupLayout.Frame16 &&
        FitsCompact(columns.Capacity(queries.Length), columns.Table);
    private readonly int[] _groups = new int[plan != BatchPlan.Merge && UsePairs(columns.Capacity(queries.Length), paths.Length)
        ? columns.Capacity(queries.Length) : paths.Length];
    private int _count;

    internal object Workspace(long allocated) => new
    {
        allocated, capacity = _matches.Length,
        matchBytes = _matches.LongLength * Unsafe.SizeOf<LocationColumns.Match>(),
        outputBytes = _output.LongLength * Unsafe.SizeOf<RebuiltLocation>(),
        groupBytes = _groups.LongLength * sizeof(int),
        positionBytes = Compact ? 0 : _order.LongLength * sizeof(int),
        targetBytes = Compact ? _order.LongLength * sizeof(int)
            : (_targets?.LongLength ?? 0) * Unsafe.SizeOf<FrameTarget>()
    };

    // These are counts, not maximum indices. Reserve all possible copies.
    // Outside the domain the same Int32 array holds ordinary result positions.
    internal static bool FitsCompact(int capacity, ReadOnlySpan<PackDescriptor> table)
    {
        const int limit = ushort.MaxValue + 1;
        if (capacity is < 0 or > limit) return false;
        foreach (ref readonly var pack in table)
            if (pack.FrameCount is < 0 or > limit) return false;
        return true;
    }

    // Only the pack-number keys participate in sorting. Every bit pattern
    // of this transient payload, including -1, is a valid pair.
    internal static int EncodeTarget(int ordinal, int position) =>
        (checked((ushort)ordinal) << 16) | checked((ushort)position);

    internal static (int Ordinal, int Position) DecodeTarget(int target) =>
        (target >>> 16, target & ushort.MaxValue);

    internal static bool UsePairs(int locations, int packs) => locations <= packs / 32;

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

    // Both paths visit packs in ordinal order and scatter back to query order.
    // For few matches sort only (pack, position) pairs. Otherwise counting
    // sort leaves the exclusive end of every pack in _groups.
    internal bool Group()
    {
        if (plan != BatchPlan.Merge && UsePairs(_count, paths.Length))
        {
            for (int i = 0; i < _count; ++i)
            {
                int row = _matches[i].Row;
                _groups[i] = columns.Pack(row);
                if (_targets != null) _targets[i] = new(columns.FrameOrdinal(row), i);
                else _order[i] = Compact ? EncodeTarget(columns.FrameOrdinal(row), i) : i;
            }
            var packs = _groups.AsSpan(0, _count);
            if (_targets == null) packs.Sort(_order.AsSpan(0, _count));
            else packs.Sort(_targets.AsSpan(0, _count));
            return true;
        }
        Array.Clear(_groups);
        for (int i = 0; i < _count; ++i) ++_groups[columns.Pack(_matches[i].Row)];
        int sum = 0;
        for (int i = 0; i < _groups.Length; ++i)
        {
            int n = _groups[i];
            _groups[i] = sum;
            sum += n;
        }
        if (Compact)
        {
            for (int i = 0; i < _count; ++i)
            {
                int row = _matches[i].Row;
                _order[_groups[columns.Pack(row)]++] = EncodeTarget(columns.FrameOrdinal(row), i);
            }
        }
        else if (_targets == null)
        {
            for (int i = 0; i < _count; ++i) _order[_groups[columns.Pack(_matches[i].Row)]++] = i;
        }
        else
        {
            for (int i = 0; i < _count; ++i)
            {
                int row = _matches[i].Row;
                _targets[_groups[columns.Pack(row)]++] = new(columns.FrameOrdinal(row), i);
            }
        }
        return false;
    }

    // The local filesystem is warm. Only the PackIndex cache starts empty.
    private async Task FillAsync(Cache cache)
    {
        Search();
        Group();
        for (int i = 0; i < _count; ++i)
        {
            int position = _targets == null ? _order[i] : _targets[i].Position;
            if (Compact) position = DecodeTarget(position).Position;
            var (q, row) = _matches[position];
            int pack = columns.Pack(row);
            var index = cache.Entries[pack] ?? await cache.LoadAsync(pack, paths[pack], columns.Table[pack]);
            int ordinal = Compact ? DecodeTarget(_order[i]).Ordinal
                : _targets?[i].Ordinal ?? columns.FrameOrdinal(row);
            _output[position] = columns.Indirect(row, ordinal, queries[q], index);
        }
    }

    internal void Search() => _count = columns.Locate(queries, _matches, plan);

    internal ValueTask ResolveAsync(BoundedIndexCache cache, bool residentFirst, int[] pending)
    {
        Search();
        return ResolveMatchesAsync(cache, residentFirst, pending);
    }

    internal ValueTask ResolveMatchesAsync(BoundedIndexCache cache, bool residentFirst, int[] pending) =>
        ResolveGroupsAsync(cache, residentFirst, pending, Group());

    // The attribution and ordinal studies verify every counting-sort group.
    internal ReadOnlySpan<int> GroupEnds => _groups;
    internal ReadOnlySpan<LocationColumns.Match> Matches => _matches.AsSpan(0, _count);

    internal async ValueTask ResolveGroupsAsync(BoundedIndexCache cache, bool residentFirst, int[] pending,
        bool sparse, StageBuffer? stages = null)
    {
        int current = 0, queued = 0;
        Action<PackIndex> consume = index =>
        {
            int begin = current, end = current + 1;
            if (sparse)
            {
                while (end < _count && _groups[end] == _groups[current]) ++end;
            }
            else
            {
                begin = current == 0 ? 0 : _groups[current - 1];
                end = _groups[current];
            }
            if (Compact)
            {
                for (int i = begin; i < end; ++i)
                {
                    var (ordinal, position) = DecodeTarget(_order[i]);
                    var (q, row) = _matches[position];
                    _output[position] = columns.Indirect(row, ordinal, queries[q], index);
                }
                return;
            }
            if (_targets != null)
            {
                for (int i = begin; i < end; ++i)
                {
                    var (ordinal, position) = _targets[i];
                    var (q, row) = _matches[position];
                    _output[position] = columns.Indirect(row, ordinal, queries[q], index);
                }
                return;
            }
            if (stages != null)
            {
                stages.Resolve(begin, end, _order, _matches, queries, columns, index, _output);
                return;
            }
            for (int i = begin; i < end; ++i)
            {
                int position = _order[i];
                var (q, row) = _matches[position];
                _output[position] = columns.Indirect(row, queries[q], index);
            }
        };
        // In the resident-first control no miss is admitted until all
        // previously cached groups have been used. Each group visits once.
        int length = sparse ? _count : _groups.Length;
        for (int g = 0; g < length; ++g)
        {
            // In pair mode zero is a valid pack. In counting mode an
            // exclusive end of zero denotes an empty first group.
            if (g == 0 && !sparse && _groups[0] == 0) continue;
            if (g > 0 && _groups[g] == _groups[g - 1]) continue;
            int pack = sparse ? _groups[g] : g;
            if (residentFirst && !cache.Contains(pack)) pending[queued++] = g;
            else
            {
                current = g;
                await cache.VisitAsync(pack, consume);
            }
        }
        for (int i = 0; i < queued; ++i)
        {
            current = pending[i];
            await cache.VisitAsync(sparse ? _groups[current] : current, consume);
        }
    }

    // A single reusable group separates verified reads and final stores.
    // The usual fused loop above remains the timing control.
    internal sealed class StageBuffer(int capacity)
    {
        private readonly RebuiltLocation[] _rows = new RebuiltLocation[capacity];
        internal long GatherTicks { get; private set; }
        internal long ScatterTicks { get; private set; }
        internal int Groups { get; private set; }
        internal int Rows { get; private set; }

        internal void Reset()
        {
            Array.Clear(_rows);
            GatherTicks = ScatterTicks = 0;
            Groups = Rows = 0;
        }

        internal void Resolve(int begin, int end, int[] order, LocationColumns.Match[] matches,
            ChunkObjectKey[] keys, LocationColumns data, PackIndex index, RebuiltLocation[] output)
        {
            if (end <= begin || end - begin > _rows.Length)
                throw new InvalidDataException("Invalid group size.");
            long start = Stopwatch.GetTimestamp();
            for (int i = begin; i < end; ++i)
            {
                var (q, row) = matches[order[i]];
                _rows[i - begin] = data.Indirect(row, keys[q], index);
            }
            long split = Stopwatch.GetTimestamp();
            for (int i = begin; i < end; ++i) output[order[i]] = _rows[i - begin];
            long finish = Stopwatch.GetTimestamp();
            GatherTicks += split - start;
            ScatterTicks += finish - split;
            ++Groups;
            Rows += end - begin;
        }
    }

    internal void Direct() => Resolve(null);

    private void Resolve(Cache? cache)
    {
        Search();
        CopyMatches(cache);
    }

    internal void DirectMatches() => CopyMatches(null);

    private void CopyMatches(Cache? cache)
    {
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
