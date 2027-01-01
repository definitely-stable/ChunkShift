using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Indexes.IndexWire;

namespace ChunkShift.Repository.Indexes;

/// <summary>A pinned, immutable index projection. It carries no authority to discover a root or a live pack.</summary>
internal sealed class IndexCatalog
{
    private readonly SegmentSlot[] _entries;
    private readonly byte[] _image;
    internal CatalogId Id { get; }
    internal CatalogId? Parent { get; }
    internal ReadOnlySpan<SegmentSlot> Entries => _entries;
    internal long Bytes => _image.Length;
    internal long Locations { get; }

    private IndexCatalog(SegmentSlot[] entries, CatalogId? parent, byte[] image, IndexLimits limits)
    {
        Parent = parent;
        _image = image;
        Id = new(Hash(image.AsSpan(^Footer)));
        _entries = entries;
        var seen = new HashSet<SegmentId>();
        int deltas = 0;
        for (int i = 0; i < entries.Length; i++)
        {
            var slot = entries[i];
            var d = slot.Segment;
            limits.CheckSegment(d.Keys, d.Extras, d.Packs);
            if (slot.Level < 0 || slot.Level > limits.MaxLevel ||
                slot.Level == 0 && ++deltas > limits.MaxDeltas)
                throw new IndexLimitException("Catalog exceeds level or delta limit.");
            int order = IndexOrder.Compare(d.First, d.Last);
            if (!seen.Add(d.Id) || (d.Keys == 1 ? order != 0 : order >= 0))
                throw new InvalidDataException("Repeated segment or invalid key range.");
            if (i != 0)
            {
                var prev = entries[i - 1];
                if (prev.Level > slot.Level || slot.Level > 0 && prev.Level == slot.Level &&
                    (IndexOrder.ByRange(prev, slot) >= 0 || prev.Segment.Suite == d.Suite &&
                     IndexOrder.Compare(prev.Segment.Last, d.First) >= 0))
                    throw new InvalidDataException("Noncanonical or overlapping stable ranges.");
            }
            Locations += (long)d.Keys + d.Extras;
            if (Locations > limits.MaxLocations) throw new IndexLimitException("Catalog location budget exceeded.");
        }
    }

    internal static IndexCatalog Create(ReadOnlySpan<SegmentSlot> entries, CatalogId? parent, IndexLimits limits)
    {
        limits.Validate();
        if (entries.Length > limits.MaxSegments) throw new IndexLimitException("Too many catalog entries.");
        byte[] image = new byte[checked(Header + SlotBytes * entries.Length + Footer)];
        Prefix(image, CatalogMagic);
        if (parent is { } p)
        {
            WriteUInt16LittleEndian(image.AsSpan(12), 1);
            p.Value.CopyTo(image.AsSpan(32));
        }
        WriteInt32LittleEndian(image.AsSpan(16), entries.Length);
        var copy = entries.ToArray();
        for (int i = 0; i < copy.Length; i++)
        {
            var entry = copy[i];
            var d = entry.Segment;
            var row = image.AsSpan(Header + i * SlotBytes, SlotBytes);
            if ((uint)entry.Level > ushort.MaxValue) throw new IndexLimitException("Level cannot fit on disk.");
            WriteUInt16LittleEndian(row, (ushort)entry.Level);
            WriteUInt16LittleEndian(row[2..], PackLayout.SuiteCode(d.Suite));
            WriteInt32LittleEndian(row[4..], d.Keys);
            WriteInt32LittleEndian(row[8..], d.Extras);
            WriteInt32LittleEndian(row[12..], d.Packs);
            d.First.CopyTo(row[16..]);
            d.Last.CopyTo(row[48..]);
            d.Id.Value.CopyTo(row[80..]);
        }
        Seal(image);
        return new(copy, parent, image, limits);
    }

    internal static IndexCatalog Open(Stream source, CatalogId expected, IndexLimits limits, CancellationToken ct = default)
    {
        limits.Validate();
        Span<byte> h = stackalloc byte[Header];
        ReadHeader(source, h, Header + Footer + (long)SlotBytes * limits.MaxSegments, ct);
        CheckHeader(h, CatalogMagic);
        int flags = ReadUInt16LittleEndian(h[12..]);
        if (flags > 1 || ReadUInt16LittleEndian(h[14..]) != 0 || h[20..32].ContainsAnyExcept((byte)0))
            throw new NotSupportedException("Unsupported catalog flags or reserved fields.");
        if (flags == 0 && h[32..].ContainsAnyExcept((byte)0))
            throw new InvalidDataException("Unexpected parent digest.");
        CatalogId? parent = flags == 1 ? new CatalogId(Hash(h[32..])) : null;
        int n = Count(h[16..]);
        if (n > limits.MaxSegments) throw new IndexLimitException("Too many catalog entries.");
        var image = ReadBody(source, h, Header + Footer + (long)SlotBytes * n, expected.Value, null, ct);
        var entries = new SegmentSlot[n];
        for (int i = 0; i < n; ++i)
        {
            ct.ThrowIfCancellationRequested();
            var row = image.AsSpan(Header + SlotBytes * i, SlotBytes);
            entries[i] = new(ReadUInt16LittleEndian(row),
                new(new(Hash(row[80..])), Suite(ReadUInt16LittleEndian(row[2..])), Hash(row[16..]), Hash(row[48..]),
                    Count(row[4..]), Count(row[8..]), Count(row[12..])));
        }
        return new(entries, parent, image, limits);
    }

    internal void WriteTo(Stream output) => output.Write(_image);
}
