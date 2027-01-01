using System.Diagnostics;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Indexes.IndexWire;

namespace ChunkShift.Repository.Indexes;

/// <summary>One immutable suite partition. The private byte image is also the lookup representation.</summary>
internal sealed class IndexSegment
{
    private readonly byte[] _image;
    private readonly int _length;
    private readonly int _parents, _packs, _frames, _offsets, _raw, _stored, _crc, _encodings, _table;
    internal SegmentDescriptor Descriptor { get; }

    private IndexSegment(byte[] image, HashSuiteId suite, int keys, int extras, int packs, int length)
    {
        _image = image;
        _length = length;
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
            if (_table + PackBytes * packs + Footer != length || length > image.Length)
                throw new InvalidDataException("Incorrect column dimensions.");
        }
        Descriptor = new(new(Hash(image.AsSpan(length - Footer, Footer))), suite,
            Hash(KeyBytes(0)), Hash(KeyBytes(keys - 1)), keys, extras, packs);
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

    // Owned by one single-consumer view during one operation. Active
    // windows and LRU entries never acquire separate permutation buffers.
    internal sealed class OrderScratch
    {
        private int[] _values = [];

        internal Span<int> Acquire(int count)
        {
            if (_values.Length < count)
            {
                _values = [];
                _values = GC.AllocateUninitializedArray<int>(count);
            }
            return _values.AsSpan(0, count);
        }

        internal void Release() => _values = [];
    }

    // A window exclusively owns its current private image. It exposes values
    // only, so loading a new slot can overwrite the old storage after eviction.
    internal sealed class Window(OrderScratch? order = null)
    {
        private IndexSegment? _current;

        private IndexSegment Current => _current ?? throw new InvalidOperationException("No verified image.");
        internal SegmentDescriptor Descriptor => Current.Descriptor;
        internal int Capacity => Current._image.Length;

        // Array bounds alone cannot protect a shorter logical image. Guard
        // every row and cursor supplied by the owning layer at this boundary.
        internal ChunkObjectKey Key(int key)
        {
            var image = Current;
            if ((uint)key >= image.Descriptor.Keys) throw new ArgumentOutOfRangeException(nameof(key));
            return image.Key(key);
        }

        internal IndexHit Hit(int row)
        {
            var image = Current;
            if ((uint)row >= image.Descriptor.Keys + image.Descriptor.Extras)
                throw new ArgumentOutOfRangeException(nameof(row));
            return new(image.PackForRow(row), image.Frame(row));
        }

        internal Matches Find(Hash256 id, ref int next, ref int extra, bool consecutive)
        {
            var image = Current;
            if ((uint)next > image.Descriptor.Keys) throw new ArgumentOutOfRangeException(nameof(next));
            if ((uint)extra > image.Descriptor.Extras) throw new ArgumentOutOfRangeException(nameof(extra));
            return image.Find(id, ref next, ref extra, consecutive);
        }

        internal void VisitBefore(ChunkObjectKey? stop, ref int next, ref int extra,
            Action<IndexHit> emit, CancellationToken ct)
        {
            var image = Current;
            var d = image.Descriptor;
            if ((uint)next > d.Keys || (uint)extra > d.Extras) throw new InvalidDataException("Invalid merge cursor.");
            while (next < d.Keys && (!stop.HasValue || IndexOrder.Compare(image.Key(next), stop.Value) < 0))
            {
                ct.ThrowIfCancellationRequested();
                int key = next++;
                emit(Hit(key));
                while (extra < d.Extras && image.Parent(extra) == key)
                {
                    ct.ThrowIfCancellationRequested();
                    emit(Hit(d.Keys + extra++));
                }
            }
        }

        internal void Load(Stream source, SegmentDescriptor expected, IndexLimits limits, CancellationToken ct,
            GlobalIndex.VerifiedSuffix prior = default, int fromEnd = 0)
        {
            var buffer = _current?._image.Length >= expected.Bytes ? _current._image : null;
            _current = null;
            _current = ReadPinned(source, expected, limits, buffer, order, ct, prior.At(fromEnd, limits));
        }
    }

