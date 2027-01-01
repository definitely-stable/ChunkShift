using System.Diagnostics;
using System.Formats.Tar;
using ChunkShift;
using ChunkShift.Patching;

namespace ChunkShift.VerticalsLab;

internal static class DirectoryBenchmarker
{
    private const UnixFileMode DeterministicFileMode =
        UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.GroupRead | UnixFileMode.OtherRead;

    private sealed record FileEntry(string RelativePath, string FullPath, long Length, string Sha256);

    internal sealed record FileCountsSummary(
        int Unchanged,
        int ModifiedLarge,
        int ModifiedSmall,
        int Added,
        int Removed,
        int TotalTarget);

    internal sealed record LargeFileBreakdownEntry(
        string RelativePath,
        long BaseBytes,
        long TargetBytes,
        long TargetZstdBytes,
        long ReusedChunks,
        long ReusedBytes,
        long MissingChunks,
        long MissingBytes,
        long UniqueMissingChunks,
        long UniqueMissingBytes,
        double ReuseRatio,
        long CspBytes,
        long SelectedHybridBytes,
        bool UsedCsp,
        double CreateMs,
        double ApplyMs,
        bool Verified);

    internal sealed record BenchDirResult(
        string Tfm,
        string ProfileId,
        string ProfileFingerprint,
        string HashSuiteId,
        long CspThresholdBytes,
        FileCountsSummary FileCounts,
        long FullRawBytes,
        long FullZstdBytes,
        long FileDiffRawBytes,
        long FileDiffZstdBytes,
        long HybridCspBytes,
        long CspOnlyForLargeBytes,
        long SmallAndAddedZstdBytes,
        long TreeIndexRawBytes,
        long TreeIndexZstdBytes,
        double FileDiffSavingsVsFullRawRatio,
        double FileDiffSavingsVsFullZstdRatio,
        double HybridSavingsVsFullRawRatio,
        double HybridSavingsVsFullZstdRatio,
        double HybridSavingsVsFileDiffRawRatio,
        double HybridSavingsVsFileDiffZstdRatio,
        double CreateMs,
        double ApplyMs,
        bool Verified,
        long VmHwmBytes,
        IReadOnlyList<LargeFileBreakdownEntry> LargeFileBreakdown);

    private sealed record TreeIndexEntry(string Path, string Action, long Bytes, string Sha256);

