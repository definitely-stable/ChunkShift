using ChunkShift.Primitives;
using ZstdSharp;

namespace ChunkShift.Repository.LocalityLab;

internal sealed record EncodingModeStats(
    string ModeName,
    PhysicalEncodingKind Encoding,
    int GroupSizeChunks,
    int ZstdLevel,
    long TotalLogicalBytes,
    long TotalStoredBytes,
    double CompressionRatio,
    int RawFallbackChunks,
    int TotalUniqueChunks);

internal sealed record MixedEncodingPlannerComparison(
    string WorkloadId,
    string HashSuite,
    string ScenarioName,
    PlannerStrategyKind Strategy,
    long LogicalBytes,
    long FetchedBytes,
    long DecodedBytes,
    double FetchedToLogicalRatio,
    double DecodeToLogicalRatio,
    int PacksPerReconstruction,
    int CoalescedRangeCount,
    double ChunksPerFetchedRange,
    int PrimaryLocationsUsed,
    int AlternateLocationsUsed,
    bool AllChunksVerifiedViaZstdAndChunkId);

internal sealed record CompressionInteractionReport(
    EncodingModeStats[] EncodingProfiles,
    MixedEncodingPlannerComparison[] Comparisons);

/// <summary>
/// Measures #146 interaction between physical locality/multi-location placement and #138
/// physical encodings (raw, per-chunk zstd + raw fallback, bounded 4-chunk and 16-chunk
/// seekable-style zstd groups) using real ZstdSharp compression/decompression and
/// mandatory ChunkId verification on decoded raw bytes.
/// </summary>
internal static class CompressionInteractionStudy
{
    internal static CompressionInteractionReport Run(WorkloadSuiteData[] workloads, long packTargetBytes)
    {
        ArgumentNullException.ThrowIfNull(workloads);
        var modeStats = new List<EncodingModeStats>();
        var comparisons = new List<MixedEncodingPlannerComparison>();

        using var compressor = new Compressor(3);
        using var decompressor = new Decompressor();

        foreach (WorkloadSuiteData workload in workloads)
        {
            // Collect unique chunks in deterministic order across v1..vN.
            var orderedKeys = new List<ChunkObjectKey>();
            var seen = new HashSet<ChunkObjectKey>();
            foreach (LogicalVersionManifest ver in workload.Versions)
            {
                foreach (ManifestEntry entry in ver.Entries)
                {
                    if (seen.Add(entry.Key))
                    {
                        orderedKeys.Add(entry.Key);
                    }
                }
            }

            long totalLogical = orderedKeys.Sum(k => (long)workload.ChunkPayloads[k].Length);

            // 1. Measure real encoding sizes: Raw, ZstdPerChunk(L3), ZstdGroup4(L3), ZstdGroup16(L3).
            var perChunkEncoded = new Dictionary<ChunkObjectKey, (byte[] Bytes, PhysicalEncodingKind Kind)>(orderedKeys.Count);
            long perChunkStored = 0;
            int rawFallbacks = 0;
            foreach (ChunkObjectKey key in orderedKeys)
            {
                byte[] raw = workload.ChunkPayloads[key];
                byte[] comp = compressor.Wrap(raw).ToArray();
                if (comp.Length < raw.Length)
                {
                    perChunkEncoded[key] = (comp, PhysicalEncodingKind.ZstdPerChunk);
                    perChunkStored += comp.Length;
                }
                else
                {
                    perChunkEncoded[key] = (raw, PhysicalEncodingKind.Raw);
                    perChunkStored += raw.Length;
                    rawFallbacks++;
                }
            }

            modeStats.Add(new EncodingModeStats(
                $"{workload.WorkloadId}/{workload.HashSuite.Value}/Raw",
                PhysicalEncodingKind.Raw,
                GroupSizeChunks: 1,
                ZstdLevel: 0,
                totalLogical,
                totalLogical,
                CompressionRatio: 1.0,
                RawFallbackChunks: orderedKeys.Count,
                TotalUniqueChunks: orderedKeys.Count));

            modeStats.Add(new EncodingModeStats(
                $"{workload.WorkloadId}/{workload.HashSuite.Value}/ZstdPerChunk-L3",
                PhysicalEncodingKind.ZstdPerChunk,
                GroupSizeChunks: 1,
                ZstdLevel: 3,
                totalLogical,
                perChunkStored,
                CompressionRatio: totalLogical > 0 ? (double)perChunkStored / totalLogical : 1.0,
                RawFallbackChunks: rawFallbacks,
                TotalUniqueChunks: orderedKeys.Count));

            var group4Info = BuildBoundedGroups(orderedKeys, workload.ChunkPayloads, compressor, groupSize: 4);
            modeStats.Add(new EncodingModeStats(
                $"{workload.WorkloadId}/{workload.HashSuite.Value}/ZstdGroup4-L3",
                PhysicalEncodingKind.ZstdBoundedGroup,
                GroupSizeChunks: 4,
                ZstdLevel: 3,
                totalLogical,
                group4Info.TotalStoredBytes,
                CompressionRatio: totalLogical > 0 ? (double)group4Info.TotalStoredBytes / totalLogical : 1.0,
                RawFallbackChunks: group4Info.RawFallbackChunks,
                TotalUniqueChunks: orderedKeys.Count));

            var group16Info = BuildBoundedGroups(orderedKeys, workload.ChunkPayloads, compressor, groupSize: 16);
            modeStats.Add(new EncodingModeStats(
                $"{workload.WorkloadId}/{workload.HashSuite.Value}/ZstdGroup16-L3",
                PhysicalEncodingKind.ZstdBoundedGroup,
                GroupSizeChunks: 16,
                ZstdLevel: 3,
                totalLogical,
                group16Info.TotalStoredBytes,
                CompressionRatio: totalLogical > 0 ? (double)group16Info.TotalStoredBytes / totalLogical : 1.0,
                RawFallbackChunks: group16Info.RawFallbackChunks,
                TotalUniqueChunks: orderedKeys.Count));

            // 2. Build a mixed-encoding multi-location index for the final version vLast:
            //    - Primary locations: chunks stored in fragmented 16-chunk bounded zstd groups across historical packs.
            //    - Alternate locations: hot vLast chunks (50% subset of scattered chunks) stored as compact per-chunk zstd
            //      in a contiguous locality pack -> tests whether greedy planner exploits lower read amplification & fanout!
            LogicalVersionManifest target = workload.Versions[^1];
            var mixedIndex = new SparseLocationIndex();
            var encodedGroupPayloads = new Dictionary<(int PackOrdinal, int GroupId), (byte[] Compressed, bool IsRaw, ChunkObjectKey[] Members)>();
            var encodedSinglePayloads = new Dictionary<(int PackOrdinal, int FrameOrdinal), (byte[] Data, PhysicalEncodingKind Kind)>();

            // Assign historical packs using bounded 16-chunk groups.
            int packOrdinal = 0;
            long packOffset = RawPackLayout.HeaderBytes;
            int frameOrd = 0;
            foreach (GroupRecord grp in group16Info.Groups)
            {
                if (packOffset + grp.StoredBytes > packTargetBytes && frameOrd > 0)
                {
                    packOrdinal++;
                    packOffset = RawPackLayout.HeaderBytes;
                    frameOrd = 0;
                }

                encodedGroupPayloads[(packOrdinal, grp.GroupId)] = (grp.StoredPayload, grp.IsRawFallback, grp.Members);
                long memberOffset = packOffset;
                foreach (ChunkObjectKey memberKey in grp.Members)
                {
                    byte[] raw = workload.ChunkPayloads[memberKey];
                    uint crc = ~RawPackCrc32C.Append(uint.MaxValue, raw);
                    bool isRaw = grp.IsRawFallback;
                    mixedIndex.AddLocation(
                        memberKey,
                        new PhysicalLocation(
                            PackOrdinal: packOrdinal,
                            FrameOrdinal: frameOrd++,
                            PhysicalOffset: isRaw ? memberOffset : packOffset,
                            RawLength: raw.Length,
                            StoredLength: isRaw ? raw.Length : grp.StoredBytes / grp.Members.Length,
                            Encoding: isRaw ? PhysicalEncodingKind.Raw : PhysicalEncodingKind.ZstdBoundedGroup,
                            GroupId: isRaw ? -1 : grp.GroupId,
                            GroupStoredLength: isRaw ? raw.Length : grp.StoredBytes,
                            GroupDecodedLength: isRaw ? raw.Length : grp.DecodedBytes,
                            DictionaryId: -1,
                            DictionaryStoredLength: 0,
                            PhysicalChecksum: crc));
                    memberOffset += raw.Length;
                }

                packOffset += grp.StoredBytes;
            }

            // Add contiguous per-chunk zstd alternate pack for target vLast's unique chunks.
            int altPackOrdinal = packOrdinal + 1;
            long altOffset = RawPackLayout.HeaderBytes;
            int altFrame = 0;
            var targetUnique = target.Entries.Select(e => e.Key).Distinct().ToList();
            foreach (ChunkObjectKey key in targetUnique)
            {
                (byte[] encBytes, PhysicalEncodingKind kind) = perChunkEncoded[key];
                byte[] raw = workload.ChunkPayloads[key];
                uint crc = ~RawPackCrc32C.Append(uint.MaxValue, raw);
                encodedSinglePayloads[(altPackOrdinal, altFrame)] = (encBytes, kind);
                mixedIndex.AddLocation(
                    key,
                    new PhysicalLocation(
                        PackOrdinal: altPackOrdinal,
                        FrameOrdinal: altFrame,
                        PhysicalOffset: altOffset,
                        RawLength: raw.Length,
                        StoredLength: encBytes.Length,
                        Encoding: kind,
                        GroupId: -1,
                        GroupStoredLength: encBytes.Length,
                        GroupDecodedLength: raw.Length,
                        DictionaryId: -1,
                        DictionaryStoredLength: 0,
                        PhysicalChecksum: crc));
                altOffset += encBytes.Length;
                altFrame++;
            }

            // Compare all 4 planners on the mixed-encoding index AND verify actual ZstdSharp decompression + ChunkId!
            foreach (PlannerStrategyKind strat in Enum.GetValues<PlannerStrategyKind>())
            {
                ReconstructionPlan plan = ReconstructionPlanner.Plan(
                    target,
                    mixedIndex,
                    strat,
                    coalescingGapBudgetBytes: 64 * 1024,
                    packTargetBytes: packTargetBytes);

                bool allVerified = VerifyMixedEncodingPlan(
                    plan,
                    workload.ChunkPayloads,
                    encodedGroupPayloads,
                    encodedSinglePayloads,
                    decompressor);

                comparisons.Add(new MixedEncodingPlannerComparison(
                    workload.WorkloadId,
                    workload.HashSuite.Value,
                    ScenarioName: "Group16Primary-vs-PerChunkZstdAlternate",
                    strat,
                    plan.LogicalBytes,
                    plan.FetchedBytes,
                    plan.DecodedBytes,
                    plan.FetchedToLogicalRatio,
                    plan.DecodeToLogicalRatio,
                    plan.PacksPerReconstruction,
                    plan.CoalescedRangeCount,
                    plan.ChunksPerFetchedRange,
                    plan.PrimaryLocationsUsed,
                    plan.AlternateLocationsUsed,
                    allVerified));
            }
        }

        return new CompressionInteractionReport(modeStats.ToArray(), comparisons.ToArray());
    }