    internal static IndexSegment OpenPinned(Stream source, SegmentDescriptor expected, IndexLimits limits,
        CancellationToken ct) => ReadPinned(source, expected, limits, null, null, ct);

    private static IndexSegment ReadPinned(Stream source, SegmentDescriptor expected, IndexLimits limits,
        byte[]? buffer, OrderScratch? order, CancellationToken ct, SegmentDescriptor? previouslyValidated = null)
    {
        if (source.Length != expected.Bytes)
            throw new InvalidDataException("Segment length disagrees with catalog.");
        var segment = Read(source, expected.Id, expected, limits, buffer, order, ct, previouslyValidated);
        if (segment.Descriptor != expected)
            throw new InvalidDataException("Segment disagrees with catalog bounds or dimensions.");
        return segment;
    }

    internal static IndexSegment Open(Stream source, SegmentId expected, IndexLimits limits,
        CancellationToken ct = default) => Read(source, expected, null, limits, null, null, ct);

    private static IndexSegment Read(Stream source, SegmentId expected, SegmentDescriptor? slot,
        IndexLimits limits, byte[]? buffer, OrderScratch? order, CancellationToken ct,
        SegmentDescriptor? previouslyValidated = null)
    {
        var metrics = limits.ReadMetrics;
        long start = metrics == null ? 0 : Stopwatch.GetTimestamp();
        limits.Validate();
        Span<byte> h = stackalloc byte[Header];
        ReadHeader(source, h, limits.MaxSegmentBytes, ct);
        CheckHeader(h, SegmentMagic);
        var suite = Suite(ReadUInt16LittleEndian(h[12..]));
        if (ReadUInt16LittleEndian(h[14..]) != 0 || h[28..].ContainsAnyExcept((byte)0))
            throw new NotSupportedException("Unsupported segment flags or reserved fields.");
        int n = Count(h[16..]), c = Count(h[20..]), p = Count(h[24..]);
        limits.CheckSegment(n, c, p);
        // File length can change after the first check. Enforce the layer's
        // admitted geometry before allocating or overwriting its image.
        if (slot is { } d && (d.Suite != suite || d.Keys != n || d.Extras != c || d.Packs != p))
            throw new InvalidDataException("Segment header disagrees with catalog.");
        int length = checked((int)SegmentBytes(n, c, p));
        byte[] image = ReadBody(source, h, length, expected.Value, buffer, ct, metrics);
        if (metrics != null)
        {
            long now = Stopwatch.GetTimestamp();
            metrics.ReadTicks += now - start;
            start = now;
        }
        var segment = new IndexSegment(image, suite, n, c, p, length);
        // The entire new private image, including its footer, has already
        // matched the pinned digest. Never reuse a result for a different
        // descriptor, even if the caller supplied matching dimensions.
        if (previouslyValidated == segment.Descriptor) return segment;
        segment.Validate(limits, order, ct);
        if (metrics != null)
        {
            metrics.StructureTicks += Stopwatch.GetTimestamp() - start;
            metrics.ParsedBytes += length;
        }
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
        var layout = Allocate(suite, keys, extras, ids.Length);
        var image = layout._image;
        for (int i = 0; i < ids.Length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            if (!descriptors.TryGetValue(ids[i], out var pack) || pack.PackId != ids[i] || pack.HashSuite != suite)
                throw new InvalidDataException("Missing or conflicting pack descriptor.");
            limits.CheckPack(pack);
            PackRow(image.AsSpan(layout._table + PackBytes * i), pack);
            numbers[ids[i]] = i;
        }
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
        return layout.Finish(limits, ct);
    }

    private static IndexSegment Allocate(HashSuiteId suite, int keys, int extras, int packs)
    {
        byte[] image = new byte[checked((int)SegmentBytes(keys, extras, packs))];
        Prefix(image, SegmentMagic);
        WriteUInt16LittleEndian(image.AsSpan(12), PackLayout.SuiteCode(suite));
        WriteInt32LittleEndian(image.AsSpan(16), keys);
        WriteInt32LittleEndian(image.AsSpan(20), extras);
        WriteInt32LittleEndian(image.AsSpan(24), packs);
        return new(image, suite, keys, extras, packs, image.Length);
    }

