namespace ChunkShift.Repository.LocalityLab;

internal readonly record struct PlannedChunkFetch(
    int ManifestEntryIndex,
    ChunkObjectKey Key,
    PhysicalLocation Location);

internal readonly record struct PhysicalFetchRange(
    int PackOrdinal,
    long StartOffset,
    long EndOffset,
    int ChunkCount,
    int RawContiguousRunsMerged,
    long UsefulBytes,
    long GapBytes,
    long WasteBytes)
{
    internal long Length => EndOffset - StartOffset;
}

internal sealed record RemoteCostProjection(
    string ProfileId,
    int TotalRequests,
    long FetchedBytes,
    double ProjectedFirstByteLatencyMs,
    double ProjectedTotalFetchTimeMs,
    double ProjectedRequestCostUsd);

internal sealed record ReconstructionPlan(
    PlannerStrategyKind Strategy,
    string WorkloadId,
    int VersionIndex,
    int TotalLogicalOccurrences,
    int UniqueLogicalChunksInTarget,
    long LogicalBytes,
    long FetchedBytes,
    long DecodedBytes,
    long DictionaryFetchBytes,
    double FetchedToLogicalRatio,
    double DecodeToLogicalRatio,
    int PacksPerReconstruction,
    double PackFanout,
    int PhysicalRangeCount,
    int CoalescedRangeCount,
    long CoalescingGapBytes,
    long CoalescingWasteBytes,
    double ChunksPerContiguousRange,
    double MeanContiguousRunChunks,
    double MedianContiguousRunChunks,
    double P95ContiguousRunChunks,
    double RangesPerPack,
    double ChunksPerFetchedRange,
    int PrimaryLocationsUsed,
    int AlternateLocationsUsed,
    PlannedChunkFetch[] Assignments,
    PhysicalFetchRange[] CoalescedRanges,
    RemoteCostProjection[] RemoteProjections);

/// <summary>
/// Deterministic reconstruction planner (#146).
/// Implements the greedy cost-aware multi-location planner and compares it against:
/// - strict-primary-only baseline
/// - first-location baseline
/// - smallest-pack-ordinal baseline
/// Avoids NP-hard / global optimum machinery.
/// </summary>
internal static class ReconstructionPlanner
{
    internal static ReconstructionPlan Plan(
        LogicalVersionManifest manifest,
        SparseLocationIndex index,
        PlannerStrategyKind strategy,
        long coalescingGapBudgetBytes,
        long packTargetBytes,
        EncodingCostParameters? encodingCost = null)
    {
        ArgumentNullException.ThrowIfNull(manifest);
        ArgumentNullException.ThrowIfNull(index);
        ArgumentOutOfRangeException.ThrowIfNegative(coalescingGapBudgetBytes);
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(packTargetBytes);

        EncodingCostParameters cost = encodingCost ?? EncodingCostParameters.Default;
        int entryCount = manifest.Entries.Length;
        var assignments = new PlannedChunkFetch[entryCount];

        // Deduplicate by unique ChunkObjectKey for planning: if a logical chunk repeats
        // multiple times within one file, we only need to fetch it once!
        var uniqueKeys = new List<ChunkObjectKey>(entryCount);
        var keyToOccurrenceIndices = new Dictionary<ChunkObjectKey, List<int>>(entryCount);
        for (int i = 0; i < entryCount; i++)
        {
            ChunkObjectKey key = manifest.Entries[i].Key;
            if (!keyToOccurrenceIndices.TryGetValue(key, out List<int>? list))
            {
                list = new List<int>(1);
                keyToOccurrenceIndices.Add(key, list);
                uniqueKeys.Add(key);
            }

            list.Add(i);
        }

        Dictionary<ChunkObjectKey, PhysicalLocation> chosenByKey = strategy switch
        {
            PlannerStrategyKind.GreedyCostAware => SelectGreedyCostAware(uniqueKeys, index, coalescingGapBudgetBytes, cost),
            PlannerStrategyKind.StrictPrimaryOnly => SelectStrictPrimaryOnly(uniqueKeys, index),
            PlannerStrategyKind.FirstLocation => SelectFirstLocation(uniqueKeys, index),
            PlannerStrategyKind.SmallestPackOrdinal => SelectSmallestPackOrdinal(uniqueKeys, index),
            _ => throw new ArgumentOutOfRangeException(nameof(strategy)),
        };

        int primaryUsed = 0;
        int alternateUsed = 0;
        foreach (KeyValuePair<ChunkObjectKey, PhysicalLocation> kvp in chosenByKey)
        {
            bool isPrimary = index.TryGetPrimary(kvp.Key, out PhysicalLocation prim) &&
                             prim.PackOrdinal == kvp.Value.PackOrdinal &&
                             prim.FrameOrdinal == kvp.Value.FrameOrdinal;
            if (isPrimary)
            {
                primaryUsed++;
            }
            else
            {
                alternateUsed++;
            }

            foreach (int manifestIndex in keyToOccurrenceIndices[kvp.Key])
            {
                assignments[manifestIndex] = new PlannedChunkFetch(manifestIndex, kvp.Key, kvp.Value);
            }
        }

        return BuildPlanScorecard(
            strategy,
            manifest,
            chosenByKey,
            assignments,
            primaryUsed,
            alternateUsed,
            coalescingGapBudgetBytes,
            packTargetBytes);
    }

