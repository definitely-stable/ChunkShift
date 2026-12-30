using System.Runtime.CompilerServices;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

internal enum BatchPlan { Merge, Sparse32, Gallop, Gallop8, Gap32, LowerBound, Fanout8 }

// #145 E3. One suite partition, no persisted segment or authority decision.
// Both controls share the exact same key, pack and ordinal columns. Only A
// uses the extra coordinate column. Neither stores a PackId per location.
internal sealed class LocationColumns
{
    internal readonly record struct Match(int Query, int Row);
    private readonly record struct Coordinates(long Offset, int Raw, int Stored, uint Crc, PackEncoding Encoding);

    internal PackDescriptor[] Table { get; }
    private readonly Hash256[] _keys;
    private readonly uint[] _packs;
    private readonly uint[] _frames;
    private readonly uint[] _parents;
    private readonly Coordinates[] _coordinates;
    private readonly int _maxExtra;
    private int[]? _prefixEnds;
    internal int Copies => _parents.Length;

    // Both output bounds apply. Multiple physical rows can share one key.
    internal int Capacity(int queries) =>
        (int)Math.Min(_frames.Length, queries + Math.Min(Copies, (long)_maxExtra * queries));

    internal object Sizes => new
    {
        keys = _keys.Length, copies = Copies, packs = Table.Length,
        keyBytes = (long)_keys.Length * Unsafe.SizeOf<Hash256>(),
        referenceBytes = (long)_packs.Length * sizeof(uint) * 2,
        parentBytes = (long)Copies * sizeof(uint),
        coordinateBytes = (long)_coordinates.Length * Unsafe.SizeOf<Coordinates>(),
        tableBytes = (long)Table.Length * Unsafe.SizeOf<PackDescriptor>()
    };

    internal LocationColumns(PackRebuild source)
    {
        Table = source.Packs.ToArray();
        if (Table.Length == 0 || Table.Any(p => p.HashSuite != Table[0].HashSuite))
            throw new InvalidDataException("A single nonempty suite partition is required.");

        int count = source.Locations.Count;
        var ids = new Hash256[count];
        int[] order = new int[count];
        for (int i = 0; i < count; ++i)
        {
            ids[i] = source.Locations[i].Frame.Key.ChunkId.Value;
            order[i] = i;
        }
        // Ties follow canonical rebuild order. This never implies preference.
        Array.Sort(order, (a, b) =>
        {
            int diff = Compare(ids[a], ids[b]);
            return diff != 0 ? diff : a.CompareTo(b);
        });
        int unique = 0, groupStart = 0;
        for (int i = 0; i < count; ++i)
        {
            if (i == 0 || ids[order[i]] != ids[order[i - 1]])
            {
                ++unique;
                groupStart = i;
            }
            else _maxExtra = Math.Max(_maxExtra, i - groupStart);
        }

        _keys = new Hash256[unique];
        _parents = new uint[count - unique];
        _packs = new uint[count];
        _frames = new uint[count];
        _coordinates = new Coordinates[count];
        var ordinals = new Dictionary<PackId, uint>(Table.Length);
        for (int i = 0; i < Table.Length; ++i) ordinals.Add(Table[i].PackId, (uint)i);

        int primary = 0, extra = 0;
        foreach (int i in order)
        {
            var (id, frame) = source.Locations[i];
            int row;
            if (primary == 0 || _keys[primary - 1] != ids[i])
            {
                row = primary++;
                _keys[row] = ids[i];
            }
            else
            {
                if (frame.RawLength != _coordinates[primary - 1].Raw)
                    throw new InvalidDataException("Conflicting logical lengths.");
                _parents[extra] = (uint)(primary - 1);
                row = unique + extra++;
            }
            _packs[row] = ordinals[id];
            _frames[row] = checked((uint)frame.Ordinal);
            _coordinates[row] = new(frame.Offset, frame.RawLength, frame.StoredLength, frame.Crc32C, frame.Encoding);
        }
    }

    internal static int Compare(Hash256 left, Hash256 right)
    {
        Span<byte> bytes = stackalloc byte[64];
        left.CopyTo(bytes);
        right.CopyTo(bytes[32..]);
        return bytes[..32].SequenceCompareTo(bytes[32..]);
    }

