using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Indexes.IndexWire;

namespace ChunkShift.Repository.Indexes;

/// <summary>One immutable suite partition. The private byte image is also the lookup representation.</summary>
internal sealed class IndexSegment
{
    private readonly byte[] _image;
    private readonly int _parents, _packs, _frames, _offsets, _raw, _stored, _crc, _encodings, _table;
    internal SegmentDescriptor Descriptor { get; }

    private IndexSegment(byte[] image, HashSuiteId suite, int keys, int extras, int packs)
    {
        _image = image;
        checked
        {
            int rows = keys + extras;
            _parents = Header + 32 * keys;
            _packs = _parents + 4 * extras;
            _frames = _packs + 4 * rows;
            _offsets = _frames + 4 * rows;
            _raw = _offsets + 8 * rows;
            _stored = _raw + 4 * rows;
            _crc = _stored + 4 * rows;
            _encodings = _crc + 4 * rows;
            _table = _encodings + 2 * rows;
            if (_table + PackBytes * packs + Footer != image.Length)
                throw new InvalidDataException("Incorrect column dimensions.");
        }
        Descriptor = new(new(Hash(image.AsSpan(^Footer))), suite, Hash(KeyBytes(0)), Hash(KeyBytes(keys - 1)),
            keys, extras, packs);
    }

    private ReadOnlySpan<byte> KeyBytes(int key) => _image.AsSpan(Header + 32 * key, 32);
    internal ChunkObjectKey Key(int key) => new(Descriptor.Suite, new(Hash(KeyBytes(key))));
    private int Parent(int extra) => ReadInt32LittleEndian(_image.AsSpan(_parents + 4 * extra));
    private int PackNumber(int row) => ReadInt32LittleEndian(_image.AsSpan(_packs + 4 * row));
    private int FrameNumber(int row) => ReadInt32LittleEndian(_image.AsSpan(_frames + 4 * row));
    private int Raw(int row) => ReadInt32LittleEndian(_image.AsSpan(_raw + 4 * row));
    private int Stored(int row) => ReadInt32LittleEndian(_image.AsSpan(_stored + 4 * row));
    private long Offset(int row) => ReadInt64LittleEndian(_image.AsSpan(_offsets + 8 * row));
    private PackEncoding Encoding(int row) => (PackEncoding)ReadUInt16LittleEndian(_image.AsSpan(_encodings + 2 * row));
    internal PackDescriptor PackAt(int pack) => Pack(_image.AsSpan(_table + PackBytes * pack), Descriptor.Suite);
    internal PackDescriptor PackForRow(int row) => PackAt(PackNumber(row));

    internal RebuiltLocation Location(int row) => new(PackForRow(row).PackId, Frame(row));

    internal PackLocation Frame(int row)
    {
        int key = row < Descriptor.Keys ? row : Parent(row - Descriptor.Keys);
        return new(Key(key), FrameNumber(row), Offset(row), Raw(row), Stored(row),
            ReadUInt32LittleEndian(_image.AsSpan(_crc + 4 * row)), Encoding(row));
    }

    internal static IndexSegment Open(Stream source, SegmentId expected, IndexLimits limits, CancellationToken ct = default)
    {
        limits.Validate();
        Span<byte> h = stackalloc byte[Header];
        ReadHeader(source, h, limits.MaxSegmentBytes, ct);
        CheckHeader(h, SegmentMagic);
        var suite = Suite(ReadUInt16LittleEndian(h[12..]));
        if (ReadUInt16LittleEndian(h[14..]) != 0 || h[28..].ContainsAnyExcept((byte)0))
            throw new NotSupportedException("Unsupported segment flags or reserved fields.");
        int n = Count(h[16..]), c = Count(h[20..]), p = Count(h[24..]);
        limits.CheckSegment(n, c, p);
        byte[] image = ReadBody(source, h, SegmentBytes(n, c, p), expected.Value, ct);
        var segment = new IndexSegment(image, suite, n, c, p);
        segment.Validate(limits, ct);
        return segment;
    }