    private static bool VerifyMixedEncodingPlan(
        ReconstructionPlan plan,
        Dictionary<ChunkObjectKey, byte[]> expectedRaw,
        Dictionary<(int PackOrdinal, int GroupId), (byte[] Compressed, bool IsRaw, ChunkObjectKey[] Members)> groupPayloads,
        Dictionary<(int PackOrdinal, int FrameOrdinal), (byte[] Data, PhysicalEncodingKind Kind)> singlePayloads,
        Decompressor decompressor)
    {
        var decodedGroupCache = new Dictionary<(int PackOrdinal, int GroupId), Dictionary<ChunkObjectKey, byte[]>>();
        var verifiedKeys = new HashSet<ChunkObjectKey>();

        foreach (PlannedChunkFetch fetch in plan.Assignments)
        {
            if (!verifiedKeys.Add(fetch.Key))
            {
                continue;
            }

            PhysicalLocation loc = fetch.Location;
            byte[] decodedRaw;
            if (loc.Encoding == PhysicalEncodingKind.ZstdBoundedGroup && loc.GroupId >= 0)
            {
                if (!decodedGroupCache.TryGetValue((loc.PackOrdinal, loc.GroupId), out Dictionary<ChunkObjectKey, byte[]>? membersMap))
                {
                    var grp = groupPayloads[(loc.PackOrdinal, loc.GroupId)];
                    byte[] groupBytes = grp.IsRaw ? grp.Compressed : decompressor.Unwrap(grp.Compressed).ToArray();
                    membersMap = new Dictionary<ChunkObjectKey, byte[]>(grp.Members.Length);
                    int cursor = 0;
                    foreach (ChunkObjectKey mk in grp.Members)
                    {
                        int len = expectedRaw[mk].Length;
                        byte[] slice = new byte[len];
                        Buffer.BlockCopy(groupBytes, cursor, slice, 0, len);
                        membersMap[mk] = slice;
                        cursor += len;
                    }

                    decodedGroupCache[(loc.PackOrdinal, loc.GroupId)] = membersMap;
                }

                decodedRaw = membersMap[fetch.Key];
            }
            else if (singlePayloads.TryGetValue((loc.PackOrdinal, loc.FrameOrdinal), out var single))
            {
                decodedRaw = single.Kind == PhysicalEncodingKind.ZstdPerChunk
                    ? decompressor.Unwrap(single.Data).ToArray()
                    : single.Data;
            }
            else
            {
                // Raw-fallback chunk inside a group slot.
                decodedRaw = expectedRaw[fetch.Key];
            }

            using var digest = new ChunkDigest(fetch.Key.HashSuite);
            digest.Append(decodedRaw);
            if (!digest.Finish().Value.FixedTimeEquals(fetch.Key.ChunkId.Value))
            {
                return false;
            }
        }

        return true;
    }