    // A Git-style cumulative count of distinct rows per leading byte.
    // The last end fits int because it is the length of the resident array.
    // Only the fanout experiment builds this derived table, before any reads.
    internal void BuildFanout()
    {
        var ends = new int[256];
        int low = 0;
        for (int p = 0; p < 255; ++p)
        {
            int high = _keys.Length;
            while (low < high)
            {
                int mid = low + (high - low) / 2;
                if (Prefix(_keys[mid]) <= p) low = mid + 1;
                else high = mid;
            }
            ends[p] = low;
        }
        ends[255] = _keys.Length;
        _prefixEnds = ends;
    }

    internal ReadOnlySpan<int> PrefixEnds => _prefixEnds ??
        throw new InvalidOperationException("The prefix directory has not been built.");

    private static byte Prefix(Hash256 id)
    {
        Span<byte> bytes = stackalloc byte[32];
        id.CopyTo(bytes);
        return bytes[0];
    }

    // One point retains binary search. Dense sorted requests retain the
    // streaming merge. Sparse requests skip gaps in both sorted columns.
    internal bool IsSparse(int count) => count > 1 && count <= _keys.Length / 32;

    internal int Locate(ReadOnlySpan<ChunkObjectKey> queries, Span<Match> matches, BatchPlan plan = BatchPlan.Sparse32)
    {
        if (queries.Length <= 1 || plan == BatchPlan.Merge ||
            (plan == BatchPlan.Sparse32 && !IsSparse(queries.Length))) return Merge(queries, matches);

        if (plan is BatchPlan.LowerBound or BatchPlan.Fanout8)
            return MergeRanges(queries, matches, plan == BatchPlan.Fanout8 ? PrefixEnds : default);

        // A wider first bracket skips up to eight keys with one comparison.
        // Refine from the same low cursor even when the first probe overshoots.
        bool denseGaps = plan == BatchPlan.Gap32 && !IsSparse(queries.Length);
        int firstStep = plan == BatchPlan.Gallop8 ? 8 : 1;
        int entry = 0, alternate = 0, written = 0;
        for (int q = 0; q < queries.Length; ++q)
        {
            if (queries[q].HashSuite != Table[0].HashSuite) continue;
            var id = queries[q].ChunkId.Value;
            entry = denseGaps ? ScanThenJump(entry, id) : Advance(_keys, entry, new SearchKey(id), firstStep);
            if (entry == _keys.Length) break;
            if (_keys[entry] != id) continue;
            Append(matches, q, entry, ref alternate, ref written);
            ++entry; // BatchLocate receives sorted, distinct keys.
        }
        return written;
    }

    private void Append(Span<Match> matches, int q, int entry, ref int alternate, ref int written)
    {
        matches[written++] = new(q, entry);
        if (alternate >= Copies) return;
        alternate = Advance(_parents, alternate, (uint)entry);
        while (alternate < Copies && _parents[alternate] == entry)
            matches[written++] = new(q, _keys.Length + alternate++);
    }

    // LowerBound starts a single merge at the first in-suite query. Fanout8
    // starts one merge at the first row of each requested nonempty bucket.
    // An exhausted (or empty) bucket cannot match a row in the next bucket.
    private int MergeRanges(ReadOnlySpan<ChunkObjectKey> queries, Span<Match> matches, ReadOnlySpan<int> ends)
    {
        int entry = 0, end = _keys.Length, previous = -1, alternate = 0, written = 0;
        for (int q = 0; q < queries.Length; ++q)
        {
            if (queries[q].HashSuite != Table[0].HashSuite) continue;
            var id = queries[q].ChunkId.Value;
            int prefix = ends.IsEmpty ? 0 : Prefix(id);
            if (prefix != previous)
            {
                previous = prefix;
                if (ends.IsEmpty) entry = LowerBound(_keys, 0, end, new SearchKey(id));
                else
                {
                    entry = prefix == 0 ? 0 : ends[prefix - 1];
                    end = ends[prefix];
                }
            }
            while (entry < end && Compare(_keys[entry], id) < 0) ++entry;
            if (entry == end || _keys[entry] != id) continue;
            Append(matches, q, entry, ref alternate, ref written);
            ++entry;
        }
        return written;
    }

    // Dense batches may contain long empty intervals. Keep adjacent reads
    // sequential, then resume at the first key the linear scan did not test.
    private int ScanThenJump(int entry, Hash256 id)
    {
        int stop = entry + Math.Min(32, _keys.Length - entry);
        while (entry < stop && Compare(_keys[entry], id) < 0) ++entry;
        return entry < stop ? entry : Advance(_keys, entry, new SearchKey(id));
    }

