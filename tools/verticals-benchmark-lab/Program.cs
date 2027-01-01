using System.Diagnostics;
using ChunkShift;
using ChunkShift.Patching;

namespace ChunkShift.VerticalsLab;

internal static class Program
{
    private sealed record IdleResult(long VmHwmBytes, string Tfm);

    private sealed record PatchPairResult(
        string Tfm,
        string ProfileId,
        string ProfileFingerprint,
        string HashSuiteId,
        long BaseBytes,
        long TargetBytes,
        long TargetZstdBytes,
        string BaseSha256,
        string TargetSha256,
        string AppliedSha256,
        bool Verified,
        long BaseChunks,
        long TargetChunks,
        long ReusedChunks,
        long ReusedBytes,
        long MissingChunks,
        long MissingBytes,
        long UniqueMissingChunks,
        long UniqueMissingBytes,
        double ReuseRatio,
        long CspBytes,
        long CspPayloadEntries,
        long CspPayloadBytes,
        double SavingsVsFullRatio,
        double SavingsVsZstdRatio,
        double ManifestBaseMs,
        double ManifestTargetMs,
        double PlanMs,
        double CreateMs,
        double ApplyMs,
        long VmHwmBytes);

    private sealed record MeasureCreateResult(
        string Phase,
        string Tfm,
        string ProfileId,
        string ProfileFingerprint,
        string HashSuiteId,
        long BaseBytes,
        long TargetBytes,
        long BaseChunks,
        long TargetChunks,
        long ReusedChunks,
        long ReusedBytes,
        long MissingChunks,
        long MissingBytes,
        long UniqueMissingChunks,
        long UniqueMissingBytes,
        double ReuseRatio,
        long CspBytes,
        long CspPayloadEntries,
        long CspPayloadBytes,
        double SavingsVsFullRatio,
        double ManifestBaseMs,
        double ManifestTargetMs,
        double PlanMs,
        double CreateMs,
        long VmHwmBytes,
        long PeakWorkDirBytes);

    private sealed record MeasureApplyResult(
        string Phase,
        string Tfm,
        bool IsApplied,
        string Failures,
        long OutputBytes,
        string OutputSha256,
        bool Verified,
        double ApplyMs,
        double VerifyShaMs,
        long VmHwmBytes,
        long PeakWorkDirBytes,
        long TotalApplyExtraDiskBytes,
        bool ObservedPendingTemp);

    public static async Task<int> Main(string[] args)
    {
        if (args.Length == 0)
        {
            PrintUsage();
            return 2;
        }

        string command = args[0];
        CliArgs parsed = CliArgs.Parse(args.AsSpan(1));
        CancellationToken cancellationToken = CancellationToken.None;

        switch (command)
        {
            case "idle":
                LabMetrics.WriteJsonStdout(new IdleResult(LabMetrics.ReadVmHwmBytes(), LabMetrics.CurrentTfm));
                return 0;

            case "generate-large":
                await RunGenerateLargeAsync(parsed, cancellationToken).ConfigureAwait(false);
                return 0;

            case "patch-pair":
                await RunPatchPairAsync(parsed, cancellationToken).ConfigureAwait(false);
                return 0;

            case "measure-phase":
                await RunMeasurePhaseAsync(parsed, cancellationToken).ConfigureAwait(false);
                return 0;

            case "bench-dir":
                await RunBenchDirAsync(parsed, cancellationToken).ConfigureAwait(false);
                return 0;

            default:
                LabMetrics.LogStderr($"Unknown command '{command}'.");
                PrintUsage();
                return 2;
        }
    }

    private static void PrintUsage()
    {
        LabMetrics.LogStderr(
            "Usage: ChunkShift.VerticalsLab <idle|generate-large|patch-pair|measure-phase|bench-dir> [options]");
    }

    private static async Task RunGenerateLargeAsync(CliArgs args, CancellationToken cancellationToken)
    {
        string output = args.GetRequired("--output");
        ulong seed = args.GetRequiredUInt64("--seed");
        int sizeMib = args.GetRequiredInt("--size-mib");
        HashSet<int> mutatedRegions = LargeFileGenerator.ParseRegionCsv(args.GetOptional("--mutate-regions"));
        ulong mutateSeed = args.GetOptionalUInt64("--mutate-seed", seed ^ 0x5555555555555555UL);
        long insertOffset = args.GetOptionalLong("--insert-offset", 0L);
        int insertBytes = args.GetOptionalInt("--insert-bytes", 0);

        LargeFileGenerator.GenerateLargeResult result = await LargeFileGenerator.GenerateAsync(
            output,
            seed,
            sizeMib,
            mutatedRegions,
            mutateSeed,
            insertOffset,
            insertBytes,
            cancellationToken).ConfigureAwait(false);

        LabMetrics.WriteJsonStdout(result);
    }

