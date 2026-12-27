using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.LocalityLab.Tests;

public sealed class LocalityLabTests
{
    private static ChunkObjectKey MakeKey(HashSuiteId suite, byte seed)
    {
        byte[] raw = new byte[32];
        for (int i = 0; i < 32; i++)
        {
            raw[i] = (byte)(seed * 31 + i);
        }

        return new ChunkObjectKey(suite, new ChunkId(Hash256.FromBytes(raw)));
    }

    private static PhysicalLocation MakeLoc(
        int pack,
        int frame,
        long offset,
        long rawLen = 65536,
        long storedLen = 65536,
        PhysicalEncodingKind encoding = PhysicalEncodingKind.Raw,
        int groupId = -1,
        long groupStored = 0,
        long groupDecoded = 0) =>
        new(
            PackOrdinal: pack,
            FrameOrdinal: frame,
            PhysicalOffset: offset,
            RawLength: rawLen,
            StoredLength: storedLen,
            Encoding: encoding,
            GroupId: groupId,
            GroupStoredLength: groupStored > 0 ? groupStored : storedLen,
            GroupDecodedLength: groupDecoded > 0 ? groupDecoded : rawLen,
            DictionaryId: -1,
            DictionaryStoredLength: 0,
            PhysicalChecksum: 0);

    [Fact]
    public void SparseLocationIndexZeroAlternateOverheadForSingleLocationChunks()
    {
        var index = new SparseLocationIndex();
        for (int i = 0; i < 100; i++)
        {
            bool wasAlt = index.AddLocation(MakeKey(HashSuiteIds.Blake3256V1, (byte)i), MakeLoc(0, i, 64 + i * 65536L));
            Assert.False(wasAlt);
        }

        IndexFootprintSnapshot fp = index.ComputeFootprint();
        Assert.Equal(100, fp.ActiveUniqueLogicalChunks);
        Assert.Equal(100, fp.ActivePhysicalCopies);
        Assert.Equal(0, fp.ActiveAlternateCopies);
        Assert.Equal(100, fp.SingleLocationChunks);
        Assert.Equal(0, fp.TwoLocationChunks);
        Assert.Equal(0, fp.AlternateIndexBytes);
        Assert.Equal(0.0, fp.AlternateIndexOverheadPct);
        Assert.Equal(100L * SparseLocationIndex.CompactPrimaryRecordBytes, fp.PrimaryIndexBytes);
    }

    [Fact]
    public void SparseLocationIndexPrimaryPromotionAndSafeRetirementPreserveReachability()
    {
        var index = new SparseLocationIndex();
        ChunkObjectKey keyA = MakeKey(HashSuiteIds.Sha256V1, 1);
        ChunkObjectKey keyB = MakeKey(HashSuiteIds.Sha256V1, 2);

        index.AddLocation(keyA, MakeLoc(pack: 0, frame: 0, offset: 64));
        index.AddLocation(keyB, MakeLoc(pack: 0, frame: 1, offset: 64 + 65536));
        Assert.True(index.AddLocation(keyA, MakeLoc(pack: 1, frame: 0, offset: 64)));

        var reachable = new HashSet<ChunkObjectKey> { keyA, keyB };

        // Pack 0 holds the ONLY active copy of keyB -> safe GC MUST refuse retirement.
        Assert.False(index.TryRetirePack(packOrdinal: 0, reachable, out _));
        Assert.Equal(2, index.CountActiveLocations(keyA));
        Assert.Equal(1, index.CountActiveLocations(keyB));

        // Pack 1 holds only an alternate copy of keyA -> independently collectable!
        Assert.True(index.TryRetirePack(packOrdinal: 1, reachable, out int deactivated));
        Assert.Equal(1, deactivated);
        Assert.Equal(1, index.CountActiveLocations(keyA));

        // Add alternate back in pack 2, promote to primary, verify primary moved without changing key.
        Assert.True(index.AddLocation(keyA, MakeLoc(pack: 2, frame: 0, offset: 64)));
        Assert.True(index.TryPromoteLocationToPrimary(keyA, packOrdinal: 2, frameOrdinal: 0));
        Assert.True(index.TryGetPrimary(keyA, out PhysicalLocation promoted));
        Assert.Equal(2, promoted.PackOrdinal);

        // Safe single-location deactivation refuses to delete last copy of keyB.
        Assert.False(index.TryDeactivateLocation(keyB, packOrdinal: 0, frameOrdinal: 1, allowDeletingLastActive: false));
        Assert.Equal(1, index.CountActiveLocations(keyB));
    }