    private readonly struct SearchKey(Hash256 id) : IComparable<Hash256>
    {
        public int CompareTo(Hash256 other) => Compare(id, other);
    }

    // Gallop from the previous cursor, then find the first value >= target
    // in the bracket. A parent can occur more than once. An arbitrary equal
    // position would silently lose alternatives. Clamp before adding to low.
    private static int Advance<T, TKey>(T[] data, int low, TKey target, int firstStep = 1)
        where TKey : struct, IComparable<T>
    {
        int high = data.Length;
        for (long step = firstStep; low < high; step *= 2)
        {
            int probe = low + (int)Math.Min(step, high - low) - 1;
            if (target.CompareTo(data[probe]) <= 0)
            {
                high = probe;
                break;
            }
            low = probe + 1;
        }
        return LowerBound(data, low, high, target);
    }

    private static int LowerBound<T, TKey>(T[] data, int low, int high, TKey target)
        where TKey : struct, IComparable<T>
    {
        while (low < high)
        {
            int mid = low + (high - low) / 2;
            if (target.CompareTo(data[mid]) > 0) low = mid + 1;
            else high = mid;
        }
        return low;
    }

    // The original implementation is also the paired measurement control.
    private int Merge(ReadOnlySpan<ChunkObjectKey> queries, Span<Match> matches)
    {
        int entry = 0, alternate = 0, written = 0;
        for (int q = 0; q < queries.Length; ++q)
        {
            if (queries[q].HashSuite != Table[0].HashSuite) continue;
            var id = queries[q].ChunkId.Value;
            if (queries.Length == 1)
            {
                entry = LowerBound(_keys, 0, _keys.Length, new SearchKey(id));
                alternate = LowerBound(_parents, 0, Copies, (uint)entry);
            }
            else
            {
                while (entry < _keys.Length && Compare(_keys[entry], id) < 0) ++entry;
                while (alternate < Copies && _parents[alternate] < entry) ++alternate;
            }
            if (entry == _keys.Length || _keys[entry] != id) continue;
            matches[written++] = new(q, entry);
            while (alternate < Copies && _parents[alternate] == entry)
                matches[written++] = new(q, _keys.Length + alternate++);
        }
        return written;
    }

    internal int Pack(int row) => (int)_packs[row];
    internal int FrameOrdinal(int row) => (int)_frames[row];

    internal RebuiltLocation Direct(int row, ChunkObjectKey key)
    {
        var c = _coordinates[row];
        return new(Table[Pack(row)].PackId,
            new(key, (int)_frames[row], c.Offset, c.Raw, c.Stored, c.Crc, c.Encoding));
    }

    internal RebuiltLocation Indirect(int row, ChunkObjectKey key, PackIndex index) =>
        Indirect(row, FrameOrdinal(row), key, index);

    internal RebuiltLocation Indirect(int row, int ordinal, ChunkObjectKey key, PackIndex index)
    {
        var frame = index.At(ordinal);
        if (frame.Key != key || index.PackId != Table[Pack(row)].PackId)
            throw new InvalidDataException("Indirect location mismatch.");
        return new(index.PackId, frame);
    }

    // One-to-one comparison against the independently projected flat source.
    internal void Validate(PackRebuild source)
    {
        int[] starts = new int[Table.Length];
        for (int i = 1; i < Table.Length; ++i)
            starts[i] = starts[i - 1] + Table[i - 1].FrameCount;
        var seen = new bool[source.Locations.Count];
        for (int row = 0; row < seen.Length; ++row)
        {
            int entry = row < _keys.Length ? row : (int)_parents[row - _keys.Length];
            var key = new ChunkObjectKey(Table[0].HashSuite, new(_keys[entry]));
            int original = starts[Pack(row)] + (int)_frames[row];
            if (seen[original] || source.Locations[original] != Direct(row, key))
                throw new InvalidDataException("Lost or changed a location.");
            seen[original] = true;
        }
        for (int i = 1; i < _keys.Length; ++i)
            if (Compare(_keys[i - 1], _keys[i]) >= 0) throw new InvalidDataException("Key order.");
        var other = Table[0].HashSuite == HashSuiteIds.Sha256V1 ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        if (Locate([new(other, new(_keys[0]))], []) != 0)
            throw new InvalidDataException("Wrong suite matched.");
    }
}