    private static Dictionary<ChunkObjectKey, PhysicalLocation> SelectStrictPrimaryOnly(
        List<ChunkObjectKey> uniqueKeys,
        SparseLocationIndex index)
    {
        var chosen = new Dictionary<ChunkObjectKey, PhysicalLocation>(uniqueKeys.Count);
        foreach (ChunkObjectKey key in uniqueKeys)
        {
            if (!index.TryGetPrimary(key, out PhysicalLocation loc))
            {
                throw new InvalidDataException($"Logical chunk missing primary location: {key.ChunkId}");
            }

            chosen.Add(key, loc);
        }

        return chosen;
    }

    private static Dictionary<ChunkObjectKey, PhysicalLocation> SelectFirstLocation(
        List<ChunkObjectKey> uniqueKeys,
        SparseLocationIndex index)
    {
        var chosen = new Dictionary<ChunkObjectKey, PhysicalLocation>(uniqueKeys.Count);
        var scratch = new List<PhysicalLocation>(4);
        foreach (ChunkObjectKey key in uniqueKeys)
        {
            scratch.Clear();
            if (index.CopyActiveLocations(key, scratch) == 0)
            {
                throw new InvalidDataException($"Logical chunk has no active location: {key.ChunkId}");
            }

            chosen.Add(key, scratch[0]);
        }

        return chosen;
    }

    private static Dictionary<ChunkObjectKey, PhysicalLocation> SelectSmallestPackOrdinal(
        List<ChunkObjectKey> uniqueKeys,
        SparseLocationIndex index)
    {
        var chosen = new Dictionary<ChunkObjectKey, PhysicalLocation>(uniqueKeys.Count);
        var scratch = new List<PhysicalLocation>(4);
        foreach (ChunkObjectKey key in uniqueKeys)
        {
            scratch.Clear();
            if (index.CopyActiveLocations(key, scratch) == 0)
            {
                throw new InvalidDataException($"Logical chunk has no active location: {key.ChunkId}");
            }

            PhysicalLocation best = scratch[0];
            for (int i = 1; i < scratch.Count; i++)
            {
                PhysicalLocation cand = scratch[i];
                if (cand.PackOrdinal < best.PackOrdinal ||
                    (cand.PackOrdinal == best.PackOrdinal && cand.FrameOrdinal < best.FrameOrdinal))
                {
                    best = cand;
                }
            }

            chosen.Add(key, best);
        }

        return chosen;
    }