    internal static async Task<BenchDirResult> RunAsync(
        string baseDir,
        string targetDir,
        string workDir,
        long cspThresholdBytes,
        string? keepSampleCsp,
        string? keepSampleBase,
        string? keepSampleBaseCsm,
        CancellationToken cancellationToken)
    {
        string fullBaseDir = Path.GetFullPath(baseDir);
        string fullTargetDir = Path.GetFullPath(targetDir);
        string fullWorkDir = Path.GetFullPath(workDir);

        if (!Directory.Exists(fullBaseDir))
        {
            throw new DirectoryNotFoundException($"Base directory not found: '{fullBaseDir}'.");
        }

        if (!Directory.Exists(fullTargetDir))
        {
            throw new DirectoryNotFoundException($"Target directory not found: '{fullTargetDir}'.");
        }

        if (Directory.Exists(fullWorkDir))
        {
            Directory.Delete(fullWorkDir, recursive: true);
        }

        Directory.CreateDirectory(fullWorkDir);
        string reconstructedDir = Path.Combine(fullWorkDir, "reconstructed");
        string patchesDir = Path.Combine(fullWorkDir, "patches");
        Directory.CreateDirectory(reconstructedDir);
        Directory.CreateDirectory(patchesDir);

        Dictionary<string, FileEntry> baseFiles = await ScanDirectoryAsync(fullBaseDir, cancellationToken).ConfigureAwait(false);
        Dictionary<string, FileEntry> targetFiles = await ScanDirectoryAsync(fullTargetDir, cancellationToken).ConfigureAwait(false);

        List<FileEntry> sortedTarget = [.. targetFiles.Values.OrderBy(static f => f.RelativePath, StringComparer.Ordinal)];

        var unchanged = new List<FileEntry>();
        var modifiedLarge = new List<(FileEntry Base, FileEntry Target)>();
        var modifiedSmall = new List<FileEntry>();
        var added = new List<FileEntry>();
        var removedPaths = baseFiles.Keys
            .Where(path => !targetFiles.ContainsKey(path))
            .OrderBy(static p => p, StringComparer.Ordinal)
            .ToList();

        foreach (FileEntry target in sortedTarget)
        {
            if (baseFiles.TryGetValue(target.RelativePath, out FileEntry? baseEntry))
            {
                if (baseEntry.Length == target.Length &&
                    string.Equals(baseEntry.Sha256, target.Sha256, StringComparison.Ordinal))
                {
                    unchanged.Add(target);
                }
                else if (target.Length >= cspThresholdBytes)
                {
                    modifiedLarge.Add((baseEntry, target));
                }
                else
                {
                    modifiedSmall.Add(target);
                }
            }
            else
            {
                added.Add(target);
            }
        }

        // 1. Full folder wire baselines (raw & deterministic tar+zstd Q3)
        long fullRawBytes = sortedTarget.Sum(static f => f.Length);
        long fullZstdBytes = await MeasureTarZstdBytesAsync(sortedTarget, cancellationToken).ConfigureAwait(false);

        // 2. Small modified + added files bundle (shared cleanly between file-diff and hybrid)
        List<FileEntry> smallAndAdded = [.. modifiedSmall.Concat(added).OrderBy(static f => f.RelativePath, StringComparer.Ordinal)];
        long smallAndAddedZstdBytes = smallAndAdded.Count > 0
            ? await MeasureTarZstdBytesAsync(smallAndAdded, cancellationToken).ConfigureAwait(false)
            : 0L;

        // 3. Hybrid CSP execution on large modified files + full tree reconstruction
        var largeBreakdown = new List<LargeFileBreakdownEntry>(modifiedLarge.Count);
        double totalCreateMs = 0.0;
        double totalApplyMs = 0.0;

        string profileId = "fastcdc.gear.chunkshift.v1.64k";
        string profileFingerprint = string.Empty;
        string hashSuiteId = "blake3-256.v1";
        bool savedSample = false;

        // Copy unchanged files from base into reconstructed tree
        long copyStart = Stopwatch.GetTimestamp();
        foreach (FileEntry file in unchanged)
        {
            FileEntry baseFile = baseFiles[file.RelativePath];
            string destPath = Path.Combine(reconstructedDir, file.RelativePath);
            EnsureParentDirectory(destPath);
            File.Copy(baseFile.FullPath, destPath, overwrite: true);
        }

        // Copy small modified and added files (representing unpacking smallAndAdded.tar.zst)
        foreach (FileEntry file in smallAndAdded)
        {
            string destPath = Path.Combine(reconstructedDir, file.RelativePath);
            EnsureParentDirectory(destPath);
            File.Copy(file.FullPath, destPath, overwrite: true);
        }

        totalApplyMs += LabMetrics.ElapsedMs(copyStart);

        // Create and apply per-file CSP v1 patches for every large modified file
        int patchOrdinal = 0;
        foreach ((FileEntry baseFile, FileEntry targetFile) in modifiedLarge)
        {
            patchOrdinal++;
            string fileWork = Path.Combine(patchesDir, $"large-{patchOrdinal}");
            Directory.CreateDirectory(fileWork);

            string baseCsmPath = Path.Combine(fileWork, "base.csm");
            string targetCsmPath = Path.Combine(fileWork, "target.csm");
            string patchPath = Path.Combine(fileWork, "patch.csp");
            string destPath = Path.Combine(reconstructedDir, targetFile.RelativePath);
            EnsureParentDirectory(destPath);

            long createStart = Stopwatch.GetTimestamp();
            ManifestInfo baseManifestInfo;
            ManifestInfo targetManifestInfo;
            PatchPlan plan;
            PatchInfo patchInfo;

            await using (var baseContent = OpenReadSeekable(baseFile.FullPath))
            await using (var targetContent = OpenReadSequential(targetFile.FullPath))
            await using (var baseCsm = OpenReadWrite(baseCsmPath))
            await using (var targetCsm = OpenReadWrite(targetCsmPath))
            await using (var patchStream = OpenWrite(patchPath))
            {
                baseManifestInfo = await ChunkManifest.CreateAsync(baseContent, baseCsm, options: null, cancellationToken).ConfigureAwait(false);
                targetManifestInfo = await ChunkManifest.CreateAsync(targetContent, targetCsm, options: null, cancellationToken).ConfigureAwait(false);

                baseCsm.Position = 0;
                targetCsm.Position = 0;
                plan = await ChunkPatch.PlanAsync(baseCsm, targetCsm, cancellationToken).ConfigureAwait(false);
                if (!plan.IsValid)
                {
                    throw new InvalidOperationException($"Patch plan invalid for '{targetFile.RelativePath}'.");
                }

                baseCsm.Position = 0;
                baseContent.Position = 0;
                targetCsm.Position = 0;
                targetContent.Position = 0;
                patchInfo = await ChunkPatch.CreateAsync(
                    baseCsm,
                    baseContent,
                    targetCsm,
                    targetContent,
                    patchStream,
                    cancellationToken).ConfigureAwait(false);
                await patchStream.FlushAsync(cancellationToken).ConfigureAwait(false);
            }

            double fileCreateMs = LabMetrics.ElapsedMs(createStart);
            totalCreateMs += fileCreateMs;

            profileId = targetManifestInfo.ProfileId.Value;
            profileFingerprint = targetManifestInfo.ProfileFingerprint.Value.ToHexLower();
            hashSuiteId = targetManifestInfo.HashSuite.Value;

            long applyStart = Stopwatch.GetTimestamp();
            PatchApplyResult applyResult;
            await using (var patchRead = OpenReadSeekable(patchPath))
            await using (var baseCsmRead = OpenReadSequential(baseCsmPath))
            await using (var baseContentRead = OpenReadSeekable(baseFile.FullPath))
            {
                applyResult = await ChunkPatch.ApplyAsync(
                    patchRead,
                    baseCsmRead,
                    baseContentRead,
                    destPath,
                    cancellationToken).ConfigureAwait(false);
            }

            double fileApplyMs = LabMetrics.ElapsedMs(applyStart);
            totalApplyMs += fileApplyMs;

            if (!applyResult.IsApplied)
            {
                throw new InvalidOperationException(
                    $"CSP apply failed for '{targetFile.RelativePath}' with failures: {applyResult.Failures}.");
            }

            string appliedSha = await LabMetrics.ComputeSha256HexAsync(destPath, cancellationToken).ConfigureAwait(false);
            bool verified = string.Equals(appliedSha, targetFile.Sha256, StringComparison.Ordinal);
            if (!verified)
            {
                throw new InvalidOperationException(
                    $"SHA-256 mismatch after CSP apply for '{targetFile.RelativePath}': expected {targetFile.Sha256}, got {appliedSha}.");
            }

            long fileZstdBytes = await LabMetrics.MeasureZstdFileBytesAsync(
                targetFile.FullPath,
                LabMetrics.DefaultZstdQuality,
                cancellationToken).ConfigureAwait(false);

            long selectedBytes = Math.Min(patchInfo.PhysicalLength, fileZstdBytes);
            bool usedCsp = patchInfo.PhysicalLength <= fileZstdBytes;

            largeBreakdown.Add(new LargeFileBreakdownEntry(
                targetFile.RelativePath,
                baseFile.Length,
                targetFile.Length,
                fileZstdBytes,
                plan.ReusedChunks,
                plan.ReusedBytes,
                plan.MissingChunks,
                plan.MissingBytes,
                plan.UniqueMissingChunks,
                plan.UniqueMissingBytes,
                LabMetrics.SafeRatio(plan.ReusedBytes, targetFile.Length),
                patchInfo.PhysicalLength,
                selectedBytes,
                usedCsp,
                fileCreateMs,
                fileApplyMs,
                verified));

            if (!savedSample && !string.IsNullOrWhiteSpace(keepSampleCsp))
            {
                CopyToTarget(patchPath, keepSampleCsp);
                if (!string.IsNullOrWhiteSpace(keepSampleBase))
                {
                    CopyToTarget(baseFile.FullPath, keepSampleBase);
                }

                if (!string.IsNullOrWhiteSpace(keepSampleBaseCsm))
                {
                    CopyToTarget(baseCsmPath, keepSampleBaseCsm);
                }

                savedSample = true;
            }
        }

        // Build deterministic tree index describing every target file + removals
        var indexEntries = new List<TreeIndexEntry>(sortedTarget.Count + removedPaths.Count);
        var breakdownByPath = largeBreakdown.ToDictionary(static b => b.RelativePath, StringComparer.Ordinal);
        foreach (FileEntry file in sortedTarget)
        {
            string action;
            if (breakdownByPath.TryGetValue(file.RelativePath, out LargeFileBreakdownEntry? large))
            {
                action = large.UsedCsp ? "csp" : "zstd";
            }
            else if (baseFiles.TryGetValue(file.RelativePath, out FileEntry? baseFile) &&
                     baseFile.Length == file.Length &&
                     string.Equals(baseFile.Sha256, file.Sha256, StringComparison.Ordinal))
            {
                action = "reuse";
            }
            else
            {
                action = "zstd";
            }

            indexEntries.Add(new TreeIndexEntry(file.RelativePath, action, file.Length, file.Sha256));
        }

        foreach (string removed in removedPaths)
        {
            indexEntries.Add(new TreeIndexEntry(removed, "delete", 0, string.Empty));
        }

        _ = CliArgs.BuildDeterministicJsonBytes(indexEntries, out byte[] indexUtf8);
        long treeIndexRawBytes = indexUtf8.Length;
        long treeIndexZstdBytes = LabMetrics.MeasureZstdBufferBytes(indexUtf8, LabMetrics.DefaultZstdQuality);

        // File-level SHA-256 diff wire totals (changed/added files + tree index)
        List<FileEntry> allChangedAndAdded = [.. modifiedLarge.Select(static x => x.Target)
            .Concat(smallAndAdded)
            .OrderBy(static f => f.RelativePath, StringComparer.Ordinal)];

        long fileDiffRawBytes = allChangedAndAdded.Sum(static f => f.Length) + treeIndexRawBytes;
        long fileDiffFilesZstdBytes = allChangedAndAdded.Count == smallAndAdded.Count
            ? smallAndAddedZstdBytes
            : await MeasureTarZstdBytesAsync(allChangedAndAdded, cancellationToken).ConfigureAwait(false);
        long fileDiffZstdBytes = fileDiffFilesZstdBytes + treeIndexZstdBytes;

        // Hybrid SHA-256 + CSP wire totals
        long hybridLargeBytes = largeBreakdown.Sum(static b => b.SelectedHybridBytes);
        long cspOnlyLargeBytes = largeBreakdown.Sum(static b => b.CspBytes);
        long hybridCspBytes = hybridLargeBytes + smallAndAddedZstdBytes + treeIndexZstdBytes;
        long cspOnlyForLargeBytes = cspOnlyLargeBytes + smallAndAddedZstdBytes + treeIndexZstdBytes;

        // Verify 100% of reconstructed target directory bit-for-bit against target tree
        Dictionary<string, FileEntry> reconstructedFiles = await ScanDirectoryAsync(reconstructedDir, cancellationToken).ConfigureAwait(false);
        bool treeVerified = reconstructedFiles.Count == targetFiles.Count;
        if (treeVerified)
        {
            foreach (FileEntry target in sortedTarget)
            {
                if (!reconstructedFiles.TryGetValue(target.RelativePath, out FileEntry? actual) ||
                    actual.Length != target.Length ||
                    !string.Equals(actual.Sha256, target.Sha256, StringComparison.Ordinal))
                {
                    treeVerified = false;
                    break;
                }
            }
        }

        if (!treeVerified)
        {
            throw new InvalidOperationException("Reconstructed desktop directory failed bit-for-bit SHA-256 verification.");
        }

        // Fill profile fingerprint if no large files were patched (code-only transition)
        if (string.IsNullOrEmpty(profileFingerprint))
        {
            using var emptyContent = new MemoryStream(Array.Empty<byte>(), writable: false);
            using var emptyManifest = new MemoryStream();
            ManifestInfo info = await ChunkManifest.CreateAsync(emptyContent, emptyManifest, options: null, cancellationToken).ConfigureAwait(false);
            profileId = info.ProfileId.Value;
            profileFingerprint = info.ProfileFingerprint.Value.ToHexLower();
            hashSuiteId = info.HashSuite.Value;
        }

        var counts = new FileCountsSummary(
            unchanged.Count,
            modifiedLarge.Count,
            modifiedSmall.Count,
            added.Count,
            removedPaths.Count,
            sortedTarget.Count);

        return new BenchDirResult(
            LabMetrics.CurrentTfm,
            profileId,
            profileFingerprint,
            hashSuiteId,
            cspThresholdBytes,
            counts,
            fullRawBytes,
            fullZstdBytes,
            fileDiffRawBytes,
            fileDiffZstdBytes,
            hybridCspBytes,
            cspOnlyForLargeBytes,
            smallAndAddedZstdBytes,
            treeIndexRawBytes,
            treeIndexZstdBytes,
            LabMetrics.SavingsRatio(fileDiffRawBytes, fullRawBytes),
            LabMetrics.SavingsRatio(fileDiffZstdBytes, fullZstdBytes),
            LabMetrics.SavingsRatio(hybridCspBytes, fullRawBytes),
            LabMetrics.SavingsRatio(hybridCspBytes, fullZstdBytes),
            LabMetrics.SavingsRatio(hybridCspBytes, fileDiffRawBytes),
            LabMetrics.SavingsRatio(hybridCspBytes, fileDiffZstdBytes),
            totalCreateMs,
            totalApplyMs,
            treeVerified,
            LabMetrics.ReadVmHwmBytes(),
            largeBreakdown);
    }

