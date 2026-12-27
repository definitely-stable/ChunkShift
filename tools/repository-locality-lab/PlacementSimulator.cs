namespace ChunkShift.Repository.LocalityLab;

internal sealed record VersionTrajectoryPoint(
    int VersionIndex,
    long CumulativeLogicalBytes,
    long CumulativeUniqueLogicalBytes,
    long ActivePhysicalPackBytes,
    long ExtraPhysicalBytes,
    double ExtraPhysicalPct,
    double LogicalDedupRatio,
    double PhysicalDedupRatio,
    int ActivePacks,
    int ActiveUniqueChunks,
    int ActivePhysicalCopies,
    int AlternateCopies,
    long PrimaryIndexBytes,
    long AlternateIndexBytes,
    double AlternateIndexOverheadPct,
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
    long FetchedBytes,
    double FetchedToLogicalRatio,
    bool GuardrailMitigationActive,
    long CumulativeRepackBytesRead,
    long CumulativeRepackBytesWritten,
    RemoteCostProjection[] RemoteProjections);

internal sealed record PlannerComparisonSummary(
    PlannerStrategyKind Strategy,
    int PacksPerReconstruction,
    double PackFanout,
    int PhysicalRangeCount,
    int CoalescedRangeCount,
    long CoalescingGapBytes,
    long CoalescingWasteBytes,
    double ChunksPerContiguousRange,
    double ChunksPerFetchedRange,
    long FetchedBytes,
    double FetchedToLogicalRatio,
    int PrimaryLocationsUsed,
    int AlternateLocationsUsed,
    RemoteCostProjection[] RemoteProjections);

internal sealed record PolicyRunSummary(
    string WorkloadId,
    string HashSuite,
    PlacementPolicyKind Policy,
    long PackTargetBytes,
    double BudgetExtraRatio,
    int BudgetMaxAlternates,
    long TotalLogicalBytesAcrossVersions,
    long UniqueLogicalBytes,
    long FinalActivePhysicalPackBytes,
    long FinalExtraPhysicalBytes,
    double FinalExtraPhysicalPct,
    double LogicalDedupRatio,
    double PhysicalDedupRatio,
    int UniqueLogicalChunks,
    int PhysicalCopies,
    int SingleLocationChunks,
    int TwoLocationChunks,
    int ThreePlusLocationChunks,
    int MaxCopiesPerChunk,
    long PrimaryIndexBytes,
    long AlternateIndexBytes,
    double AlternateIndexOverheadPct,
    long MaintenanceRepackBytesRead,
    long MaintenanceRepackBytesWritten,
    int IngestDuplicatesWritten,
    int RepackChunksWritten,
    int GuardrailTransitionCount,
    bool BudgetInvariantSatisfied,
    bool ShuffledOrderGreedyPlanIdentical,
    bool RebuiltIndexExactParity,
    VersionTrajectoryPoint[] VersionTrajectory,
    PlannerComparisonSummary[] FinalVersionPlannerComparisons,
    RestoreBenchmarkResult? LocalRestoreBenchmark);