    private static Dictionary<ChunkObjectKey, PhysicalLocation> SelectGreedyCostAware(
        List<ChunkObjectKey> uniqueKeys,
        SparseLocationIndex index,
        long coalescingGapBudgetBytes,
        EncodingCostParameters cost)
    {
        // Step 1: gather all candidate active locations for unresolved chunks and group by pack.
        var unresolved = new HashSet<ChunkObjectKey>(uniqueKeys);
        var packCandidates = new Dictionary<int, List<(ChunkObjectKey Key, PhysicalLocation Location)>>();
        var scratch = new List<PhysicalLocation>(4);

        foreach (ChunkObjectKey key in uniqueKeys)
        {
            scratch.Clear();
            int count = index.CopyActiveLocations(key, scratch);
            if (count == 0)
            {
                throw new InvalidDataException($"Logical chunk has no active location: {key.ChunkId}");
            }

            // Deduplicate within one pack if somehow multiple entries exist, preferring lower read cost.
            for (int i = 0; i < count; i++)
            {
                PhysicalLocation loc = scratch[i];
                if (!packCandidates.TryGetValue(loc.PackOrdinal, out List<(ChunkObjectKey, PhysicalLocation)>? list))
                {
                    list = new List<(ChunkObjectKey, PhysicalLocation)>();
                    packCandidates.Add(loc.PackOrdinal, list);
                }

                list.Add((key, loc));
            }
        }

        var chosen = new Dictionary<ChunkObjectKey, PhysicalLocation>(uniqueKeys.Count);
        var fetchedDictionaries = new HashSet<int>();
        var packOffsetsScratch = new List<(long Start, long End, PhysicalLocation Loc)>(64);
        var seenGroupsInPack = new HashSet<int>();
        var seenDictsInPack = new HashSet<int>();

        // Greedy loop: score each pack by unresolved logical bytes / expected fetch+decode cost.
        while (unresolved.Count > 0)
        {
            int bestPack = -1;
            double bestScore = double.NegativeInfinity;
            long bestLogicalBytes = -1;
            int bestChunkCount = -1;

            foreach (KeyValuePair<int, List<(ChunkObjectKey Key, PhysicalLocation Location)>> kvp in packCandidates)
            {
                int packOrdinal = kvp.Key;
                List<(ChunkObjectKey Key, PhysicalLocation Location)> entries = kvp.Value;

                packOffsetsScratch.Clear();
                seenGroupsInPack.Clear();
                seenDictsInPack.Clear();

                long unresolvedLogicalBytes = 0;
                int unresolvedChunkCount = 0;
                double decodeCostBytesEq = 0.0;
                long extraDictBytes = 0;

                foreach ((ChunkObjectKey key, PhysicalLocation loc) in entries)
                {
                    if (!unresolved.Contains(key))
                    {
                        continue;
                    }

                    unresolvedLogicalBytes += loc.RawLength;
                    unresolvedChunkCount++;

                    long fetchStart = loc.PhysicalOffset;
                    long fetchLen = loc.StoredLength;
                    if (loc.Encoding == PhysicalEncodingKind.ZstdBoundedGroup && loc.GroupId >= 0)
                    {
                        fetchLen = loc.GroupStoredLength > 0 ? loc.GroupStoredLength : loc.StoredLength;
                        if (seenGroupsInPack.Add(loc.GroupId))
                        {
                            packOffsetsScratch.Add((fetchStart, fetchStart + fetchLen, loc));
                            decodeCostBytesEq += loc.UnitDecodedBytes * cost.ZstdBoundedGroupDecodeCostMultiplier;
                        }
                    }
                    else
                    {
                        packOffsetsScratch.Add((fetchStart, fetchStart + fetchLen, loc));
                        double mult = loc.Encoding switch
                        {
                            PhysicalEncodingKind.Raw => cost.RawDecodeCostMultiplier,
                            PhysicalEncodingKind.ZstdPerChunk => cost.ZstdPerChunkDecodeCostMultiplier,
                            PhysicalEncodingKind.ZstdDictionaryChunk => cost.ZstdDictionaryDecodeCostMultiplier,
                            _ => cost.RawDecodeCostMultiplier,
                        };
                        decodeCostBytesEq += loc.RawLength * mult;
                    }

                    if (loc.Encoding == PhysicalEncodingKind.ZstdDictionaryChunk &&
                        loc.DictionaryId >= 0 &&
                        !fetchedDictionaries.Contains(loc.DictionaryId) &&
                        seenDictsInPack.Add(loc.DictionaryId))
                    {
                        extraDictBytes += loc.DictionaryStoredLength;
                    }
                }

                if (unresolvedChunkCount == 0)
                {
                    continue;
                }

                // Estimate coalesced range count and fetch bytes inside this candidate pack.
                packOffsetsScratch.Sort(static (a, b) =>
                {
                    int cmp = a.Start.CompareTo(b.Start);
                    return cmp != 0 ? cmp : a.End.CompareTo(b.End);
                });

                int coalescedRanges = 0;
                long fetchedBytes = 0;
                long wasteBytes = 0;
                long curStart = -1;
                long curEnd = -1;

                foreach ((long start, long end, _) in packOffsetsScratch)
                {
                    if (curStart < 0)
                    {
                        curStart = start;
                        curEnd = end;
                        coalescedRanges = 1;
                    }
                    else if (start <= curEnd)
                    {
                        if (end > curEnd)
                        {
                            curEnd = end;
                        }
                    }
                    else if (start - curEnd <= coalescingGapBudgetBytes)
                    {
                        wasteBytes += start - curEnd;
                        curEnd = end;
                    }
                    else
                    {
                        fetchedBytes += curEnd - curStart;
                        curStart = start;
                        curEnd = end;
                        coalescedRanges++;
                    }
                }

                if (curStart >= 0)
                {
                    fetchedBytes += curEnd - curStart;
                }

                int totalRequests = coalescedRanges + seenDictsInPack.Count;
                double expectedCost =
                    totalRequests * cost.RequestFixedCostBytesEquivalent
                    + fetchedBytes
                    + extraDictBytes
                    + wasteBytes * (cost.CoalescingWastePenaltyMultiplier - 1.0)
                    + decodeCostBytesEq * 0.20;

                double score = unresolvedLogicalBytes / Math.Max(1.0, expectedCost);

                // Deterministic tie-breaking: higher score -> more logical bytes -> more chunks -> lower PackOrdinal.
                bool better = score > bestScore + 1e-12
                    || (Math.Abs(score - bestScore) <= 1e-12 && unresolvedLogicalBytes > bestLogicalBytes)
                    || (Math.Abs(score - bestScore) <= 1e-12 && unresolvedLogicalBytes == bestLogicalBytes && unresolvedChunkCount > bestChunkCount)
                    || (Math.Abs(score - bestScore) <= 1e-12 && unresolvedLogicalBytes == bestLogicalBytes && unresolvedChunkCount == bestChunkCount && (bestPack < 0 || packOrdinal < bestPack));

                if (better)
                {
                    bestPack = packOrdinal;
                    bestScore = score;
                    bestLogicalBytes = unresolvedLogicalBytes;
                    bestChunkCount = unresolvedChunkCount;
                }
            }

            if (bestPack < 0)
            {
                throw new InvalidOperationException("Greedy planner failed to resolve remaining chunks.");
            }

            // Accept all unresolved chunks covered by bestPack.
            foreach ((ChunkObjectKey key, PhysicalLocation loc) in packCandidates[bestPack])
            {
                if (unresolved.Remove(key))
                {
                    chosen.Add(key, loc);
                    if (loc.Encoding == PhysicalEncodingKind.ZstdDictionaryChunk && loc.DictionaryId >= 0)
                    {
                        fetchedDictionaries.Add(loc.DictionaryId);
                    }
                }
            }

            packCandidates.Remove(bestPack);
        }

        return chosen;
    }