    // Only canonical (suite, ChunkId, PackId) input. Writer and reader
    // both check physical invariants, even for caller-constructed rows.
    internal static IndexSegment Create(ReadOnlySpan<RebuiltLocation> rows,
        IReadOnlyDictionary<PackId, PackDescriptor> descriptors, IndexLimits limits, CancellationToken ct = default)
    {
        limits.Validate();
        ct.ThrowIfCancellationRequested();
        if (rows.IsEmpty) throw new ArgumentException("Cannot create an empty segment.", nameof(rows));
        if (rows.Length > limits.MaxSegmentLocations || rows.Length > limits.MaxLocations)
            throw new IndexLimitException("Too many segment rows.");
        var suite = rows[0].Frame.Key.HashSuite;
        var numbers = new Dictionary<PackId, int>();
        int keys = 0;
        for (int i = 0; i < rows.Length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            ref readonly var row = ref rows[i];
            if (row.Frame.Key.HashSuite != suite || i != 0 && IndexOrder.Compare(rows[i - 1], row) >= 0)
                throw new InvalidDataException("Expected a strictly sorted single-suite segment.");
            if (i == 0 || rows[i - 1].Frame.Key != row.Frame.Key) ++keys;
            if ((i == 0 || rows[i - 1].PackId != row.PackId) && numbers.TryAdd(row.PackId, 0) &&
                numbers.Count > Math.Min(limits.MaxSegmentPacks, limits.MaxPacks))
                throw new IndexLimitException("Too many packs in the segment.");
        }
        int extras = rows.Length - keys;
        limits.CheckSegment(keys, extras, numbers.Count);
        var ids = numbers.Keys.ToArray();
        Array.Sort(ids, static (a, b) => IndexOrder.Compare(a.Value, b.Value));
        byte[] image = new byte[checked((int)SegmentBytes(keys, extras, ids.Length))];
        Prefix(image, SegmentMagic);
        WriteUInt16LittleEndian(image.AsSpan(12), PackLayout.SuiteCode(suite));
        WriteInt32LittleEndian(image.AsSpan(16), keys);
        WriteInt32LittleEndian(image.AsSpan(20), extras);
        WriteInt32LittleEndian(image.AsSpan(24), ids.Length);
        int packTable = image.Length - Footer - PackBytes * ids.Length;
        for (int i = 0; i < ids.Length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            if (!descriptors.TryGetValue(ids[i], out var pack) || pack.PackId != ids[i] || pack.HashSuite != suite)
                throw new InvalidDataException("Missing or conflicting pack descriptor.");
            limits.CheckPack(pack);
            PackRow(image.AsSpan(packTable + PackBytes * i), pack);
            numbers[ids[i]] = i;
        }
        var layout = new IndexSegment(image, suite, keys, extras, ids.Length);
        int primary = 0, extra = 0, packNumber = 0;
        for (int i = 0; i < rows.Length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            ref readonly var row = ref rows[i];
            int target;
            if (i == 0 || rows[i - 1].Frame.Key != row.Frame.Key)
            {
                row.Frame.Key.ChunkId.Value.CopyTo(image.AsSpan(Header + 32 * primary));
                target = primary++;
            }
            else
            {
                WriteInt32LittleEndian(image.AsSpan(layout._parents + 4 * extra), primary - 1);
                target = keys + extra++;
            }
            var frame = row.Frame;
            if (i == 0 || rows[i - 1].PackId != row.PackId) packNumber = numbers[row.PackId];
            WriteInt32LittleEndian(image.AsSpan(layout._packs + 4 * target), packNumber);
            WriteInt32LittleEndian(image.AsSpan(layout._frames + 4 * target), frame.Ordinal);
            WriteInt64LittleEndian(image.AsSpan(layout._offsets + 8 * target), frame.Offset);
            WriteInt32LittleEndian(image.AsSpan(layout._raw + 4 * target), frame.RawLength);
            WriteInt32LittleEndian(image.AsSpan(layout._stored + 4 * target), frame.StoredLength);
            WriteUInt32LittleEndian(image.AsSpan(layout._crc + 4 * target), frame.Crc32C);
            WriteUInt16LittleEndian(image.AsSpan(layout._encodings + 2 * target), (ushort)frame.Encoding);
        }
        Seal(image);
        var segment = new IndexSegment(image, suite, keys, extras, ids.Length);
        segment.Validate(limits, ct);
        return segment;
    }

