using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Indexes;

internal readonly record struct SegmentId(Hash256 Value);
internal readonly record struct CatalogId(Hash256 Value);

internal readonly record struct SegmentDescriptor(SegmentId Id, HashSuiteId Suite, Hash256 First, Hash256 Last,
    int Keys, int Extras, int Packs)
{
    internal long Bytes => IndexWire.SegmentBytes(Keys, Extras, Packs);
}

internal readonly record struct SegmentSlot(int Level, SegmentDescriptor Segment);
internal readonly record struct IndexSource(string Path, PackDescriptor? Expected = null);
internal sealed class IndexLimitException(string message) : InvalidOperationException(message);

// Optional, single-writer diagnostics. Nothing in admission depends on these counters.
internal sealed class IndexReadMetrics
{
    internal long OpenTicks, ReadTicks, HashTicks, StructureTicks;
    internal long ImageBytes, ParsedBytes;
}

/// <summary>Local policy. None of these ceilings is a format constant.</summary>
internal sealed record IndexLimits
{
    internal IndexReadMetrics? ReadMetrics { get; init; }
    // Optional writer goal for stable ranges. Never an admission limit.
    internal int? StableTargetBytes { get; init; }
    internal int MaxSegmentBytes { get; init; } = 64 << 20;
    internal int MaxSegmentLocations { get; init; } = 1_000_000;
    internal int MaxSegmentPacks { get; init; } = 262_144;
    internal int MaxCopiesPerKey { get; init; } = 1_024; // includes the primary
    internal int MaxSegments { get; init; } = 65_536;
    internal int MaxDeltas { get; init; } = 8;
    internal int MaxLevel { get; init; } = 8;
    internal long MaxViewBytes { get; init; } = 256L << 20;
    internal int MaxPacks { get; init; } = 262_144;
    internal long MaxLocations { get; init; } = 1_500_000_000;
    internal long MaxPhysicalBytes { get; init; } = 128L << 40;
    internal long MaxDecodedBytes { get; init; } = 128L << 40;
    internal int SortRows { get; init; } = 65_536;
    internal int MergeFanIn { get; init; } = 16;
    internal int MaxRuns { get; init; } = 65_536;
    internal long MaxTemporaryBytes { get; init; } = 256L << 30;
    internal PackLimits Pack { get; init; } = new();

    // The logical count can exceed Int32.MaxValue. Narrow only after
    // checking against the validated run capacity. Empty input never spills.
    internal IndexLimits ForSort(long locations)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(locations);
        return locations >= SortRows ? this : this with { SortRows = Math.Max(1, (int)locations) };
    }

    internal void Validate()
    {
        ArgumentNullException.ThrowIfNull(Pack);
        Pack.Validate();
        if (StableTargetBytes is <= 0 || MaxSegmentBytes < 0 || MaxSegmentBytes > Array.MaxLength ||
            MaxSegmentLocations < 1 || MaxSegmentLocations > Array.MaxLength / 34 ||
            MaxSegmentPacks < 1 || MaxSegmentPacks > Array.MaxLength / 76 ||
            MaxCopiesPerKey < 1 || MaxCopiesPerKey > Array.MaxLength / 104 ||
            MaxSegments < 0 || MaxSegments > (Array.MaxLength - 96) / 112 ||
            MaxDeltas < 0 || MaxLevel is < 1 or > ushort.MaxValue || MaxViewBytes < 0 ||
            MaxPacks < 0 || MaxPacks > Array.MaxLength || MaxLocations < 0 ||
            MaxPhysicalBytes < 0 || MaxDecodedBytes < 0 || SortRows < 1 || SortRows > Array.MaxLength / 104 ||
            MergeFanIn is < 2 or > 1024 || MaxRuns < 1 || MaxRuns > Array.MaxLength || MaxTemporaryBytes < 0)
        {
            throw new ArgumentException("Invalid GlobalIndex resource limits.");
        }
    }

    internal void CheckSegment(int keys, int extras, int packs)
    {
        long count = (long)keys + extras;
        if (keys <= 0 || extras < 0 || packs <= 0 || packs > count || count > (long)keys * packs)
            throw new InvalidDataException("Invalid segment counts.");
        if (count > MaxSegmentLocations || packs > MaxSegmentPacks || packs > MaxPacks ||
            count > (long)keys * MaxCopiesPerKey || count > (long)packs * Pack.MaxFrames ||
            count > MaxLocations || IndexWire.SegmentBytes(keys, extras, packs) > MaxSegmentBytes)
            throw new IndexLimitException("Segment exceeds its budget.");
    }

    internal void CheckPack(PackDescriptor pack)
    {
        if (pack.FrameCount <= 0 || pack.PhysicalBytes < 0) throw new InvalidDataException("Invalid pack size.");
        long payload = pack.PhysicalBytes - (PackLayout.FixedBytes + (long)pack.FrameCount * PackLayout.IndexStride);
        if (payload < 0 ||
            payload > (long)pack.FrameCount * uint.MaxValue)
            throw new InvalidDataException("Invalid pack geometry.");
        if (pack.FrameCount > Pack.MaxFrames || pack.PhysicalBytes > Pack.MaxPhysicalBytes ||
            payload > (long)pack.FrameCount * Math.Min(Pack.MaxStoredBytes, Array.MaxLength) ||
            (long)pack.FrameCount * PackLayout.IndexStride > Math.Min(Pack.MaxIndexBytes, Array.MaxLength) ||
            PackLayout.FixedBytes + (long)pack.FrameCount * (PackLayout.IndexStride + 4) > Pack.MaxMetadataBytes)
            throw new IndexLimitException("Referenced pack exceeds its budget.");
    }
}

internal static class IndexOrder
{
    internal static int Compare(Hash256 left, Hash256 right)
    {
        Span<byte> bytes = stackalloc byte[64];
        left.CopyTo(bytes);
        right.CopyTo(bytes[32..]);
        return bytes[..32].SequenceCompareTo(bytes[32..]);
    }

    internal static int Compare(ChunkObjectKey left, ChunkObjectKey right)
    {
        if (ReferenceEquals(left.HashSuite, right.HashSuite)) return Compare(left.ChunkId.Value, right.ChunkId.Value);
        int suite = PackLayout.SuiteCode(left.HashSuite).CompareTo(PackLayout.SuiteCode(right.HashSuite));
        return suite != 0 ? suite : Compare(left.ChunkId.Value, right.ChunkId.Value);
    }

    internal static int Compare(RebuiltLocation left, RebuiltLocation right)
    {
        int key = Compare(left.Frame.Key, right.Frame.Key);
        return key != 0 ? key : Compare(left.PackId.Value, right.PackId.Value);
    }

    internal static int ByRange(SegmentSlot left, SegmentSlot right)
    {
        int level = left.Level.CompareTo(right.Level);
        if (level != 0) return level;
        int suite = PackLayout.SuiteCode(left.Segment.Suite).CompareTo(PackLayout.SuiteCode(right.Segment.Suite));
        return suite != 0 ? suite : Compare(left.Segment.First, right.Segment.First);
    }
}