    private static async Task RunPatchPairAsync(CliArgs args, CancellationToken cancellationToken)
    {
        string basePath = Path.GetFullPath(args.GetRequired("--base"));
        string targetPath = Path.GetFullPath(args.GetRequired("--target"));
        string workDir = Path.GetFullPath(args.GetRequired("--work-dir"));
        string? keepPatch = args.GetOptional("--keep-patch");
        string? keepBaseCsm = args.GetOptional("--keep-base-csm");

        Directory.CreateDirectory(workDir);
        string baseCsmPath = Path.Combine(workDir, "base.csm");
        string targetCsmPath = Path.Combine(workDir, "target.csm");
        string patchPath = Path.Combine(workDir, "patch.csp");
        string appliedPath = Path.Combine(workDir, "applied.bin");

        if (File.Exists(appliedPath))
        {
            File.Delete(appliedPath);
        }

        string baseSha256 = await LabMetrics.ComputeSha256HexAsync(basePath, cancellationToken).ConfigureAwait(false);
        string targetSha256 = await LabMetrics.ComputeSha256HexAsync(targetPath, cancellationToken).ConfigureAwait(false);
        long targetZstdBytes = await LabMetrics.MeasureZstdFileBytesAsync(
            targetPath,
            LabMetrics.DefaultZstdQuality,
            cancellationToken).ConfigureAwait(false);

        ManifestInfo baseManifestInfo;
        ManifestInfo targetManifestInfo;
        PatchPlan plan;
        PatchInfo patchInfo;
        double manifestBaseMs;
        double manifestTargetMs;
        double planMs;
        double createMs;

        await using (var baseContent = OpenReadSeekable(basePath))
        await using (var targetContent = OpenReadSequential(targetPath))
        await using (var baseCsm = OpenReadWrite(baseCsmPath))
        await using (var targetCsm = OpenReadWrite(targetCsmPath))
        await using (var patchStream = OpenWrite(patchPath))
        {
            long t0 = Stopwatch.GetTimestamp();
            baseManifestInfo = await ChunkManifest.CreateAsync(baseContent, baseCsm, options: null, cancellationToken).ConfigureAwait(false);
            manifestBaseMs = LabMetrics.ElapsedMs(t0);

            long t1 = Stopwatch.GetTimestamp();
            targetManifestInfo = await ChunkManifest.CreateAsync(targetContent, targetCsm, options: null, cancellationToken).ConfigureAwait(false);
            manifestTargetMs = LabMetrics.ElapsedMs(t1);

            baseCsm.Position = 0;
            targetCsm.Position = 0;
            long t2 = Stopwatch.GetTimestamp();
            plan = await ChunkPatch.PlanAsync(baseCsm, targetCsm, cancellationToken).ConfigureAwait(false);
            planMs = LabMetrics.ElapsedMs(t2);
            if (!plan.IsValid)
            {
                throw new InvalidOperationException("ChunkPatch.PlanAsync reported invalid manifest(s).");
            }

            baseCsm.Position = 0;
            baseContent.Position = 0;
            targetCsm.Position = 0;
            targetContent.Position = 0;
            long t3 = Stopwatch.GetTimestamp();
            patchInfo = await ChunkPatch.CreateAsync(
                baseCsm,
                baseContent,
                targetCsm,
                targetContent,
                patchStream,
                cancellationToken).ConfigureAwait(false);
            await patchStream.FlushAsync(cancellationToken).ConfigureAwait(false);
            createMs = LabMetrics.ElapsedMs(t3);
        }

        double applyMs;
        PatchApplyResult applyResult;
        await using (var patchRead = OpenReadSeekable(patchPath))
        await using (var baseCsmRead = OpenReadSequential(baseCsmPath))
        await using (var baseContentRead = OpenReadSeekable(basePath))
        {
            long t4 = Stopwatch.GetTimestamp();
            applyResult = await ChunkPatch.ApplyAsync(
                patchRead,
                baseCsmRead,
                baseContentRead,
                appliedPath,
                cancellationToken).ConfigureAwait(false);
            applyMs = LabMetrics.ElapsedMs(t4);
        }

        if (!applyResult.IsApplied)
        {
            throw new InvalidOperationException($"ChunkPatch.ApplyAsync failed: {applyResult.Failures}.");
        }

        string appliedSha256 = await LabMetrics.ComputeSha256HexAsync(appliedPath, cancellationToken).ConfigureAwait(false);
        bool verified = string.Equals(appliedSha256, targetSha256, StringComparison.Ordinal);
        if (!verified)
        {
            throw new InvalidOperationException(
                $"SHA-256 verification failed: expected {targetSha256}, actual {appliedSha256}.");
        }

        if (!string.IsNullOrWhiteSpace(keepPatch))
        {
            CopyFileEnsuringParent(patchPath, keepPatch);
        }

        if (!string.IsNullOrWhiteSpace(keepBaseCsm))
        {
            CopyFileEnsuringParent(baseCsmPath, keepBaseCsm);
        }

        long baseBytes = baseManifestInfo.ContentLength;
        long targetBytes = targetManifestInfo.ContentLength;
        long cspBytes = patchInfo.PhysicalLength;

        var result = new PatchPairResult(
            LabMetrics.CurrentTfm,
            targetManifestInfo.ProfileId.Value,
            targetManifestInfo.ProfileFingerprint.Value.ToHexLower(),
            targetManifestInfo.HashSuite.Value,
            baseBytes,
            targetBytes,
            targetZstdBytes,
            baseSha256,
            targetSha256,
            appliedSha256,
            verified,
            baseManifestInfo.ChunkCount,
            targetManifestInfo.ChunkCount,
            plan.ReusedChunks,
            plan.ReusedBytes,
            plan.MissingChunks,
            plan.MissingBytes,
            plan.UniqueMissingChunks,
            plan.UniqueMissingBytes,
            LabMetrics.SafeRatio(plan.ReusedBytes, targetBytes),
            cspBytes,
            patchInfo.PayloadEntryCount,
            patchInfo.PayloadBytes,
            LabMetrics.SavingsRatio(cspBytes, targetBytes),
            LabMetrics.SavingsRatio(cspBytes, targetZstdBytes),
            manifestBaseMs,
            manifestTargetMs,
            planMs,
            createMs,
            applyMs,
            LabMetrics.ReadVmHwmBytes());

        LabMetrics.WriteJsonStdout(result);
    }