    private static ReconstructionPlan BuildPlanScorecard(
        PlannerStrategyKind strategy,
        LogicalVersionManifest manifest,
        Dictionary<ChunkObjectKey, PhysicalLocation> chosenByKey,
        PlannedChunkFetch[] assignments,
        int primaryUsed,
        int alternateUsed,
        long coalescingGapBudgetBytes,
        long packTargetBytes)
    {
        // Group chosen unique physical fetches by PackOrdinal, collapsing shared bounded groups.
        var byPack = new SortedDictionary<int, List<PhysicalLocation>>();
        var seenDicts = new HashSet<int>();
        long dictFetchBytes = 0;

        foreach (PhysicalLocation loc in chosenByKey.Values)
        {
            if (!byPack.TryGetValue(loc.PackOrdinal, out List<PhysicalLocation>? list))
            {
                list = new List<PhysicalLocation>();
                byPack.Add(loc.PackOrdinal, list);
            }

            list.Add(loc);
            if (loc.Encoding == PhysicalEncodingKind.ZstdDictionaryChunk &&
                loc.DictionaryId >= 0 &&
                seenDicts.Add(loc.DictionaryId))
            {
                dictFetchBytes += loc.DictionaryStoredLength;
            }
        }

        var contiguousRunLengths = new List<int>();
        var coalescedRanges = new List<PhysicalFetchRange>();
        int totalRawContiguousRanges = 0;
        long totalFetchedBytes = dictFetchBytes;
        long totalDecodedBytes = 0;
        long totalGapBytes = 0;
        long totalWasteBytes = 0;

        foreach (KeyValuePair<int, List<PhysicalLocation>> kvp in byPack)
        {
            int packOrdinal = kvp.Key;
            List<PhysicalLocation> packLocs = kvp.Value;
            packLocs.Sort(static (a, b) =>
            {
                int cmp = a.PhysicalOffset.CompareTo(b.PhysicalOffset);
                return cmp != 0 ? cmp : a.FrameOrdinal.CompareTo(b.FrameOrdinal);
            });

            // Collapse distinct chunks sharing the exact same bounded group into one physical fetch unit.
            var fetchUnits = new List<(long Start, long End, int Chunks, long UsefulBytes, long DecodedBytes)>(packLocs.Count);
            var groupAccum = new Dictionary<int, (long Start, long End, int Chunks, long UsefulBytes, long DecodedBytes)>();

            foreach (PhysicalLocation loc in packLocs)
            {
                if (loc.Encoding == PhysicalEncodingKind.ZstdBoundedGroup && loc.GroupId >= 0)
                {
                    long gLen = loc.GroupStoredLength > 0 ? loc.GroupStoredLength : loc.StoredLength;
                    long gDec = loc.GroupDecodedLength > 0 ? loc.GroupDecodedLength : loc.RawLength;
                    if (groupAccum.TryGetValue(loc.GroupId, out var existing))
                    {
                        groupAccum[loc.GroupId] = (
                            Math.Min(existing.Start, loc.PhysicalOffset),
                            Math.Max(existing.End, loc.PhysicalOffset + gLen),
                            existing.Chunks + 1,
                            existing.UsefulBytes + loc.StoredLength,
                            existing.DecodedBytes);
                    }
                    else
                    {
                        groupAccum[loc.GroupId] = (loc.PhysicalOffset, loc.PhysicalOffset + gLen, 1, loc.StoredLength, gDec);
                    }
                }
                else
                {
                    fetchUnits.Add((loc.PhysicalOffset, loc.PhysicalOffset + loc.StoredLength, 1, loc.StoredLength, loc.RawLength));
                }
            }

            foreach (var g in groupAccum.Values)
            {
                fetchUnits.Add(g);
            }

            fetchUnits.Sort(static (a, b) =>
            {
                int cmp = a.Start.CompareTo(b.Start);
                return cmp != 0 ? cmp : a.End.CompareTo(b.End);
            });

            // Pass 1: measure strict physical contiguous runs (gap == 0).
            var rawRuns = new List<(long Start, long End, int Chunks, long UsefulBytes)>();
            foreach (var u in fetchUnits)
            {
                totalDecodedBytes += u.DecodedBytes;
                if (rawRuns.Count == 0)
                {
                    rawRuns.Add((u.Start, u.End, u.Chunks, u.UsefulBytes));
                }
                else
                {
                    var last = rawRuns[^1];
                    if (u.Start <= last.End)
                    {
                        long mergedEnd = Math.Max(last.End, u.End);
                        rawRuns[^1] = (last.Start, mergedEnd, last.Chunks + u.Chunks, last.UsefulBytes + u.UsefulBytes);
                    }
                    else
                    {
                        rawRuns.Add((u.Start, u.End, u.Chunks, u.UsefulBytes));
                    }
                }
            }

            totalRawContiguousRanges += rawRuns.Count;
            foreach (var r in rawRuns)
            {
                contiguousRunLengths.Add(r.Chunks);
            }

            // Pass 2: coalesce adjacent physical runs within coalescingGapBudgetBytes.
            long cStart = -1;
            long cEnd = -1;
            int cChunks = 0;
            int cMerged = 0;
            long cUseful = 0;
            long cGap = 0;

            foreach (var r in rawRuns)
            {
                if (cStart < 0)
                {
                    cStart = r.Start;
                    cEnd = r.End;
                    cChunks = r.Chunks;
                    cMerged = 1;
                    cUseful = r.UsefulBytes;
                    cGap = 0;
                }
                else if (r.Start - cEnd <= coalescingGapBudgetBytes)
                {
                    long gap = Math.Max(0, r.Start - cEnd);
                    cGap += gap;
                    cEnd = Math.Max(cEnd, r.End);
                    cChunks += r.Chunks;
                    cMerged++;
                    cUseful += r.UsefulBytes;
                }
                else
                {
                    long rangeLen = cEnd - cStart;
                    long waste = Math.Max(0, rangeLen - cUseful);
                    coalescedRanges.Add(new PhysicalFetchRange(packOrdinal, cStart, cEnd, cChunks, cMerged, cUseful, cGap, waste));
                    totalFetchedBytes += rangeLen;
                    totalGapBytes += cGap;
                    totalWasteBytes += waste;

                    cStart = r.Start;
                    cEnd = r.End;
                    cChunks = r.Chunks;
                    cMerged = 1;
                    cUseful = r.UsefulBytes;
                    cGap = 0;
                }
            }

            if (cStart >= 0)
            {
                long rangeLen = cEnd - cStart;
                long waste = Math.Max(0, rangeLen - cUseful);
                coalescedRanges.Add(new PhysicalFetchRange(packOrdinal, cStart, cEnd, cChunks, cMerged, cUseful, cGap, waste));
                totalFetchedBytes += rangeLen;
                totalGapBytes += cGap;
                totalWasteBytes += waste;
            }
        }

        int uniqueChunks = chosenByKey.Count;
        int packsTouched = byPack.Count;
        double idealPacks = Math.Max(1.0, Math.Ceiling((double)manifest.LogicalBytes / Math.Max(1L, packTargetBytes)));
        double packFanout = packsTouched / idealPacks;
        double chunksPerContiguous = totalRawContiguousRanges > 0 ? (double)uniqueChunks / totalRawContiguousRanges : 0.0;
        double rangesPerPack = packsTouched > 0 ? (double)coalescedRanges.Count / packsTouched : 0.0;
        double chunksPerFetchedRange = coalescedRanges.Count > 0 ? (double)uniqueChunks / coalescedRanges.Count : 0.0;

        (double meanRun, double medianRun, double p95Run) = ComputeRunStats(contiguousRunLengths);

        double fetchedRatio = manifest.LogicalBytes > 0 ? (double)totalFetchedBytes / manifest.LogicalBytes : 0.0;
        double decodeRatio = manifest.LogicalBytes > 0 ? (double)totalDecodedBytes / manifest.LogicalBytes : 0.0;

        int totalRemoteRequests = coalescedRanges.Count + seenDicts.Count;
        var projections = new RemoteCostProjection[RemoteCostProfile.StandardProfiles.Length];
        for (int i = 0; i < RemoteCostProfile.StandardProfiles.Length; i++)
        {
            RemoteCostProfile p = RemoteCostProfile.StandardProfiles[i];
            int waves = totalRemoteRequests == 0 ? 0 : (int)Math.Ceiling((double)totalRemoteRequests / p.MaxConcurrentRequests);
            double firstByteMs = totalRemoteRequests == 0 ? 0.0 : p.RequestTtfbMs;
            double transferMs = totalFetchedBytes / (p.BandwidthMBps * 1024.0 * 1024.0) * 1000.0;
            // Pipelined request latency waves + payload transfer time.
            double totalTimeMs = waves * p.RequestTtfbMs + transferMs;
            double reqCostUsd = totalRemoteRequests / 1000.0 * p.CostPer1kGetRequestsUsd;
            projections[i] = new RemoteCostProjection(p.ProfileId, totalRemoteRequests, totalFetchedBytes, firstByteMs, totalTimeMs, reqCostUsd);
        }

        return new ReconstructionPlan(
            Strategy: strategy,
            WorkloadId: manifest.WorkloadId,
            VersionIndex: manifest.VersionIndex,
            TotalLogicalOccurrences: manifest.Entries.Length,
            UniqueLogicalChunksInTarget: uniqueChunks,
            LogicalBytes: manifest.LogicalBytes,
            FetchedBytes: totalFetchedBytes,
            DecodedBytes: totalDecodedBytes,
            DictionaryFetchBytes: dictFetchBytes,
            FetchedToLogicalRatio: fetchedRatio,
            DecodeToLogicalRatio: decodeRatio,
            PacksPerReconstruction: packsTouched,
            PackFanout: packFanout,
            PhysicalRangeCount: totalRawContiguousRanges,
            CoalescedRangeCount: coalescedRanges.Count,
            CoalescingGapBytes: totalGapBytes,
            CoalescingWasteBytes: totalWasteBytes,
            ChunksPerContiguousRange: chunksPerContiguous,
            MeanContiguousRunChunks: meanRun,
            MedianContiguousRunChunks: medianRun,
            P95ContiguousRunChunks: p95Run,
            RangesPerPack: rangesPerPack,
            ChunksPerFetchedRange: chunksPerFetchedRange,
            PrimaryLocationsUsed: primaryUsed,
            AlternateLocationsUsed: alternateUsed,
            Assignments: assignments,
            CoalescedRanges: coalescedRanges.ToArray(),
            RemoteProjections: projections);
    }

    private static (double Mean, double Median, double P95) ComputeRunStats(List<int> runs)
    {
        if (runs.Count == 0)
        {
            return (0, 0, 0);
        }

        runs.Sort();
        double sum = 0;
        for (int i = 0; i < runs.Count; i++)
        {
            sum += runs[i];
        }

        double mean = sum / runs.Count;
        double median = runs.Count % 2 == 1
            ? runs[runs.Count / 2]
            : 0.5 * (runs[(runs.Count / 2) - 1] + runs[runs.Count / 2]);
        int p95Idx = Math.Clamp((int)Math.Ceiling(runs.Count * 0.95) - 1, 0, runs.Count - 1);
        return (mean, median, runs[p95Idx]);
    }
}