    // The unpublished layout has no key bounds or digest until every column is filled.
    private IndexSegment Finish(IndexLimits limits, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        Seal(_image.AsSpan(0, _length));
        var d = Descriptor;
        var segment = new IndexSegment(_image, d.Suite, d.Keys, d.Extras, d.Packs, _length);
        segment.Validate(limits, null, ct);
        return segment;
    }

    // Split a verified image without materializing another set of wide location
    // records. Each key and all its copies stay together, even above the goal.
    internal void Partition(int target, IndexLimits limits, Action<IndexSegment> emit, CancellationToken ct)
    {
        var d = Descriptor;
        var map = new int[d.Packs];
        var used = new List<int>();
        int start = 0, startExtra = 0, extra = 0;
        for (int key = 0; key < d.Keys; ++key)
        {
            if ((key & 4095) == 0) ct.ThrowIfCancellationRequested();
            int end = extra;
            while (end < d.Extras && Parent(end) == key) ++end;
            var group = new Matches(key, d.Keys + extra, 1 + end - extra);
            // Pack ordinals within a validated key are strictly increasing.
            int packs = used.Count;
            for (int i = 0; i < group.Count; ++i)
                if (map[PackNumber(group.Row(i))] == 0) ++packs;
            if (key > start && SegmentBytes(key + 1 - start, end - startExtra, packs) > target)
            {
                Flush(key);
                start = key;
                startExtra = extra;
            }
            for (int i = 0; i < group.Count; ++i)
            {
                int pack = PackNumber(group.Row(i));
                if (map[pack] != 0) continue;
                map[pack] = 1;
                used.Add(pack);
            }
            extra = end;
        }
        Flush(d.Keys);

        void Flush(int end)
        {
            ct.ThrowIfCancellationRequested();
            int keys = end - start, copies = extra - startExtra;
            limits.CheckSegment(keys, copies, used.Count);
            var child = Allocate(d.Suite, keys, copies, used.Count);
            var image = child._image;
            _image.AsSpan(Header + 32 * start, 32 * keys).CopyTo(image.AsSpan(Header));
            for (int i = 0; i < copies; ++i)
                WriteInt32LittleEndian(image.AsSpan(child._parents + 4 * i), Parent(startExtra + i) - start);

            used.Sort();
            for (int i = 0; i < used.Count; ++i)
            {
                int pack = used[i];
                map[pack] = i;
                _image.AsSpan(_table + PackBytes * pack, PackBytes).CopyTo(image.AsSpan(child._table + PackBytes * i));
            }
            for (int i = 0; i < keys + copies; ++i)
            {
                if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
                int row = i < keys ? start + i : d.Keys + startExtra + i - keys;
                WriteInt32LittleEndian(image.AsSpan(child._packs + 4 * i), map[PackNumber(row)]);
            }
            Copy(_frames, child._frames, 4);
            Copy(_offsets, child._offsets, 8);
            Copy(_raw, child._raw, 4);
            Copy(_stored, child._stored, 4);
            Copy(_crc, child._crc, 4);
            Copy(_encodings, child._encodings, 2);
            emit(child.Finish(limits, ct));
            foreach (int pack in used) map[pack] = 0;
            used.Clear();

            void Copy(int source, int destination, int width)
            {
                _image.AsSpan(source + start * width, keys * width).CopyTo(image.AsSpan(destination));
                _image.AsSpan(source + (d.Keys + startExtra) * width, copies * width)
                    .CopyTo(image.AsSpan(destination + keys * width));
            }
        }
    }

    internal void WriteTo(Stream output) => output.Write(_image.AsSpan(0, _length));