    private static async Task RunMeasurePhaseAsync(CliArgs args, CancellationToken cancellationToken)
    {
        string phase = args.GetRequired("--phase");
        string basePath = Path.GetFullPath(args.GetRequired("--base"));
        string baseCsmPath = Path.GetFullPath(args.GetRequired("--base-csm"));
        string patchPath = Path.GetFullPath(args.GetRequired("--patch"));
        string workDir = Path.GetFullPath(args.GetRequired("--work-dir"));

        Directory.CreateDirectory(workDir);

        if (string.Equals(phase, "create", StringComparison.Ordinal))
        {
            string targetPath = Path.GetFullPath(args.GetRequired("--target"));
            string targetCsmPath = Path.GetFullPath(args.GetRequired("--target-csm"));
            EnsureParentDirectory(baseCsmPath);
            EnsureParentDirectory(targetCsmPath);
            EnsureParentDirectory(patchPath);

            ManifestInfo baseManifestInfo;
            ManifestInfo targetManifestInfo;
            PatchPlan plan;
            PatchInfo patchInfo;
            double manifestBaseMs;
            double manifestTargetMs;
            double planMs;
            double createMs;
            long peakWorkDirBytes;

            await using (WorkDirPeakMonitor monitor = WorkDirPeakMonitor.Start(workDir))
            {
                await using (var baseContent = OpenReadSeekable(basePath))
                await using (var targetContent = OpenReadSequential(targetPath))
                await using (var baseCsm = OpenReadWrite(baseCsmPath))
                await using (var targetCsm = OpenReadWrite(targetCsmPath))
                await using (var patchStream = OpenWrite(patchPath))
                {
                    long t0 = Stopwatch.GetTimestamp();
                    baseManifestInfo = await ChunkManifest.CreateAsync(baseContent, baseCsm, options: null, cancellationToken).ConfigureAwait(false);
                    manifestBaseMs = LabMetrics.ElapsedMs(t0);

                    long t1 = Stopwatch.GetTimestamp();
                    targetManifestInfo = await ChunkManifest.CreateAsync(targetContent, targetCsm, options: null, cancellationToken).ConfigureAwait(false);
                    manifestTargetMs = LabMetrics.ElapsedMs(t1);

                    baseCsm.Position = 0;
                    targetCsm.Position = 0;
                    long t2 = Stopwatch.GetTimestamp();
                    plan = await ChunkPatch.PlanAsync(baseCsm, targetCsm, cancellationToken).ConfigureAwait(false);
                    planMs = LabMetrics.ElapsedMs(t2);
                    if (!plan.IsValid)
                    {
                        throw new InvalidOperationException("ChunkPatch.PlanAsync reported invalid manifest(s).");
                    }

                    baseCsm.Position = 0;
                    baseContent.Position = 0;
                    targetCsm.Position = 0;
                    targetContent.Position = 0;
                    long t3 = Stopwatch.GetTimestamp();
                    patchInfo = await ChunkPatch.CreateAsync(
                        baseCsm,
                        baseContent,
                        targetCsm,
                        targetContent,
                        patchStream,
                        cancellationToken).ConfigureAwait(false);
                    await patchStream.FlushAsync(cancellationToken).ConfigureAwait(false);
                    createMs = LabMetrics.ElapsedMs(t3);
                }

                peakWorkDirBytes = await monitor.StopAndGetPeakBytesAsync().ConfigureAwait(false);
            }

            long targetBytes = targetManifestInfo.ContentLength;
            long cspBytes = patchInfo.PhysicalLength;

            LabMetrics.WriteJsonStdout(new MeasureCreateResult(
                "create",
                LabMetrics.CurrentTfm,
                targetManifestInfo.ProfileId.Value,
                targetManifestInfo.ProfileFingerprint.Value.ToHexLower(),
                targetManifestInfo.HashSuite.Value,
                baseManifestInfo.ContentLength,
                targetBytes,
                baseManifestInfo.ChunkCount,
                targetManifestInfo.ChunkCount,
                plan.ReusedChunks,
                plan.ReusedBytes,
                plan.MissingChunks,
                plan.MissingBytes,
                plan.UniqueMissingChunks,
                plan.UniqueMissingBytes,
                LabMetrics.SafeRatio(plan.ReusedBytes, targetBytes),
                cspBytes,
                patchInfo.PayloadEntryCount,
                patchInfo.PayloadBytes,
                LabMetrics.SavingsRatio(cspBytes, targetBytes),
                manifestBaseMs,
                manifestTargetMs,
                planMs,
                createMs,
                LabMetrics.ReadVmHwmBytes(),
                peakWorkDirBytes));
            return;
        }

        if (string.Equals(phase, "apply", StringComparison.Ordinal))
        {
            string outputPath = Path.GetFullPath(args.GetRequired("--output"));
            string? expectedSha = args.GetOptional("--expected-sha256");
            string? targetPath = args.GetOptional("--target");
            EnsureParentDirectory(outputPath);

            if (File.Exists(outputPath))
            {
                File.Delete(outputPath);
            }

            long patchFileBytes = new FileInfo(patchPath).Length;
            long baseCsmFileBytes = new FileInfo(baseCsmPath).Length;

            PatchApplyResult applyResult;
            double applyMs;
            long peakWorkDirBytes;
            bool observedPendingTemp;

            await using (WorkDirPeakMonitor monitor = WorkDirPeakMonitor.Start(workDir))
            {
                await using (var patchRead = OpenReadSeekable(patchPath))
                await using (var baseCsmRead = OpenReadSequential(baseCsmPath))
                await using (var baseContentRead = OpenReadSeekable(basePath))
                {
                    long t0 = Stopwatch.GetTimestamp();
                    applyResult = await ChunkPatch.ApplyAsync(
                        patchRead,
                        baseCsmRead,
                        baseContentRead,
                        outputPath,
                        cancellationToken).ConfigureAwait(false);
                    applyMs = LabMetrics.ElapsedMs(t0);
                }

                peakWorkDirBytes = await monitor.StopAndGetPeakBytesAsync().ConfigureAwait(false);
                observedPendingTemp = monitor.ObservedPendingTemp;
            }

            if (!applyResult.IsApplied)
            {
                throw new InvalidOperationException($"ChunkPatch.ApplyAsync failed: {applyResult.Failures}.");
            }

            long tSha = Stopwatch.GetTimestamp();
            string outputSha256 = await LabMetrics.ComputeSha256HexAsync(outputPath, cancellationToken).ConfigureAwait(false);
            double verifyShaMs = LabMetrics.ElapsedMs(tSha);

            if (string.IsNullOrWhiteSpace(expectedSha))
            {
                if (string.IsNullOrWhiteSpace(targetPath))
                {
                    throw new ArgumentException("Either '--expected-sha256' or '--target' must be supplied for apply verification.");
                }

                expectedSha = await LabMetrics.ComputeSha256HexAsync(Path.GetFullPath(targetPath), cancellationToken).ConfigureAwait(false);
            }

            bool verified = string.Equals(outputSha256, expectedSha.Trim(), StringComparison.OrdinalIgnoreCase);
            if (!verified)
            {
                throw new InvalidOperationException(
                    $"Applied output SHA-256 mismatch: expected {expectedSha}, actual {outputSha256}.");
            }

            long outputBytes = new FileInfo(outputPath).Length;
            long totalApplyExtraDiskBytes = patchFileBytes + baseCsmFileBytes + peakWorkDirBytes;

            LabMetrics.WriteJsonStdout(new MeasureApplyResult(
                "apply",
                LabMetrics.CurrentTfm,
                applyResult.IsApplied,
                applyResult.Failures.ToString(),
                outputBytes,
                outputSha256,
                verified,
                applyMs,
                verifyShaMs,
                LabMetrics.ReadVmHwmBytes(),
                peakWorkDirBytes,
                totalApplyExtraDiskBytes,
                observedPendingTemp));
            return;
        }

        throw new ArgumentException($"Unsupported phase '{phase}'. Expected 'create' or 'apply'.");
    }