    internal void WriteTo(Stream output) => output.Write(_image);

    private void Validate(IndexLimits limits, CancellationToken ct)
    {
        var d = Descriptor;
        for (int i = 1; i < d.Keys; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            if (KeyBytes(i - 1).SequenceCompareTo(KeyBytes(i)) >= 0)
                throw new InvalidDataException("Unsorted or duplicate index key.");
        }
        int previous = -1, copies = 1;
        for (int i = 0; i < d.Extras; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            int parent = Parent(i);
            if ((uint)parent >= d.Keys || parent < previous)
                throw new InvalidDataException("Invalid alternate parent.");
            int row = d.Keys + i;
            int prior = previous == parent ? row - 1 : parent;
            if (PackNumber(row) <= PackNumber(prior) || Raw(row) != Raw(parent))
                throw new InvalidDataException("Duplicate, misordered or inconsistent alternate.");
            copies = previous == parent ? copies + 1 : 2;
            if (copies > limits.MaxCopiesPerKey)
                throw new IndexLimitException("Too many locations for one key.");
            previous = parent;
        }
        for (int p = 0; p < d.Packs; ++p)
        {
            if ((p & 4095) == 0) ct.ThrowIfCancellationRequested();
            var pack = PackAt(p);
            limits.CheckPack(pack);
            if (p > 0 && IndexOrder.Compare(PackAt(p - 1).PackId.Value, pack.PackId.Value) >= 0)
                throw new InvalidDataException("Pack table is not strictly ordered.");
        }
        ValidateFrames(limits.Pack, ct);
    }

    // Sort only two numeric arrays. Ordinals in a segment can be sparse
    // when other frames of this pack live in disjoint key ranges.
    private void ValidateFrames(PackLimits limits, CancellationToken ct)
    {
        int length = Descriptor.Keys + Descriptor.Extras;
        int[]? rows = null;
        ulong previous = 0;
        for (int i = 0; i < length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            ulong key = PhysicalKey(i);
            if (i != 0 && previous >= key)
            {
                rows = PhysicalOrder(length, ct);
                break;
            }
            previous = key;
        }
        int current = -1, lastOrdinal = -1;
        long end = 0, lastEnd = 0, decoded = 0;
        PackDescriptor descriptor = default;
        for (int i = 0; i < length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            int row = rows == null ? i : rows[i], pack = PackNumber(row), ordinal = FrameNumber(row);
            if (current != pack)
            {
                if (pack != ++current) throw new InvalidDataException("Unreferenced pack.");
                descriptor = PackAt(pack);
                end = descriptor.PhysicalBytes - PackLayout.TailBytes -
                    (long)descriptor.FrameCount * PackLayout.IndexStride;
                lastOrdinal = -1;
                lastEnd = PackLayout.HeaderBytes;
                decoded = 0;
            }
            int raw = Raw(row), stored = Stored(row);
            long offset = Offset(row);
            if (ordinal <= lastOrdinal || ordinal >= descriptor.FrameCount || offset < lastEnd ||
                ordinal == lastOrdinal + 1 && offset != lastEnd ||
                stored < 0 || raw < 0 || offset > end || stored > end - offset ||
                ordinal == descriptor.FrameCount - 1 && stored != end - offset)
                throw new InvalidDataException("Invalid frame extent or ordinal.");
            long gap = ordinal - lastOrdinal - 1L, remaining = descriptor.FrameCount - ordinal - 1L;
            long suffix = end - offset - stored;
            if (offset - lastEnd > gap * uint.MaxValue || suffix > remaining * uint.MaxValue)
                throw new InvalidDataException("Extent cannot be covered by omitted frames.");
            int maxStored = Math.Min(limits.MaxStoredBytes, Array.MaxLength);
            if (offset - lastEnd > gap * maxStored || suffix > remaining * maxStored ||
                raw > Math.Min(limits.MaxRawBytes, Array.MaxLength) ||
                stored > maxStored || raw > limits.MaxDecodedBytes - decoded)
                throw new IndexLimitException("Frame exceeds the configured budget.");
            if (Encoding(row) switch
                {
                    PackEncoding.Raw => raw != stored,
                    PackEncoding.ZstdSingleChunk => stored == 0,
                    _ => throw new NotSupportedException("Unknown encoding.")
                })
                throw new InvalidDataException("Invalid frame lengths for encoding.");
            lastOrdinal = ordinal;
            lastEnd = offset + stored;
            decoded += raw;
        }
        if (current + 1 != Descriptor.Packs) throw new InvalidDataException("Unreferenced pack.");
        ct.ThrowIfCancellationRequested();
    }