    private void Validate(IndexLimits limits, OrderScratch? order, CancellationToken ct)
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
        int maxFrames = 0;
        for (int p = 0; p < d.Packs; ++p)
        {
            if ((p & 4095) == 0) ct.ThrowIfCancellationRequested();
            var pack = PackAt(p);
            limits.CheckPack(pack);
            maxFrames = Math.Max(maxFrames, pack.FrameCount);
            int start = _table + PackBytes * p;
            if (p > 0 && _image.AsSpan(start - PackBytes, 32).SequenceCompareTo(_image.AsSpan(start, 32)) >= 0)
                throw new InvalidDataException("Pack table is not strictly ordered.");
        }
        ValidateFrames(limits.Pack, maxFrames, order, ct);
    }

    // Sort only two numeric arrays. Ordinals in a segment can be sparse
    // when other frames of this pack live in disjoint key ranges.
    private void ValidateFrames(PackLimits limits, int maxFrames, OrderScratch? order, CancellationToken ct)
    {
        int length = Descriptor.Keys + Descriptor.Extras;
        ReadOnlySpan<int> rows = default;
        ulong previous = 0;
        for (int i = 0; i < length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            ulong key = PhysicalKey(i);
            if (i != 0 && previous >= key)
            {
                rows = PhysicalOrder(length, maxFrames, order ?? new OrderScratch(), ct);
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
            int row = rows.IsEmpty ? i : rows[i], pack = PackNumber(row), ordinal = FrameNumber(row);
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

    private ReadOnlySpan<int> PhysicalOrder(int length, int maxFrames, OrderScratch order, CancellationToken ct)
    {
        // Count both ordinals together when the histograms fit 32 KiB and
        // their combined length is no larger than the number of rows.
        int packs = Descriptor.Packs;
        if (maxFrames <= Math.Min(8192, length) - packs)
        {
            var work = order.Acquire(2 * length + maxFrames + packs);
            var frames = work.Slice(2 * length, maxFrames);
            var groups = work[^packs..];
            frames.Clear();
            groups.Clear();
            for (int i = 0; i < length; ++i)
            {
                if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
                int pack = PackNumber(i), frame = FrameNumber(i);
                if ((uint)pack >= packs || (uint)frame >= maxFrames)
                    throw new InvalidDataException("Invalid pack or frame ordinal.");
                ++frames[frame];
                ++groups[pack];
            }
            PrefixSums(frames);
            PrefixSums(groups);
            var byFrame = work.Slice(length, length);
            var sorted = work[..length];
            for (int i = 0; i < length; ++i)
            {
                if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
                byFrame[frames[FrameNumber(i)]++] = i;
            }
            for (int i = 0; i < length; ++i)
            {
                if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
                int row = byFrame[i];
                sorted[groups[PackNumber(row)]++] = row;
            }
            // ValidateFrames still checks every pack-specific bound and
            // physical extent, including duplicate (pack, frame) pairs.
            return sorted;
        }

        // The columns are already little endian. Stable least-significant-byte
        // passes over frame, then pack, produce exactly (pack, frame) order.
        // Validate every ordinal, including the tail after the first inversion.
        var permutation = order.Acquire(2 * length);
        var rows = permutation[..length];
        var scratch = permutation[length..];
        ulong first = PhysicalKey(0), varying = 0;
        for (int i = 0; i < length; ++i)
        {
            if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
            varying |= first ^ PhysicalKey(i);
            rows[i] = i;
        }
        Span<int> buckets = stackalloc int[256];
        for (int pass = 0; pass < 8; ++pass, varying >>= 8)
        {
            if ((varying & 255) == 0) continue;
            int column = (pass < 4 ? _frames : _packs) + (pass & 3);
            buckets.Clear();
            for (int i = 0; i < length; ++i)
            {
                if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
                ++buckets[_image[column + 4 * i]];
            }
            PrefixSums(buckets);
            for (int i = 0; i < length; ++i)
            {
                if ((i & 4095) == 0) ct.ThrowIfCancellationRequested();
                int row = rows[i];
                scratch[buckets[_image[column + 4 * row]]++] = row;
            }
            var prior = rows;
            rows = scratch;
            scratch = prior;
        }
        return rows;
    }

    private static void PrefixSums(Span<int> counts)
    {
        int next = 0;
        for (int i = 0; i < counts.Length; ++i)
        {
            int count = counts[i];
            counts[i] = next;
            next += count;
        }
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