    [Fact]
    public void FragmentationGuardrailHysteresisPreventsBorderlineOscillation()
    {
        var guardrail = new FragmentationGuardrail(enterThreshold: 6.0, exitThreshold: 10.0, windowSize: 2);

        Assert.False(guardrail.Observe(12.0));
        Assert.False(guardrail.Observe(8.0)); // rolling = 10.0 -> still off
        Assert.False(guardrail.Observe(5.0)); // rolling = 6.5 -> still off
        Assert.True(guardrail.Observe(5.0));  // rolling = 5.0 < 6.0 -> enters mitigation

        // Borderline values between 6.0 and 10.0 must NOT toggle mitigation off!
        Assert.True(guardrail.Observe(8.0));  // rolling = 6.5
        Assert.True(guardrail.Observe(9.0));  // rolling = 8.5
        Assert.True(guardrail.Observe(9.5));  // rolling = 9.25

        // Only >= 10.0 exits mitigation.
        Assert.False(guardrail.Observe(11.0)); // rolling = 10.25 >= 10.0 -> exits
        Assert.Equal(2, guardrail.Transitions.Count);
    }

    [Fact]
    public void FragmentationGuardrailCandidateGateEnforcesBudgetsAndRejectsUnjustifiedDuplicates()
    {
        // Reject when MaxAlternateCopiesPerChunk cap reached.
        CandidateCostDecision capReached = FragmentationGuardrail.EvaluateDuplicateCandidate(
            chunkStoredBytes: 65536,
            expectedRequestsAvoided: 2,
            expectedPackFanoutReduction: 1.0,
            readAmpBytesAvoided: 0,
            expectedFutureReads: 5.0,
            currentCopiesForChunk: 2,
            maxAlternateCopiesPerChunk: 1,
            currentExtraPhysicalBytes: 0,
            maxExtraPhysicalBytes: 1024 * 1024);
        Assert.False(capReached.AdmitDuplicate);

        // Reject when MaxExtraPhysicalBytes budget exhausted.
        CandidateCostDecision budgetExhausted = FragmentationGuardrail.EvaluateDuplicateCandidate(
            chunkStoredBytes: 65536,
            expectedRequestsAvoided: 2,
            expectedPackFanoutReduction: 1.0,
            readAmpBytesAvoided: 0,
            expectedFutureReads: 5.0,
            currentCopiesForChunk: 1,
            maxAlternateCopiesPerChunk: 1,
            currentExtraPhysicalBytes: 1000 * 1024,
            maxExtraPhysicalBytes: 1024 * 1024);
        Assert.False(budgetExhausted.AdmitDuplicate);

        // Reject cold chunk with zero expected avoided requests/read-amp.
        CandidateCostDecision noBenefit = FragmentationGuardrail.EvaluateDuplicateCandidate(
            chunkStoredBytes: 65536,
            expectedRequestsAvoided: 0,
            expectedPackFanoutReduction: 0.0,
            readAmpBytesAvoided: 0,
            expectedFutureReads: 1.0,
            currentCopiesForChunk: 1,
            maxAlternateCopiesPerChunk: 1,
            currentExtraPhysicalBytes: 0,
            maxExtraPhysicalBytes: 1024 * 1024);
        Assert.False(noBenefit.AdmitDuplicate);

        // Admit hot fragmented chunk with clear request + fanout reduction within budget.
        CandidateCostDecision justified = FragmentationGuardrail.EvaluateDuplicateCandidate(
            chunkStoredBytes: 65536,
            expectedRequestsAvoided: 1,
            expectedPackFanoutReduction: 0.5,
            readAmpBytesAvoided: 0,
            expectedFutureReads: 3.0,
            currentCopiesForChunk: 1,
            maxAlternateCopiesPerChunk: 1,
            currentExtraPhysicalBytes: 0,
            maxExtraPhysicalBytes: 1024 * 1024);
        Assert.True(justified.AdmitDuplicate);
    }