/// <summary>
/// Executes multi-version ingestion, placement policies A/B/C/D, maintenance repack,
/// planner comparisons, shuffled-order invariance checks, destructive P0 rebuild proofs,
/// and real disk restore benchmarks.
/// </summary>
internal static class PlacementSimulator
{
    internal static async Task<PolicyRunSummary> RunPolicyAsync(
        WorkloadSuiteData workload,
        PlacementPolicyKind policy,
        PlacementBudget budget,
        string packDirectory,
        bool runLocalRestoreBenchmark,
        int restoreWarmupRuns,
        int restoreMeasuredSamples,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(workload);
        ArgumentNullException.ThrowIfNull(budget);

        if (Directory.Exists(packDirectory))
        {
            Directory.Delete(packDirectory, recursive: true);
        }

        Directory.CreateDirectory(packDirectory);

        using var store = new PhysicalPackStore(packDirectory, workload.HashSuite, budget.PackTargetBytes);
        var index = new SparseLocationIndex();
        var guardrail = new FragmentationGuardrail(
            budget.GuardrailEnterChunksPerRange,
            budget.GuardrailExitChunksPerRange,
            budget.GuardrailWindowVersions);

        var trajectory = new List<VersionTrajectoryPoint>(workload.Versions.Length);
        var seenUniqueLogicalBytes = 0L;
        var cumulativeLogicalBytes = 0L;
        long extraPhysicalBytesWritten = 0;
        long maintenanceRepackBytesRead = 0;
        long maintenanceRepackBytesWritten = 0;
        int ingestDuplicatesWritten = 0;
        int repackChunksWritten = 0;
        var lastRepackPackOrdinals = new List<int>();

        for (int vIdx = 0; vIdx < workload.Versions.Length; vIdx++)
        {
            cancellationToken.ThrowIfCancellationRequested();
            LogicalVersionManifest manifest = workload.Versions[vIdx];
            cumulativeLogicalBytes += manifest.LogicalBytes;

            // Compute current dynamic extra physical byte budget (hard cap for D, soft cap for B/C).
            long estimatedUniqueAfterVersion = seenUniqueLogicalBytes;
            var newKeysInVersion = new HashSet<ChunkObjectKey>();
            foreach (ManifestEntry e in manifest.Entries)
            {
                if (!index.ContainsKey(e.Key) && newKeysInVersion.Add(e.Key))
                {
                    estimatedUniqueAfterVersion += e.Length;
                }
            }

            long dynamicMaxExtraBytes = Math.Min(
                budget.MaxExtraPhysicalBytes,
                (long)(estimatedUniqueAfterVersion * budget.MaxExtraPhysicalRatio));

            // Precompute whether each entry is a new chunk so ingest-window policies can see local neighbors.
            int n = manifest.Entries.Length;
            bool[] isNewEntry = new bool[n];
            var seenInPass = new HashSet<ChunkObjectKey>();
            for (int i = 0; i < n; i++)
            {
                ChunkObjectKey key = manifest.Entries[i].Key;
                isNewEntry[i] = !index.ContainsKey(key) && seenInPass.Add(key);
            }

            // Track previous chosen/written pack during ingest scan to detect fragmentation breaks.
            int prevPackOrdinal = -1;
            int localRunInCurrentPack = 0;
            var versionWrittenOrReusedKeys = new HashSet<ChunkObjectKey>();

            for (int i = 0; i < n; i++)
            {
                ManifestEntry entry = manifest.Entries[i];
                ChunkObjectKey key = entry.Key;
                byte[] payload = workload.ChunkPayloads[key];

                if (!index.ContainsKey(key))
                {
                    PhysicalLocation loc = await store.AppendChunkAsync(key, payload, role: "ingest", cancellationToken)
                        .ConfigureAwait(false);
                    index.AddLocation(key, loc);
                    seenUniqueLogicalBytes += payload.Length;
                    prevPackOrdinal = loc.PackOrdinal;
                    localRunInCurrentPack++;
                    versionWrittenOrReusedKeys.Add(key);
                    continue;
                }

                // Chunk already exists logically. Policy A and C NEVER duplicate on hot ingest!
                if (policy is PlacementPolicyKind.StrictDedupA or PlacementPolicyKind.RepackOnlyC)
                {
                    index.TryGetPrimary(key, out PhysicalLocation existing);
                    prevPackOrdinal = existing.PackOrdinal;
                    localRunInCurrentPack = 0;
                    continue;
                }

                // Policy B (Ingest-Window) and Policy D (Bounded Hybrid):
                // Only consider writing an alternate copy when:
                // 1) It is not already in the currently building pack;
                // 2) It bridges/extends a fragmented run (its existing pack differs from prevPackOrdinal,
                //    and either guardrail is active or a nearby new chunk follows in the ingest window);
                // 3) Benefit > Cost and explicit budgets (MaxExtraPhysicalBytes, MaxAlternateCopiesPerChunk) allow it!
                if (!versionWrittenOrReusedKeys.Add(key) || store.CurrentOpenPackContains(key.ChunkId))
                {
                    continue;
                }

                index.TryGetPrimary(key, out PhysicalLocation existingLoc);
                bool breaksPackContinuity = prevPackOrdinal >= 0 && existingLoc.PackOrdinal != prevPackOrdinal;
                bool hasNearbyNewChunk = false;
                int lookaheadLimit = Math.Min(n, i + budget.IngestBridgeMaxRunChunks);
                for (int look = i + 1; look < lookaheadLimit; look++)
                {
                    if (isNewEntry[look])
                    {
                        hasNearbyNewChunk = true;
                        break;
                    }
                }

                bool shouldConsider = breaksPackContinuity && (guardrail.IsMitigationActive || (localRunInCurrentPack > 0 && hasNearbyNewChunk));
                if (!shouldConsider)
                {
                    prevPackOrdinal = existingLoc.PackOrdinal;
                    localRunInCurrentPack = 0;
                    continue;
                }

                // For Policy D (Bounded Hybrid), reserve half the budget for maintenance repack.
                long ingestBudgetCap = policy == PlacementPolicyKind.BoundedHybridD
                    ? dynamicMaxExtraBytes / 2
                    : dynamicMaxExtraBytes;
                int currentCopies = index.CountActiveLocations(key);

                CandidateCostDecision decision = FragmentationGuardrail.EvaluateDuplicateCandidate(
                    chunkStoredBytes: payload.Length,
                    expectedRequestsAvoided: 1,
                    expectedPackFanoutReduction: breaksPackContinuity ? 0.5 : 0.0,
                    readAmpBytesAvoided: 0,
                    expectedFutureReads: guardrail.IsMitigationActive ? 3.0 : 1.5,
                    currentCopiesForChunk: currentCopies,
                    maxAlternateCopiesPerChunk: budget.MaxAlternateCopiesPerChunk,
                    currentExtraPhysicalBytes: extraPhysicalBytesWritten,
                    maxExtraPhysicalBytes: ingestBudgetCap);

                if (decision.AdmitDuplicate)
                {
                    // Keep the same pack role ("ingest") so the bridged alternate is written
                    // directly into the currently building pack alongside its target neighbors!
                    PhysicalLocation altLoc = await store.AppendChunkAsync(key, payload, role: "ingest", cancellationToken)
                        .ConfigureAwait(false);
                    if (index.AddLocation(key, altLoc))
                    {
                        extraPhysicalBytesWritten += payload.Length;
                        ingestDuplicatesWritten++;
                        prevPackOrdinal = altLoc.PackOrdinal;
                        localRunInCurrentPack++;
                    }
                }
                else
                {
                    prevPackOrdinal = existingLoc.PackOrdinal;
                    localRunInCurrentPack = 0;
                }
            }

            // Seal open pack at version boundary to inspect real physical layout.
            await store.SealOpenPackAsync(cancellationToken).ConfigureAwait(false);

            // Evaluate current version's reconstruction locality BEFORE maintenance repack.
            ReconstructionPlan preRepackPlan = ReconstructionPlanner.Plan(
                manifest,
                index,
                PlannerStrategyKind.GreedyCostAware,
                budget.CoalescingGapBudgetBytes,
                budget.PackTargetBytes);

            bool mitigationActive = guardrail.Observe(preRepackPlan.ChunksPerFetchedRange);

            // Policy C (Repack-Only) and Policy D (Bounded Hybrid): run maintenance repack at milestone or guardrail trigger.
            bool isRepackMilestone = ((vIdx + 1) % budget.RepackIntervalVersions == 0) || (vIdx == workload.Versions.Length - 1);
            bool shouldRepack = policy is PlacementPolicyKind.RepackOnlyC or PlacementPolicyKind.BoundedHybridD
                                && vIdx > 0
                                && (isRepackMilestone || mitigationActive)
                                && preRepackPlan.ChunksPerFetchedRange < budget.RepackHotVersionFragmentationThreshold;

            if (shouldRepack)
            {
                // First collapse older useless alternates from previous repack generation (keeping >= 1 active copy!)
                // so RepackOnlyC / BoundedHybridD never accumulate stale alternates across superseded versions.
                if (lastRepackPackOrdinals.Count > 0)
                {
                    var allReachable = new HashSet<ChunkObjectKey>();
                    for (int rv = 0; rv <= vIdx; rv++)
                    {
                        foreach (ManifestEntry re in workload.Versions[rv].Entries)
                        {
                            allReachable.Add(re.Key);
                        }
                    }

                    foreach (int oldRepackPack in lastRepackPackOrdinals)
                    {
                        if (index.TryRetirePack(oldRepackPack, allReachable, out int deactivated) && deactivated > 0)
                        {
                            store.MarkPackRetired(oldRepackPack);
                        }
                    }

                    lastRepackPackOrdinals.Clear();
                    IndexFootprintSnapshot postRetire = index.ComputeFootprint();
                    extraPhysicalBytesWritten = Math.Max(0, postRetire.TotalActiveStoredChunkBytes - postRetire.UniqueLogicalBytes);
                }

                // Scatter-aware tail-pack consolidation:
                // Group the current version's planned unique chunks by pack and rank packs from
                // LOWEST contribution (fewest bytes/chunks) upward. Moving all chunks from the
                // sparsest tail packs into one contiguous repack pack eliminates entire packs
                // and entire remote range requests per byte of extra storage spent!
                ReconstructionPlan freshPreRepack = ReconstructionPlanner.Plan(
                    manifest,
                    index,
                    PlannerStrategyKind.GreedyCostAware,
                    budget.CoalescingGapBudgetBytes,
                    budget.PackTargetBytes);

                long repackBudgetRemaining = Math.Max(0, dynamicMaxExtraBytes - extraPhysicalBytesWritten);
                var packChunks = new Dictionary<int, List<(int ManifestOrder, ChunkObjectKey Key, long Length)>>();
                var seenForRepack = new HashSet<ChunkObjectKey>();
                foreach (PlannedChunkFetch fetch in freshPreRepack.Assignments)
                {
                    if (!seenForRepack.Add(fetch.Key))
                    {
                        continue;
                    }

                    if (!packChunks.TryGetValue(fetch.Location.PackOrdinal, out List<(int, ChunkObjectKey, long)>? list))
                    {
                        list = new List<(int, ChunkObjectKey, long)>();
                        packChunks.Add(fetch.Location.PackOrdinal, list);
                    }

                    list.Add((fetch.ManifestEntryIndex, fetch.Key, fetch.Location.RawLength));
                }

                // Select whole sparse packs (smallest total bytes first) that fit inside repackBudgetRemaining.
                var selectedForRepack = new List<(int ManifestOrder, ChunkObjectKey Key)>();
                long plannedBytes = 0;
                foreach (KeyValuePair<int, List<(int ManifestOrder, ChunkObjectKey Key, long Length)>> kvp in
                    packChunks.OrderBy(kv => kv.Value.Sum(x => x.Length)).ThenBy(kv => kv.Value.Count).ThenBy(kv => kv.Key))
                {
                    // Never repack the single largest pack if only 1 pack would remain anyway.
                    if (packChunks.Count <= 1)
                    {
                        break;
                    }

                    List<(int ManifestOrder, ChunkObjectKey Key, long Length)> items = kvp.Value;
                    bool allUnderCopyCap = items.All(item => index.CountActiveLocations(item.Key) < 1 + budget.MaxAlternateCopiesPerChunk);
                    if (!allUnderCopyCap)
                    {
                        continue;
                    }

                    long packNeedBytes = items.Sum(x => x.Length);
                    if (plannedBytes + packNeedBytes <= repackBudgetRemaining)
                    {
                        foreach (var item in items)
                        {
                            selectedForRepack.Add((item.ManifestOrder, item.Key));
                        }

                        plannedBytes += packNeedBytes;
                    }
                }

                // Write selected chunks in target manifest order into contiguous repack pack(s).
                if (selectedForRepack.Count > 1)
                {
                    selectedForRepack.Sort(static (a, b) => a.ManifestOrder.CompareTo(b.ManifestOrder));
                    int startPackCount = store.Packs.Count;
                    foreach ((_, ChunkObjectKey key) in selectedForRepack)
                    {
                        byte[] payload = workload.ChunkPayloads[key];
                        PhysicalLocation loc = await store.AppendChunkAsync(key, payload, role: "repack", cancellationToken)
                            .ConfigureAwait(false);
                        if (index.AddLocation(key, loc))
                        {
                            maintenanceRepackBytesRead += payload.Length;
                            maintenanceRepackBytesWritten += payload.Length;
                            extraPhysicalBytesWritten += payload.Length;
                            repackChunksWritten++;
                        }
                    }

                    await store.SealOpenPackAsync(cancellationToken).ConfigureAwait(false);
                    for (int pIdx = startPackCount; pIdx < store.Packs.Count; pIdx++)
                    {
                        lastRepackPackOrdinals.Add(store.Packs[pIdx].PackOrdinal);
                    }
                }
            }

            // Measure final post-step plan for this version.
            ReconstructionPlan postPlan = ReconstructionPlanner.Plan(
                manifest,
                index,
                PlannerStrategyKind.GreedyCostAware,
                budget.CoalescingGapBudgetBytes,
                budget.PackTargetBytes);

            IndexFootprintSnapshot footprint = index.ComputeFootprint();
            long activePackBytes = store.TotalActivePhysicalPackBytes;
            long actualExtraBytes = Math.Max(0, footprint.TotalActiveStoredChunkBytes - footprint.UniqueLogicalBytes);
            double extraPct = footprint.UniqueLogicalBytes > 0
                ? (double)actualExtraBytes / footprint.UniqueLogicalBytes * 100.0
                : 0.0;
            double logicalDedupRatio = footprint.UniqueLogicalBytes > 0
                ? (double)cumulativeLogicalBytes / footprint.UniqueLogicalBytes
                : 1.0;
            double physicalDedupRatio = activePackBytes > 0
                ? (double)cumulativeLogicalBytes / activePackBytes
                : 1.0;

            trajectory.Add(new VersionTrajectoryPoint(
                VersionIndex: manifest.VersionIndex,
                CumulativeLogicalBytes: cumulativeLogicalBytes,
                CumulativeUniqueLogicalBytes: footprint.UniqueLogicalBytes,
                ActivePhysicalPackBytes: activePackBytes,
                ExtraPhysicalBytes: actualExtraBytes,
                ExtraPhysicalPct: extraPct,
                LogicalDedupRatio: logicalDedupRatio,
                PhysicalDedupRatio: physicalDedupRatio,
                ActivePacks: store.ActivePackCount,
                ActiveUniqueChunks: footprint.ActiveUniqueLogicalChunks,
                ActivePhysicalCopies: footprint.ActivePhysicalCopies,
                AlternateCopies: footprint.ActiveAlternateCopies,
                PrimaryIndexBytes: footprint.PrimaryIndexBytes,
                AlternateIndexBytes: footprint.AlternateIndexBytes,
                AlternateIndexOverheadPct: footprint.AlternateIndexOverheadPct,
                PacksPerReconstruction: postPlan.PacksPerReconstruction,
                PackFanout: postPlan.PackFanout,
                PhysicalRangeCount: postPlan.PhysicalRangeCount,
                CoalescedRangeCount: postPlan.CoalescedRangeCount,
                CoalescingGapBytes: postPlan.CoalescingGapBytes,
                CoalescingWasteBytes: postPlan.CoalescingWasteBytes,
                ChunksPerContiguousRange: postPlan.ChunksPerContiguousRange,
                MeanContiguousRunChunks: postPlan.MeanContiguousRunChunks,
                MedianContiguousRunChunks: postPlan.MedianContiguousRunChunks,
                P95ContiguousRunChunks: postPlan.P95ContiguousRunChunks,
                RangesPerPack: postPlan.RangesPerPack,
                ChunksPerFetchedRange: postPlan.ChunksPerFetchedRange,
                FetchedBytes: postPlan.FetchedBytes,
                FetchedToLogicalRatio: postPlan.FetchedToLogicalRatio,
                GuardrailMitigationActive: guardrail.IsMitigationActive,
                CumulativeRepackBytesRead: maintenanceRepackBytesRead,
                CumulativeRepackBytesWritten: maintenanceRepackBytesWritten,
                RemoteProjections: postPlan.RemoteProjections));
        }

        // Final version comparisons across all 4 planner strategies.
        LogicalVersionManifest finalVersion = workload.Versions[^1];
        var plannerSummaries = new List<PlannerComparisonSummary>();
        ReconstructionPlan? greedyFinalPlan = null;

        foreach (PlannerStrategyKind strat in Enum.GetValues<PlannerStrategyKind>())
        {
            ReconstructionPlan plan = ReconstructionPlanner.Plan(
                finalVersion,
                index,
                strat,
                budget.CoalescingGapBudgetBytes,
                budget.PackTargetBytes);

            if (strat == PlannerStrategyKind.GreedyCostAware)
            {
                greedyFinalPlan = plan;
            }

            plannerSummaries.Add(new PlannerComparisonSummary(
                strat,
                plan.PacksPerReconstruction,
                plan.PackFanout,
                plan.PhysicalRangeCount,
                plan.CoalescedRangeCount,
                plan.CoalescingGapBytes,
                plan.CoalescingWasteBytes,
                plan.ChunksPerContiguousRange,
                plan.ChunksPerFetchedRange,
                plan.FetchedBytes,
                plan.FetchedToLogicalRatio,
                plan.PrimaryLocationsUsed,
                plan.AlternateLocationsUsed,
                plan.RemoteProjections));
        }

        // Verify physical-location-order independence: shuffling primary vs alternate order must produce
        // the EXACT same GreedyCostAware plan (same packs, same coalesced ranges, same fetched bytes)!
        SparseLocationIndex shuffled = index.CreateShuffledOrderClone(seed: 146_999);
        ReconstructionPlan shuffledGreedy = ReconstructionPlanner.Plan(
            finalVersion,
            shuffled,
            PlannerStrategyKind.GreedyCostAware,
            budget.CoalescingGapBudgetBytes,
            budget.PackTargetBytes);

        bool shuffledIdentical = greedyFinalPlan is not null &&
                                 greedyFinalPlan.PacksPerReconstruction == shuffledGreedy.PacksPerReconstruction &&
                                 greedyFinalPlan.CoalescedRangeCount == shuffledGreedy.CoalescedRangeCount &&
                                 greedyFinalPlan.FetchedBytes == shuffledGreedy.FetchedBytes &&
                                 greedyFinalPlan.Assignments.Length == shuffledGreedy.Assignments.Length &&
                                 greedyFinalPlan.Assignments.Zip(shuffledGreedy.Assignments).All(pair =>
                                     pair.First.Location.PackOrdinal == pair.Second.Location.PackOrdinal &&
                                     pair.First.Location.FrameOrdinal == pair.Second.Location.FrameOrdinal);

        // Verify destructive derived-index rebuild from real P0 packs on disk via RawPackRebuilder!
        (_, SparseLocationIndex rebuiltIndex) = await store.RebuildActiveIndexFromPacksAsync(cancellationToken)
            .ConfigureAwait(false);
        IndexFootprintSnapshot liveFootprint = index.ComputeFootprint();
        IndexFootprintSnapshot rebuiltFootprint = rebuiltIndex.ComputeFootprint();
        ReconstructionPlan rebuiltGreedy = ReconstructionPlanner.Plan(
            finalVersion,
            rebuiltIndex,
            PlannerStrategyKind.GreedyCostAware,
            budget.CoalescingGapBudgetBytes,
            budget.PackTargetBytes);

        bool rebuiltExactParity =
            liveFootprint.ActiveUniqueLogicalChunks == rebuiltFootprint.ActiveUniqueLogicalChunks &&
            liveFootprint.ActivePhysicalCopies == rebuiltFootprint.ActivePhysicalCopies &&
            greedyFinalPlan is not null &&
            rebuiltGreedy.PacksPerReconstruction == greedyFinalPlan.PacksPerReconstruction &&
            rebuiltGreedy.CoalescedRangeCount == greedyFinalPlan.CoalescedRangeCount &&
            rebuiltGreedy.FetchedBytes == greedyFinalPlan.FetchedBytes;

        // Run real disk restore benchmark (with full CRC32C + ChunkId + FileDigest verification)!
        RestoreBenchmarkResult? restoreBench = null;
        if (runLocalRestoreBenchmark && greedyFinalPlan is not null)
        {
            restoreBench = await store.ExecuteAndBenchmarkRestoreAsync(
                finalVersion,
                greedyFinalPlan,
                warmupRuns: restoreWarmupRuns,
                measuredSamples: restoreMeasuredSamples,
                cancellationToken).ConfigureAwait(false);
        }

        long finalExtraBytes = Math.Max(0, liveFootprint.TotalActiveStoredChunkBytes - liveFootprint.UniqueLogicalBytes);
        double finalExtraPct = liveFootprint.UniqueLogicalBytes > 0
            ? (double)finalExtraBytes / liveFootprint.UniqueLogicalBytes * 100.0
            : 0.0;
        long finalPackBytes = store.TotalActivePhysicalPackBytes;

        long allowedExtraBytes = Math.Min(
            budget.MaxExtraPhysicalBytes,
            (long)(liveFootprint.UniqueLogicalBytes * budget.MaxExtraPhysicalRatio));

        bool budgetSatisfied = policy == PlacementPolicyKind.StrictDedupA
            ? finalExtraBytes == 0 && liveFootprint.MaxCopiesPerChunk <= 1
            : liveFootprint.MaxCopiesPerChunk <= 1 + budget.MaxAlternateCopiesPerChunk &&
              finalExtraBytes <= allowedExtraBytes + 256 * 1024; // allow at most 1 chunk boundary rounding

        return new PolicyRunSummary(
            WorkloadId: workload.WorkloadId,
            HashSuite: workload.HashSuite.Value,
            Policy: policy,
            PackTargetBytes: budget.PackTargetBytes,
            BudgetExtraRatio: budget.MaxExtraPhysicalRatio,
            BudgetMaxAlternates: budget.MaxAlternateCopiesPerChunk,
            TotalLogicalBytesAcrossVersions: cumulativeLogicalBytes,
            UniqueLogicalBytes: liveFootprint.UniqueLogicalBytes,
            FinalActivePhysicalPackBytes: finalPackBytes,
            FinalExtraPhysicalBytes: finalExtraBytes,
            FinalExtraPhysicalPct: finalExtraPct,
            LogicalDedupRatio: liveFootprint.UniqueLogicalBytes > 0 ? (double)cumulativeLogicalBytes / liveFootprint.UniqueLogicalBytes : 1.0,
            PhysicalDedupRatio: finalPackBytes > 0 ? (double)cumulativeLogicalBytes / finalPackBytes : 1.0,
            UniqueLogicalChunks: liveFootprint.ActiveUniqueLogicalChunks,
            PhysicalCopies: liveFootprint.ActivePhysicalCopies,
            SingleLocationChunks: liveFootprint.SingleLocationChunks,
            TwoLocationChunks: liveFootprint.TwoLocationChunks,
            ThreePlusLocationChunks: liveFootprint.ThreePlusLocationChunks,
            MaxCopiesPerChunk: liveFootprint.MaxCopiesPerChunk,
            PrimaryIndexBytes: liveFootprint.PrimaryIndexBytes,
            AlternateIndexBytes: liveFootprint.AlternateIndexBytes,
            AlternateIndexOverheadPct: liveFootprint.AlternateIndexOverheadPct,
            MaintenanceRepackBytesRead: maintenanceRepackBytesRead,
            MaintenanceRepackBytesWritten: maintenanceRepackBytesWritten,
            IngestDuplicatesWritten: ingestDuplicatesWritten,
            RepackChunksWritten: repackChunksWritten,
            GuardrailTransitionCount: guardrail.Transitions.Count,
            BudgetInvariantSatisfied: budgetSatisfied,
            ShuffledOrderGreedyPlanIdentical: shuffledIdentical,
            RebuiltIndexExactParity: rebuiltExactParity,
            VersionTrajectory: trajectory.ToArray(),
            FinalVersionPlannerComparisons: plannerSummaries.ToArray(),
            LocalRestoreBenchmark: restoreBench);
    }
}