    private static async Task RunBenchDirAsync(CliArgs args, CancellationToken cancellationToken)
    {
        string baseDir = args.GetRequired("--base-dir");
        string targetDir = args.GetRequired("--target-dir");
        string workDir = args.GetRequired("--work-dir");
        long threshold = args.GetOptionalLong("--csp-threshold-bytes", 1024L * 1024L);
        string? keepSampleCsp = args.GetOptional("--keep-sample-csp");
        string? keepSampleBase = args.GetOptional("--keep-sample-base");
        string? keepSampleBaseCsm = args.GetOptional("--keep-sample-base-csm");

        DirectoryBenchmarker.BenchDirResult result = await DirectoryBenchmarker.RunAsync(
            baseDir,
            targetDir,
            workDir,
            threshold,
            keepSampleCsp,
            keepSampleBase,
            keepSampleBaseCsm,
            cancellationToken).ConfigureAwait(false);

        LabMetrics.WriteJsonStdout(result);
    }

    private static void EnsureParentDirectory(string filePath)
    {
        string? dir = Path.GetDirectoryName(filePath);
        if (!string.IsNullOrEmpty(dir))
        {
            Directory.CreateDirectory(dir);
        }
    }

    private static void CopyFileEnsuringParent(string sourcePath, string destinationPath)
    {
        string fullDest = Path.GetFullPath(destinationPath);
        EnsureParentDirectory(fullDest);
        File.Copy(sourcePath, fullDest, overwrite: true);
    }

