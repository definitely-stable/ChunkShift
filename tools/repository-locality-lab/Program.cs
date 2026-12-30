using System.Globalization;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Serialization;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.LocalityLab;

internal static class Program
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        Converters = { new JsonStringEnumConverter() },
    };

    private static readonly HashSuiteId[] AllSuites =
    [
        HashSuiteIds.Blake3256V1,
        HashSuiteIds.Sha256V1,
    ];

    private static readonly PlacementPolicyKind[] AllPolicies =
    [
        PlacementPolicyKind.StrictDedupA,
        PlacementPolicyKind.IngestWindowB,
        PlacementPolicyKind.RepackOnlyC,
        PlacementPolicyKind.BoundedHybridD,
    ];

    public static async Task<int> Main(string[] args)
    {
        bool selfTest = args.Contains("--self-test", StringComparer.OrdinalIgnoreCase);
        bool runExperiment = args.Contains("--run-experiment", StringComparer.OrdinalIgnoreCase);
        string outputDir = GetArg(args, "--output") ?? Path.Combine(Path.GetTempPath(), "chunkshift-locality-lab");
        string scale = GetArg(args, "--scale") ?? "full";
        int samples = int.TryParse(GetArg(args, "--samples"), NumberStyles.Integer, CultureInfo.InvariantCulture, out int s) ? s : 7;
        string? retainPacksDir = GetArg(args, "--retain-packs");

        if (!selfTest && !runExperiment)
        {
            Console.WriteLine("Usage: ChunkShift.Repository.LocalityLab [--self-test] [--run-experiment --output <dir> --scale <fast|full> --samples <N> --retain-packs <dir>]");
            return 1;
        }

        if (selfTest)
        {
            await RunSelfTestAsync().ConfigureAwait(false);
        }

        if (runExperiment)
        {
            await RunFullExperimentAsync(outputDir, scale, samples, retainPacksDir).ConfigureAwait(false);
        }

        return 0;
    }

    private static async Task RunSelfTestAsync()
    {
        Console.WriteLine("[REPO-LOC-001] Running self-test...");
        string tempRoot = Path.Combine(Path.GetTempPath(), $"chunkshift-loc-selftest-{Guid.NewGuid():N}");
        try
        {
            foreach (HashSuiteId suite in AllSuites)
            {
                WorkloadSuiteData wl = await WorkloadGenerator.GenerateAsync(
                    "db-vm-image",
                    suite,
                    versionCount: 4,
                    baseSizeBytes: 1024 * 1024).ConfigureAwait(false);

                foreach (PlacementPolicyKind policy in AllPolicies)
                {
                    string pDir = Path.Combine(tempRoot, $"{suite.Value}-{policy}");
                    PolicyRunSummary summary = await PlacementSimulator.RunPolicyAsync(
                        wl,
                        policy,
                        PlacementBudget.DefaultLab(packTargetBytes: 512 * 1024),
                        pDir,
                        runLocalRestoreBenchmark: true,
                        restoreWarmupRuns: 1,
                        restoreMeasuredSamples: 2).ConfigureAwait(false);

                    if (!summary.ShuffledOrderGreedyPlanIdentical ||
                        !summary.RebuiltIndexExactParity ||
                        summary.LocalRestoreBenchmark is not { ExactDigestMatch: true } ||
                        !summary.BudgetInvariantSatisfied)
                    {
                        throw new InvalidOperationException(
                            $"Self-test invariant failed for {suite.Value}/{policy}: " +
                            $"shuffled={summary.ShuffledOrderGreedyPlanIdentical}, rebuilt={summary.RebuiltIndexExactParity}, " +
                            $"digest={summary.LocalRestoreBenchmark?.ExactDigestMatch}, budget={summary.BudgetInvariantSatisfied}");
                    }
                }

                GcInvariantSuiteReport gcReport = GcReachabilityModel.RunFullInvariantSuite(wl);
                if (!gcReport.AllPassed)
                {
                    throw new InvalidOperationException($"Self-test GC invariant suite failed for {suite.Value}.");
                }
            }

            Console.WriteLine("[REPO-LOC-001] Self-test PASS (BLAKE3 + SHA-256, Policies A/B/C/D, Planners, Rebuild, GC invariants).");
        }
        finally
        {
            if (Directory.Exists(tempRoot))
            {
                Directory.Delete(tempRoot, recursive: true);
            }
        }
    }

    private static async Task RunFullExperimentAsync(string outputDir, string scale, int measuredSamples, string? retainPacksDir)
    {
        Directory.CreateDirectory(outputDir);
        bool isFast = string.Equals(scale, "fast", StringComparison.OrdinalIgnoreCase);
        int versionCount = isFast ? 5 : 8;
        int baseSizeBytes = isFast ? 2 * 1024 * 1024 : 4 * 1024 * 1024;
        long defaultPackTargetBytes = isFast ? 512 * 1024 : 1024 * 1024;
        int warmupRuns = 2;

        string scratchRoot = Path.Combine(Path.GetTempPath(), $"chunkshift-loc-exp-{Guid.NewGuid():N}");
        Directory.CreateDirectory(scratchRoot);

        try
        {
            Console.WriteLine($"[REPO-LOC-001] Generating {WorkloadGenerator.AllWorkloadIds.Length} workloads x {AllSuites.Length} suites (versions={versionCount}, baseSize={baseSizeBytes / (1024 * 1024)} MiB, packTarget={defaultPackTargetBytes / 1024} KiB)...");

            var workloads = new List<WorkloadSuiteData>();
            foreach (string wlId in WorkloadGenerator.AllWorkloadIds)
            {
                foreach (HashSuiteId suite in AllSuites)
                {
                    WorkloadSuiteData wl = await WorkloadGenerator.GenerateAsync(wlId, suite, versionCount, baseSizeBytes)
                        .ConfigureAwait(false);
                    workloads.Add(wl);
                }
            }

            // 1. Primary scorecard matrix: 5 workloads x 2 suites x 4 policies.
            var policySummaries = new List<PolicyRunSummary>();
            var retainedPackList = new List<object>();

            foreach (WorkloadSuiteData wl in workloads)
            {
                foreach (PlacementPolicyKind policy in AllPolicies)
                {
                    string packDir = Path.Combine(scratchRoot, $"{wl.WorkloadId}_{wl.HashSuite.Value}_{policy}");
                    PlacementBudget budget = PlacementBudget.DefaultLab(defaultPackTargetBytes);

                    PolicyRunSummary summary = await PlacementSimulator.RunPolicyAsync(
                        wl,
                        policy,
                        budget,
                        packDir,
                        runLocalRestoreBenchmark: true,
                        restoreWarmupRuns: warmupRuns,
                        restoreMeasuredSamples: measuredSamples).ConfigureAwait(false);

                    policySummaries.Add(summary);

                    // Retain a sample set of real P0 packs for independent Python binary verification.
                    if (retainPacksDir is not null &&
                        wl.WorkloadId == "db-vm-image" &&
                        policy is PlacementPolicyKind.StrictDedupA or PlacementPolicyKind.BoundedHybridD)
                    {
                        string destSub = Path.Combine(retainPacksDir, $"{wl.WorkloadId}_{wl.HashSuite.Value}_{policy}");
                        Directory.CreateDirectory(destSub);
                        foreach (string srcFile in Directory.GetFiles(packDir, "*.cspack0"))
                        {
                            string dstFile = Path.Combine(destSub, Path.GetFileName(srcFile));
                            File.Copy(srcFile, dstFile, overwrite: true);
                            retainedPackList.Add(new
                            {
                                workloadId = wl.WorkloadId,
                                hashSuite = wl.HashSuite.Value,
                                policy = policy.ToString(),
                                relativePath = Path.GetRelativePath(retainPacksDir, dstFile).Replace('\\', '/'),
                                fileBytes = new FileInfo(dstFile).Length,
                            });
                        }
                    }

                    Console.WriteLine(
                        $"  {wl.WorkloadId,-19} | {wl.HashSuite.Value,-14} | {policy,-14} | " +
                        $"Packs={summary.VersionTrajectory[^1].PacksPerReconstruction,2} | " +
                        $"Ranges={summary.VersionTrajectory[^1].CoalescedRangeCount,3} | " +
                        $"Ch/Rng={summary.VersionTrajectory[^1].ChunksPerFetchedRange,5:F2} | " +
                        $"Extra={summary.FinalExtraPhysicalPct,5:F2}% | " +
                        $"RestoreP50={summary.LocalRestoreBenchmark?.P50ThroughputMBps ?? 0,7:F1} MB/s");
                }
            }

            // 2. Budget sweep on db-vm-image & game-pak (BLAKE3) for Policy D: MaxExtraPhysicalRatio = 2%, 5%, 10%, 15%, 25%.
            var budgetSweep = new List<PolicyRunSummary>();
            double[] ratios = [0.02, 0.05, 0.10, 0.15, 0.25];
            foreach (string wlId in new[] { "db-vm-image", "game-pak" })
            {
                WorkloadSuiteData wl = workloads.First(w => w.WorkloadId == wlId && w.HashSuite == HashSuiteIds.Blake3256V1);
                foreach (double ratio in ratios)
                {
                    string packDir = Path.Combine(scratchRoot, $"sweep_{wlId}_{ratio:F2}");
                    PlacementBudget b = PlacementBudget.DefaultLab(defaultPackTargetBytes) with { MaxExtraPhysicalRatio = ratio };
                    PolicyRunSummary res = await PlacementSimulator.RunPolicyAsync(
                        wl,
                        PlacementPolicyKind.BoundedHybridD,
                        b,
                        packDir,
                        runLocalRestoreBenchmark: false,
                        restoreWarmupRuns: 0,
                        restoreMeasuredSamples: 0).ConfigureAwait(false);
                    budgetSweep.Add(res);
                }
            }

            // 3. Pack-target sensitivity sweep on db-vm-image (BLAKE3): 512 KiB, 1 MiB, 2 MiB, 4 MiB.
            var packSizeSweep = new List<PolicyRunSummary>();
            long[] packTargets = [512 * 1024, 1024 * 1024, 2 * 1024 * 1024, 4 * 1024 * 1024];
            WorkloadSuiteData dbBlake3 = workloads.First(w => w.WorkloadId == "db-vm-image" && w.HashSuite == HashSuiteIds.Blake3256V1);
            foreach (long pt in packTargets)
            {
                foreach (PlacementPolicyKind pol in new[] { PlacementPolicyKind.StrictDedupA, PlacementPolicyKind.BoundedHybridD })
                {
                    string packDir = Path.Combine(scratchRoot, $"packsize_{pt}_{pol}");
                    PlacementBudget b = PlacementBudget.DefaultLab(pt);
                    PolicyRunSummary res = await PlacementSimulator.RunPolicyAsync(
                        dbBlake3,
                        pol,
                        b,
                        packDir,
                        runLocalRestoreBenchmark: false,
                        restoreWarmupRuns: 0,
                        restoreMeasuredSamples: 0).ConfigureAwait(false);
                    packSizeSweep.Add(res);
                }
            }

            // 4. Interaction with compression matrix (real ZstdSharp raw / per-chunk / group-4 / group-16).
            Console.WriteLine("[REPO-LOC-001] Running interaction-with-compression study (ZstdSharp)...");
            WorkloadSuiteData[] compWorkloads = workloads
                .Where(w => w.WorkloadId is "game-pak" or "db-vm-image" or "incompressible-ctrl")
                .ToArray();
            CompressionInteractionReport compReport = CompressionInteractionStudy.Run(compWorkloads, defaultPackTargetBytes);

            // 5. GC / Repack reachability invariant proof suite (both suites!).
            Console.WriteLine("[REPO-LOC-001] Running GC/Repack reachability invariant proof suite...");
            var gcReports = new Dictionary<string, GcInvariantSuiteReport>();
            foreach (HashSuiteId suite in AllSuites)
            {
                WorkloadSuiteData wl = workloads.First(w => w.WorkloadId == "db-vm-image" && w.HashSuite == suite);
                gcReports[suite.Value] = GcReachabilityModel.RunFullInvariantSuite(wl);
            }

            // Write durable machine-readable JSON artifacts.
            var metadata = new
            {
                experimentId = "REPO-LOC-001",
                issue = 146,
                timestampUtc = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture),
                scale,
                versionCount,
                baseSizeBytes,
                defaultPackTargetBytes,
                measuredSamples,
                warmupRuns,
                os = RuntimeInformation.OSDescription,
                arch = RuntimeInformation.ProcessArchitecture.ToString(),
                framework = RuntimeInformation.FrameworkDescription,
                remoteCostProfiles = RemoteCostProfile.StandardProfiles,
                encodingCostParameters = EncodingCostParameters.Default,
                corpusDigests = workloads.Select(w => new
                {
                    workloadId = w.WorkloadId,
                    hashSuite = w.HashSuite.Value,
                    corpusDigestHex = w.CorpusDigestHex,
                    versions = w.Versions.Select(v => new
                    {
                        v.VersionIndex,
                        v.LogicalBytes,
                        chunkCount = v.Entries.Length,
                        fileDigestHex = v.FileDigest.ToHexLower(),
                    }),
                }),
            };

            await File.WriteAllTextAsync(
                Path.Combine(outputDir, "metadata.json"),
                JsonSerializer.Serialize(metadata, JsonOptions)).ConfigureAwait(false);

            await File.WriteAllTextAsync(
                Path.Combine(outputDir, "scorecard.json"),
                JsonSerializer.Serialize(new
                {
                    primaryMatrix = policySummaries,
                    budgetSweep,
                    packSizeSweep,
                }, JsonOptions)).ConfigureAwait(false);

            await File.WriteAllTextAsync(
                Path.Combine(outputDir, "compression-interaction.json"),
                JsonSerializer.Serialize(compReport, JsonOptions)).ConfigureAwait(false);

            await File.WriteAllTextAsync(
                Path.Combine(outputDir, "gc-invariants.json"),
                JsonSerializer.Serialize(gcReports, JsonOptions)).ConfigureAwait(false);

            if (retainPacksDir is not null)
            {
                await File.WriteAllTextAsync(
                    Path.Combine(retainPacksDir, "retained-packs.json"),
                    JsonSerializer.Serialize(retainedPackList, JsonOptions)).ConfigureAwait(false);
            }

            Console.WriteLine($"[REPO-LOC-001] Experiment complete. JSON evidence written to {outputDir}");
        }
        finally
        {
            if (Directory.Exists(scratchRoot))
            {
                Directory.Delete(scratchRoot, recursive: true);
            }
        }
    }

    private static string? GetArg(string[] args, string name)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (string.Equals(args[i], name, StringComparison.OrdinalIgnoreCase))
            {
                return args[i + 1];
            }
        }

        return null;
    }
}