    [Fact]
    public void ReconstructionPlannerGreedyExploitsAlternatesAndIsOrderIndependent()
    {
        var index = new SparseLocationIndex();
        var entries = new ManifestEntry[8];
        long logicalOffset = 0;

        for (int i = 0; i < 8; i++)
        {
            ChunkObjectKey key = MakeKey(HashSuiteIds.Blake3256V1, (byte)(i + 10));
            entries[i] = new ManifestEntry(key, i, logicalOffset, 65536);
            logicalOffset += 65536;

            // Primary locations scattered across 8 different packs!
            index.AddLocation(key, MakeLoc(pack: i, frame: 0, offset: 64));
            // Alternate locations all contiguous inside pack 99!
            index.AddLocation(key, MakeLoc(pack: 99, frame: i, offset: 64 + i * 65536L));
        }

        var manifest = new LogicalVersionManifest(
            "unit-scatter",
            VersionIndex: 2,
            HashSuiteIds.Blake3256V1,
            LogicalBytes: logicalOffset,
            FileDigest: Hash256.FromBytes(SHA256.HashData(new byte[16])),
            Entries: entries);

        ReconstructionPlan strictPrimary = ReconstructionPlanner.Plan(manifest, index, PlannerStrategyKind.StrictPrimaryOnly, 65536, 1024 * 1024);
        ReconstructionPlan smallestPack = ReconstructionPlanner.Plan(manifest, index, PlannerStrategyKind.SmallestPackOrdinal, 65536, 1024 * 1024);
        ReconstructionPlan greedy = ReconstructionPlanner.Plan(manifest, index, PlannerStrategyKind.GreedyCostAware, 65536, 1024 * 1024);

        Assert.Equal(8, strictPrimary.PacksPerReconstruction);
        Assert.Equal(8, strictPrimary.CoalescedRangeCount);
        Assert.Equal(8, smallestPack.PacksPerReconstruction);

        // Greedy planner MUST collapse all 8 scattered chunks into 1 contiguous pack & 1 range!
        Assert.Equal(1, greedy.PacksPerReconstruction);
        Assert.Equal(1, greedy.CoalescedRangeCount);
        Assert.Equal(8.0, greedy.ChunksPerFetchedRange);
        Assert.Equal(8, greedy.AlternateLocationsUsed);

        // Shuffling primary vs alternate order must NOT alter greedy plan!
        SparseLocationIndex shuffled = index.CreateShuffledOrderClone(seed: 42);
        ReconstructionPlan greedyShuffled = ReconstructionPlanner.Plan(manifest, shuffled, PlannerStrategyKind.GreedyCostAware, 65536, 1024 * 1024);
        Assert.Equal(greedy.PacksPerReconstruction, greedyShuffled.PacksPerReconstruction);
        Assert.Equal(greedy.CoalescedRangeCount, greedyShuffled.CoalescedRangeCount);
        Assert.Equal(greedy.FetchedBytes, greedyShuffled.FetchedBytes);
    }

    [Fact]
    public void ReconstructionPlannerAvoidsHighReadAmplificationBoundedGroupWhenPerChunkAlternateExists()
    {
        var index = new SparseLocationIndex();
        ChunkObjectKey key = MakeKey(HashSuiteIds.Blake3256V1, 77);

        // Primary is buried in a 16-chunk bounded zstd group (400 KiB stored / 1 MiB decoded to read 1 chunk!).
        index.AddLocation(key, MakeLoc(
            pack: 0,
            frame: 3,
            offset: 64,
            rawLen: 65536,
            storedLen: 25000,
            encoding: PhysicalEncodingKind.ZstdBoundedGroup,
            groupId: 0,
            groupStored: 400_000,
            groupDecoded: 1_048_576));

        // Alternate is an independently decodable per-chunk zstd frame (28 KiB stored / 64 KiB decoded).
        index.AddLocation(key, MakeLoc(
            pack: 1,
            frame: 0,
            offset: 64,
            rawLen: 65536,
            storedLen: 28_000,
            encoding: PhysicalEncodingKind.ZstdPerChunk));

        var manifest = new LogicalVersionManifest(
            "unit-readamp",
            VersionIndex: 3,
            HashSuiteIds.Blake3256V1,
            LogicalBytes: 65536,
            FileDigest: Hash256.FromBytes(SHA256.HashData(new byte[16])),
            Entries: [new ManifestEntry(key, 0, 0, 65536)]);

        ReconstructionPlan strictPrimary = ReconstructionPlanner.Plan(manifest, index, PlannerStrategyKind.StrictPrimaryOnly, 65536, 1024 * 1024);
        ReconstructionPlan greedy = ReconstructionPlanner.Plan(manifest, index, PlannerStrategyKind.GreedyCostAware, 65536, 1024 * 1024);

        Assert.Equal(400_000, strictPrimary.FetchedBytes);
        Assert.Equal(1_048_576, strictPrimary.DecodedBytes);

        Assert.Equal(28_000, greedy.FetchedBytes);
        Assert.Equal(65536, greedy.DecodedBytes);
        Assert.Equal(1, greedy.AlternateLocationsUsed);
    }