    private static FileStream OpenReadSequential(string path) =>
        new(
            path,
            new FileStreamOptions
            {
                Mode = FileMode.Open,
                Access = FileAccess.Read,
                Share = FileShare.Read,
                BufferSize = 256 * 1024,
                Options = FileOptions.Asynchronous | FileOptions.SequentialScan,
            });

    private static FileStream OpenReadSeekable(string path) =>
        new(
            path,
            new FileStreamOptions
            {
                Mode = FileMode.Open,
                Access = FileAccess.Read,
                Share = FileShare.Read,
                BufferSize = 256 * 1024,
                Options = FileOptions.Asynchronous | FileOptions.RandomAccess,
            });

    private static FileStream OpenReadWrite(string path) =>
        new(
            path,
            new FileStreamOptions
            {
                Mode = FileMode.Create,
                Access = FileAccess.ReadWrite,
                Share = FileShare.None,
                BufferSize = 128 * 1024,
                Options = FileOptions.Asynchronous,
            });

    private static FileStream OpenWrite(string path) =>
        new(
            path,
            new FileStreamOptions
            {
                Mode = FileMode.Create,
                Access = FileAccess.Write,
                Share = FileShare.None,
                BufferSize = 256 * 1024,
                Options = FileOptions.Asynchronous,
            });
}