    private static async Task<Dictionary<string, FileEntry>> ScanDirectoryAsync(
        string rootDir,
        CancellationToken cancellationToken)
    {
        var entries = new Dictionary<string, FileEntry>(StringComparer.Ordinal);
        foreach (string fullPath in Directory.EnumerateFiles(rootDir, "*", SearchOption.AllDirectories))
        {
            string rel = CliArgs.NormalizeRelativePath(rootDir, fullPath);
            var info = new FileInfo(fullPath);
            string sha = await LabMetrics.ComputeSha256HexAsync(fullPath, cancellationToken).ConfigureAwait(false);
            entries[rel] = new FileEntry(rel, fullPath, info.Length, sha);
        }

        return entries;
    }

    private static async Task<long> MeasureTarZstdBytesAsync(
        IReadOnlyList<FileEntry> sortedFiles,
        CancellationToken cancellationToken)
    {
        using var counter = new CountingStream();
        await using (Stream zstd = LabMetrics.CreateZstdCompressionStream(counter, LabMetrics.DefaultZstdQuality))
        await using (var tarWriter = new TarWriter(zstd, TarEntryFormat.Pax, leaveOpen: true))
        {
            foreach (FileEntry file in sortedFiles)
            {
                cancellationToken.ThrowIfCancellationRequested();
                await using var fileStream = OpenReadSequential(file.FullPath);
                var entry = new PaxTarEntry(TarEntryType.RegularFile, file.RelativePath)
                {
                    DataStream = fileStream,
                    ModificationTime = DateTimeOffset.UnixEpoch,
                    Mode = DeterministicFileMode,
                    Uid = 0,
                    Gid = 0,
                    UserName = string.Empty,
                    GroupName = string.Empty,
                };
                await tarWriter.WriteEntryAsync(entry, cancellationToken).ConfigureAwait(false);
            }
        }

        return counter.BytesWritten;
    }

    private static void EnsureParentDirectory(string filePath)
    {
        string? dir = Path.GetDirectoryName(filePath);
        if (!string.IsNullOrEmpty(dir))
        {
            Directory.CreateDirectory(dir);
        }
    }

    private static void CopyToTarget(string sourcePath, string destinationPath)
    {
        EnsureParentDirectory(Path.GetFullPath(destinationPath));
        File.Copy(sourcePath, destinationPath, overwrite: true);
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