    [Theory]
    [InlineData("blake3-256-v1")]
    [InlineData("sha256-v1")]
    public async Task EndToEndMultiVersionPoliciesAndDestructiveRebuildAndGcInvariants(string suiteName)
    {
        HashSuiteId suite = suiteName == "blake3-256-v1" ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        WorkloadSuiteData workload = await WorkloadGenerator.GenerateAsync("db-vm-image", suite, versionCount: 4, baseSizeBytes: 1024 * 1024);

        string tempRoot = Path.Combine(Path.GetTempPath(), $"chunkshift-loc-test-{Guid.NewGuid():N}");
        try
        {
            PlacementPolicyKind[] policies =
            [
                PlacementPolicyKind.StrictDedupA,
                PlacementPolicyKind.IngestWindowB,
                PlacementPolicyKind.RepackOnlyC,
                PlacementPolicyKind.BoundedHybridD,
            ];

            foreach (PlacementPolicyKind policy in policies)
            {
                string dir = Path.Combine(tempRoot, policy.ToString());
                PolicyRunSummary summary = await PlacementSimulator.RunPolicyAsync(
                    workload,
                    policy,
                    PlacementBudget.DefaultLab(packTargetBytes: 512 * 1024),
                    dir,
                    runLocalRestoreBenchmark: true,
                    restoreWarmupRuns: 1,
                    restoreMeasuredSamples: 2);

                Assert.True(summary.BudgetInvariantSatisfied, $"Budget violated for {suiteName}/{policy}");
                Assert.True(summary.ShuffledOrderGreedyPlanIdentical, $"Order independence violated for {suiteName}/{policy}");
                Assert.True(summary.RebuiltIndexExactParity, $"Destructive rebuild parity failed for {suiteName}/{policy}");
                Assert.NotNull(summary.LocalRestoreBenchmark);
                Assert.True(summary.LocalRestoreBenchmark!.ExactDigestMatch, $"Reconstructed FileDigest mismatch for {suiteName}/{policy}");
            }

            // Full GC reachability invariant suite (positive + negative mutation controls).
            GcInvariantSuiteReport gcReport = GcReachabilityModel.RunFullInvariantSuite(workload);
            Assert.True(gcReport.AllPassed, $"GC invariant suite failed for {suiteName}.");
            Assert.Equal(7, gcReport.PositiveCasesPassed);
            Assert.Equal(2, gcReport.NegativeControlsCaught);
        }
        finally
        {
            if (Directory.Exists(tempRoot))
            {
                Directory.Delete(tempRoot, recursive: true);
            }
        }
    }

    [Fact]
    public async Task CompressionInteractionRealZstdAndRawFallbackVerifyAllChunks()
    {
        WorkloadSuiteData dbWl = await WorkloadGenerator.GenerateAsync("db-vm-image", HashSuiteIds.Blake3256V1, versionCount: 3, baseSizeBytes: 1024 * 1024);
        WorkloadSuiteData rndWl = await WorkloadGenerator.GenerateAsync("incompressible-ctrl", HashSuiteIds.Sha256V1, versionCount: 3, baseSizeBytes: 1024 * 1024);

        CompressionInteractionReport report = CompressionInteractionStudy.Run([dbWl, rndWl], packTargetBytes: 512 * 1024);

        Assert.NotEmpty(report.EncodingProfiles);
        Assert.All(report.Comparisons, c => Assert.True(c.AllChunksVerifiedViaZstdAndChunkId));

        // Verify raw fallback protected the incompressible control from expansion.
        EncodingModeStats rndPerChunk = report.EncodingProfiles.Single(e => e.ModeName.Contains("incompressible-ctrl") && e.Encoding == PhysicalEncodingKind.ZstdPerChunk);
        Assert.True(rndPerChunk.CompressionRatio <= 1.0);
        Assert.Equal(rndPerChunk.TotalUniqueChunks, rndPerChunk.RawFallbackChunks);

        // Verify GreedyCostAware achieved lower or equal decoded bytes than StrictPrimaryOnly on Group16 vs PerChunk.
        MixedEncodingPlannerComparison dbStrict = report.Comparisons.Single(c => c.WorkloadId == "db-vm-image" && c.Strategy == PlannerStrategyKind.StrictPrimaryOnly);
        MixedEncodingPlannerComparison dbGreedy = report.Comparisons.Single(c => c.WorkloadId == "db-vm-image" && c.Strategy == PlannerStrategyKind.GreedyCostAware);
        Assert.True(dbGreedy.DecodedBytes <= dbStrict.DecodedBytes);
        Assert.True(dbGreedy.PacksPerReconstruction <= dbStrict.PacksPerReconstruction);
    }
}