    private ulong PhysicalKey(int i)
    {
        int pack = PackNumber(i), frame = FrameNumber(i);
        if ((uint)pack >= Descriptor.Packs || frame < 0)
            throw new InvalidDataException("Invalid pack or frame ordinal.");
        return ((ulong)pack << 32) | (uint)frame;
    }

    private int[] PhysicalOrder(int length, CancellationToken ct)
    {
        var physical = GC.AllocateUninitializedArray<ulong>(length);
        var rows = GC.AllocateUninitializedArray<int>(length);
        for (int i = 0; i < length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            physical[i] = PhysicalKey(i);
            rows[i] = i;
        }
        Array.Sort(physical, rows);
        return rows;
    }

    internal readonly record struct Matches(int Primary, int FirstExtra, int Count)
    {
        internal int Row(int i) => (uint)i >= Count ? throw new ArgumentOutOfRangeException(nameof(i)) :
            i == 0 ? Primary : FirstExtra + i - 1;
    }

    internal Matches Locate(ChunkObjectKey key)
    {
        int next = 0, parent = 0;
        return key.HashSuite == Descriptor.Suite ? Find(key.ChunkId.Value, ref next, ref parent, false) : default;
    }

    // One binary search for a point. A batch advances both sorted columns
    // monotonically. Scan short gaps and bracket longer jumps exponentially.
    internal Matches Find(Hash256 id, ref int next, ref int parent, bool consecutive)
    {
        Span<byte> key = stackalloc byte[32];
        id.CopyTo(key);
        int end = Descriptor.Keys;
        if (consecutive)
        {
            int stop = Math.Min(end, next + 32);
            while (next < stop && KeyBytes(next).SequenceCompareTo(key) < 0) ++next;
            if (next < stop) end = next;
            else
            {
                for (int step = 1; next < end; step *= 2)
                {
                    int probe = next + Math.Min(step, end - next) - 1;
                    if (KeyBytes(probe).SequenceCompareTo(key) >= 0)
                    {
                        end = probe;
                        break;
                    }
                    next = probe + 1;
                }
            }
        }
        while (next < end)
        {
            int mid = next + (end - next) / 2;
            if (KeyBytes(mid).SequenceCompareTo(key) < 0) next = mid + 1;
            else end = mid;
        }
        if (next >= Descriptor.Keys || !KeyBytes(next).SequenceEqual(key)) return default;
        int primary = next++;
        if (parent >= Descriptor.Extras) return new(primary, 0, 1);
        if (Parent(parent) < primary)
        {
            // Search for the first parent >= primary. Any equal position
            // could lose earlier copies in the same group.
            int high = Descriptor.Extras;
            if (consecutive)
            {
                high = parent + 1;
                while (high < Descriptor.Extras && Parent(high) < primary)
                {
                    high = Math.Min(Descriptor.Extras, high + (high - parent));
                }
            }
            while (parent < high)
            {
                int mid = parent + (high - parent) / 2;
                if (Parent(mid) < primary) parent = mid + 1;
                else high = mid;
            }
        }
        int start = parent;
        while (parent < Descriptor.Extras && Parent(parent) == primary) ++parent;
        return new(primary, Descriptor.Keys + start, parent - start + 1);
    }
}
