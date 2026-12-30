using ChunkShift.Primitives;

namespace ChunkShift.Repository.LocalityLab;

internal enum PhysicalEncodingKind : ushort
{
    Raw = 0,
    ZstdPerChunk = 1,
    ZstdBoundedGroup = 2,
    ZstdDictionaryChunk = 3,
}

internal enum PlacementPolicyKind
{
    StrictDedupA,
    IngestWindowB,
    RepackOnlyC,
    BoundedHybridD,
}

internal enum PlannerStrategyKind
{
    GreedyCostAware,
    StrictPrimaryOnly,
    FirstLocation,
    SmallestPackOrdinal,
}

/// <summary>
/// Compact value-type physical location record aligned with provisional P0 pack
/// geometry and #138 encoding attributes. Contains zero heap references.
/// </summary>
internal readonly record struct PhysicalLocation(
    int PackOrdinal,
    int FrameOrdinal,
    long PhysicalOffset,
    long RawLength,
    long StoredLength,
    PhysicalEncodingKind Encoding,
    int GroupId,
    long GroupStoredLength,
    long GroupDecodedLength,
    int DictionaryId,
    long DictionaryStoredLength,
    uint PhysicalChecksum)
{
    /// <summary>
    /// Minimum physical bytes that must be fetched to decode this location independently.
    /// For bounded groups, the entire group must be fetched unless shared with another
    /// chunk in the same group during a single reconstruction.
    /// </summary>
    internal long UnitFetchBytes => Encoding == PhysicalEncodingKind.ZstdBoundedGroup && GroupStoredLength > 0
        ? GroupStoredLength
        : StoredLength;

    /// <summary>
    /// Minimum logical bytes decoded when reading this location independently.
    /// </summary>
    internal long UnitDecodedBytes => Encoding == PhysicalEncodingKind.ZstdBoundedGroup && GroupDecodedLength > 0
        ? GroupDecodedLength
        : RawLength;
}

internal readonly record struct ManifestEntry(
    ChunkObjectKey Key,
    long LogicalIndex,
    long LogicalOffset,
    int Length);

internal sealed record LogicalVersionManifest(
    string WorkloadId,
    int VersionIndex,
    HashSuiteId HashSuite,
    long LogicalBytes,
    Hash256 FileDigest,
    ManifestEntry[] Entries);

/// <summary>
/// Runtime/maintenance placement configuration. Explicitly NOT persisted wire semantics.
/// </summary>
internal sealed record PlacementBudget(
    long PackTargetBytes,
    long MaxExtraPhysicalBytes,
    double MaxExtraPhysicalRatio,
    int MaxAlternateCopiesPerChunk,
    double GuardrailEnterChunksPerRange,
    double GuardrailExitChunksPerRange,
    int GuardrailWindowVersions,
    long CoalescingGapBudgetBytes,
    int IngestBridgeMaxRunChunks,
    int RepackIntervalVersions,
    double RepackHotVersionFragmentationThreshold)
{
    internal static PlacementBudget DefaultLab(long packTargetBytes = 1024 * 1024) => new(
        PackTargetBytes: packTargetBytes,
        MaxExtraPhysicalBytes: long.MaxValue,
        MaxExtraPhysicalRatio: 0.10,
        MaxAlternateCopiesPerChunk: 1,
        GuardrailEnterChunksPerRange: 6.0,
        GuardrailExitChunksPerRange: 10.0,
        GuardrailWindowVersions: 3,
        CoalescingGapBudgetBytes: 64 * 1024,
        IngestBridgeMaxRunChunks: 8,
        RepackIntervalVersions: 4,
        RepackHotVersionFragmentationThreshold: 8.0);
}

/// <summary>
/// Explicitly parameterized remote provider assumptions for projected latency/request cost.
/// Never conflated with real network measurements.
/// </summary>
internal sealed record RemoteCostProfile(
    string ProfileId,
    string Description,
    double RequestTtfbMs,
    double BandwidthMBps,
    double CostPer1kGetRequestsUsd,
    int MaxConcurrentRequests)
{
    internal static readonly RemoteCostProfile[] StandardProfiles =
    [
        new(
            "wan-object-store",
            "WAN S3/R2/GCS-class object store (45 ms TTFB, 100 MB/s, $0.0004/1k GET, concurrency 8)",
            RequestTtfbMs: 45.0,
            BandwidthMBps: 100.0,
            CostPer1kGetRequestsUsd: 0.0004,
            MaxConcurrentRequests: 8),
        new(
            "regional-cloud-store",
            "Same-region cloud object store (12 ms TTFB, 500 MB/s, $0.0004/1k GET, concurrency 16)",
            RequestTtfbMs: 12.0,
            BandwidthMBps: 500.0,
            CostPer1kGetRequestsUsd: 0.0004,
            MaxConcurrentRequests: 16),
        new(
            "high-latency-edge",
            "High-latency edge/consumer WAN (120 ms TTFB, 25 MB/s, $0.0004/1k GET, concurrency 4)",
            RequestTtfbMs: 120.0,
            BandwidthMBps: 25.0,
            CostPer1kGetRequestsUsd: 0.0004,
            MaxConcurrentRequests: 4),
    ];
}

/// <summary>
/// Parameterized decoder/encoding cost weights aligned with #138 A2.4b/A2.4c/A2.4d.
/// Used by the greedy planner to balance StoredLength, read amplification, and decode CPU.
/// </summary>
internal sealed record EncodingCostParameters(
    double RequestFixedCostBytesEquivalent,
    double RawDecodeCostMultiplier,
    double ZstdPerChunkDecodeCostMultiplier,
    double ZstdBoundedGroupDecodeCostMultiplier,
    double ZstdDictionaryDecodeCostMultiplier,
    double CoalescingWastePenaltyMultiplier)
{
    internal static EncodingCostParameters Default => new(
        // Equivalent byte penalty per remote range request (~256 KiB at 45 ms / 100 MB/s / concurrency 8).
        RequestFixedCostBytesEquivalent: 256.0 * 1024.0,
        RawDecodeCostMultiplier: 1.00,
        // Reflects A2.4b attribution: zstd unwrap ~52-58% of warmed random read vs raw.
        ZstdPerChunkDecodeCostMultiplier: 1.35,
        ZstdBoundedGroupDecodeCostMultiplier: 1.45,
        ZstdDictionaryDecodeCostMultiplier: 1.40,
        CoalescingWastePenaltyMultiplier: 1.10);
}