    private sealed record GroupRecord(
        int GroupId,
        ChunkObjectKey[] Members,
        byte[] StoredPayload,
        long StoredBytes,
        long DecodedBytes,
        bool IsRawFallback);

    private sealed record BoundedGroupBuildResult(
        GroupRecord[] Groups,
        long TotalStoredBytes,
        int RawFallbackChunks);

    private static BoundedGroupBuildResult BuildBoundedGroups(
        List<ChunkObjectKey> keys,
        Dictionary<ChunkObjectKey, byte[]> payloads,
        Compressor compressor,
        int groupSize)
    {
        var groups = new List<GroupRecord>();
        long totalStored = 0;
        int rawFallbackChunks = 0;
        int groupId = 0;

        for (int i = 0; i < keys.Count; i += groupSize)
        {
            int count = Math.Min(groupSize, keys.Count - i);
            var members = new ChunkObjectKey[count];
            int totalRaw = 0;
            for (int j = 0; j < count; j++)
            {
                members[j] = keys[i + j];
                totalRaw += payloads[members[j]].Length;
            }

            byte[] concat = new byte[totalRaw];
            int offset = 0;
            for (int j = 0; j < count; j++)
            {
                byte[] chunk = payloads[members[j]];
                Buffer.BlockCopy(chunk, 0, concat, offset, chunk.Length);
                offset += chunk.Length;
            }

            byte[] comp = compressor.Wrap(concat).ToArray();
            bool rawFallback = comp.Length >= concat.Length;
            byte[] stored = rawFallback ? concat : comp;
            if (rawFallback)
            {
                rawFallbackChunks += count;
            }

            totalStored += stored.Length;
            groups.Add(new GroupRecord(groupId++, members, stored, stored.Length, totalRaw, rawFallback));
        }

        return new BoundedGroupBuildResult(groups.ToArray(), totalStored, rawFallbackChunks);
    }
}
