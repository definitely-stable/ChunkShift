using ChunkShift.Patching.Creation;
using ChunkShift.Patching.Format;
using ChunkShift.Patching.Tests.Format;
using ChunkShift.Primitives;
using Builder = ChunkShift.Patching.Creation.CspPatchBuilder;
using FixtureCspBuilder = ChunkShift.Patching.Tests.Format.CspPatchBuilder;

namespace ChunkShift.Patching.Tests.Creation;

/// <summary>
/// Regression tests for Track A R2 create optimizations: coalesced contiguous
/// base reads, lock-free <see cref="RandomAccess"/> vs stream fallback,
/// single-pass target manifest parsing, and lazy pooled writer/entry buffers.
/// </summary>
public sealed class PatchCreationOptimizationTests
{
    private const int Kibibyte = 1024;
    private const int Mebibyte = 1024 * 1024;

    [Theory]
    [InlineData("h0")]
    [InlineData("h2-w2")]
    [InlineData("h2-w4")]
    public async Task CoalescedBaseReads_UseOneSeekAndReadPerCandidate(string executionName)
    {
        (byte[] baseContent, byte[] targetContent) =
            CreationExecutions.SparseEdits(1024 * Kibibyte, 64 * Kibibyte, 0x5EED7001u);
        (byte[] baseManifest, byte[] targetManifest) =
            await CreationExecutions.ManifestsAsync(baseContent, targetContent, HashSuiteIds.Blake3256V1);
        CspEncoderPolicy policy = CspEncoderPolicy.Default with { Level = 1, DictionaryChunks = 4, MaxCandidates = 8 };

        byte[] oracle = await CreationExecutions.CreateAsync(
            baseManifest,
            baseContent,
            targetManifest,
            targetContent,
            policy,
            new CspCreateExecution(0, UseBaseCandidateCache: true));

        var observedBase = new ObservedReadStream(baseContent);
        byte[] actual = await CreationExecutions.CreateAsync(
            new MemoryStream(baseManifest, writable: false),
            observedBase,
            new MemoryStream(targetManifest, writable: false),
            new MemoryStream(targetContent, writable: false),
            policy,
            CreationExecutions.Parse(executionName));

        Assert.Equal(oracle, actual);
        Assert.Equal(0, observedBase.ConcurrentUses);

        // Count how many valid candidates across all missing target chunks exist.
        List<ChunkInfo> baseRecords = await CreationTestSupport.ReadRecordsAsync(baseManifest);
        List<ChunkInfo> targetRecords = await CreationTestSupport.ReadRecordsAsync(targetManifest);
        var baseIds = baseRecords.Select(static r => r.Id).ToHashSet();
        var builderBase = baseRecords.Select(static r => new Builder.BaseRecord(r.Offset, r.Length, r.Id)).ToList();
        var emitted = new HashSet<ChunkId>();
        long expectedCandidates = 0;

        foreach (ChunkInfo target in targetRecords)
        {
            if (baseIds.Contains(target.Id) || !emitted.Add(target.Id))
            {
                continue;
            }

            foreach (int start in Builder.FindCandidateStarts(builderBase, target.Offset, policy))
            {
                if (Builder.TryMeasureCandidate(builderBase, start, policy, out _, out _))
                {
                    expectedCandidates++;
                }
            }
        }

        Assert.True(expectedCandidates > 0);
        // Contiguous base records within a 4-chunk candidate are coalesced into 1 seek + 1 read.
        Assert.Equal(expectedCandidates, observedBase.Seeks);
        Assert.Equal(expectedCandidates, observedBase.Reads);
    }

    [Theory]
    [InlineData("h0")]
    [InlineData("h2-w2")]
    [InlineData("h2-w4")]
    public async Task ReadOnlyFileStream_UsesRandomAccessAndMatchesFallbackStreams(string executionName)
    {
        (byte[] baseContent, byte[] targetContent) =
            CreationExecutions.SparseEdits(768 * Kibibyte, 48 * Kibibyte, 0x5EED7002u);
        (byte[] baseManifest, byte[] targetManifest) =
            await CreationExecutions.ManifestsAsync(baseContent, targetContent, HashSuiteIds.Blake3256V1);
        CspEncoderPolicy policy = CspEncoderPolicy.Default with { Level = 1 };

        byte[] memoryPatch = await CreationExecutions.CreateAsync(
            baseManifest,
            baseContent,
            targetManifest,
            targetContent,
            policy,
            CreationExecutions.Parse(executionName));

        string tempFile = Path.Combine(Path.GetTempPath(), $"chunkshift-ra-{Guid.NewGuid():N}.bin");
        try
        {
            await File.WriteAllBytesAsync(tempFile, baseContent);

            // Read-only FileStream -> RandomAccessBaseChunkSource fast path.
            byte[] readOnlyFilePatch;
            await using (var roFile = new FileStream(
                tempFile,
                new FileStreamOptions
                {
                    Access = FileAccess.Read,
                    Mode = FileMode.Open,
                    Share = FileShare.Read,
                    Options = FileOptions.Asynchronous | FileOptions.RandomAccess,
                }))
            {
                readOnlyFilePatch = await CreationExecutions.CreateAsync(
                    new MemoryStream(baseManifest, writable: false),
                    roFile,
                    new MemoryStream(targetManifest, writable: false),
                    new MemoryStream(targetContent, writable: false),
                    policy,
                    CreationExecutions.Parse(executionName));
            }

            Assert.Equal(memoryPatch, readOnlyFilePatch);

            // Read-write FileStream -> must fall back to locked StreamBaseChunkSource (CanWrite guard).
            byte[] readWriteFilePatch;
            await using (var rwFile = new FileStream(
                tempFile,
                FileMode.Open,
                FileAccess.ReadWrite,
                FileShare.None))
            {
                readWriteFilePatch = await CreationExecutions.CreateAsync(
                    new MemoryStream(baseManifest, writable: false),
                    rwFile,
                    new MemoryStream(targetManifest, writable: false),
                    new MemoryStream(targetContent, writable: false),
                    policy,
                    CreationExecutions.Parse(executionName));
            }

            Assert.Equal(memoryPatch, readWriteFilePatch);

            // Truncated read-only FileStream -> exact same InvalidDataException as MemoryStream.
            await File.WriteAllBytesAsync(tempFile, baseContent[..(baseContent.Length / 2)]);
            await using var truncatedFile = new FileStream(
                tempFile,
                FileMode.Open,
                FileAccess.Read,
                FileShare.Read);

            InvalidDataException error = await Assert.ThrowsAsync<InvalidDataException>(() =>
                CreationExecutions.CreateAsync(
                    new MemoryStream(baseManifest, writable: false),
                    truncatedFile,
                    new MemoryStream(targetManifest, writable: false),
                    new MemoryStream(targetContent, writable: false),
                    policy,
                    CreationExecutions.Parse(executionName)));

            Assert.Contains("base content ended", error.Message, StringComparison.Ordinal);
        }
        finally
        {
            if (File.Exists(tempFile))
            {
                File.Delete(tempFile);
            }
        }
    }

    [Theory]
    [InlineData("h0")]
    [InlineData("h2-w2")]
    public async Task SinglePassTargetManifest_SkipsSecondManifestParseAndPreservesErrors(string executionName)
    {
        (byte[] baseContent, byte[] targetContent) =
            CreationExecutions.SparseEdits(512 * Kibibyte, 64 * Kibibyte, 0x5EED7003u);
        (byte[] baseManifest, byte[] targetManifest) =
            await CreationExecutions.ManifestsAsync(baseContent, targetContent, HashSuiteIds.Blake3256V1);
        CspEncoderPolicy policy = CspEncoderPolicy.Default with { Level = 1 };

        var observedTargetManifest = new ObservedReadStream(targetManifest);
        byte[] patch = await CreationExecutions.CreateAsync(
            new MemoryStream(baseManifest, writable: false),
            new MemoryStream(baseContent, writable: false),
            observedTargetManifest,
            new MemoryStream(targetContent, writable: false),
            policy,
            CreationExecutions.Parse(executionName));

        // Pass 1 (ManifestReader validation + record collection) + Pass 2 (TCSM copy) = exactly 1 rewind and 2x bytes.
        Assert.Equal(1, observedTargetManifest.Seeks);
        Assert.Equal(targetManifest.Length * 2L, observedTargetManifest.BytesRead);

        // Verify the resulting patch applies cleanly and reproduces targetContent byte-for-byte.
        string outPath = Path.Combine(Path.GetTempPath(), $"chunkshift-sp-{Guid.NewGuid():N}.bin");
        try
        {
            PatchApplyResult apply = await ChunkPatch.ApplyAsync(
                new MemoryStream(patch, writable: false),
                new MemoryStream(baseManifest, writable: false),
                new MemoryStream(baseContent, writable: false),
                outPath);
            Assert.True(apply.IsApplied);
            Assert.Equal(targetContent, await File.ReadAllBytesAsync(outPath));
        }
        finally
        {
            if (File.Exists(outPath))
            {
                File.Delete(outPath);
            }
        }

        // Corrupt targetManifest trailer digest -> InvalidDataException with 0 bytes written.
        byte[] corruptTargetManifest = (byte[])targetManifest.Clone();
        corruptTargetManifest[^40] ^= 0x01;
        using var destination = new MemoryStream();

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            Builder.CreateAsync(
                new MemoryStream(baseManifest, writable: false),
                new MemoryStream(baseContent, writable: false),
                new MemoryStream(corruptTargetManifest, writable: false),
                new MemoryStream(targetContent, writable: false),
                destination,
                policy,
                CreationExecutions.Parse(executionName),
                CancellationToken.None));

        Assert.Equal(0, destination.Length);
    }

    [Fact]
    public async Task LazyBuffers_HandleZeroSmallMediumAndMultiBlockPatchesByteIdentically()
    {
        HashSuiteId suite = HashSuiteIds.Blake3256V1;

        // 1. Zero-entry patch (identical base and target): _blockBuffer stays unallocated.
        byte[] identical = CspBytes.CreateXorShiftBytes(256 * Kibibyte, 0x5EED7004u);
        byte[] identicalManifest = await CreationTestSupport.CreateManifestAsync(identical, suite);
        using (var zeroDest = new MemoryStream())
        {
            PatchInfo zeroInfo = await ChunkPatch.CreateAsync(
                new MemoryStream(identicalManifest, writable: false),
                new MemoryStream(identical, writable: false),
                new MemoryStream(identicalManifest, writable: false),
                new MemoryStream(identical, writable: false),
                zeroDest);
            Assert.Equal(0, zeroInfo.PayloadEntryCount);
            Assert.Equal(0, zeroInfo.PayloadBytes);
        }

        // 2. CspWriter lazy growth across 0 -> 64 KiB -> 1 MiB (pooled) -> >1 MiB -> >4 MiB (multi-block) -> Dispose.
        byte[] tcsm = await CspBytes.CreateCsmAsync(suite, 64 * Kibibyte);
        var entries = new List<CspPatchEntry>();
        int nextTargetIndex = 0;

        // 30 x 192 KiB raw entries = ~5.76 MiB total -> grows across 64 KiB, 128 KiB, 256 KiB, 512 KiB, 1 MiB, 2 MiB, 4 MiB+36 and flushes 2 PAYL blocks.
        for (int i = 0; i < 30; i++)
        {
            entries.Add(new CspPatchEntry(
                CspBytes.ChunkId((ulong)(i + 1)),
                (ulong)nextTargetIndex++,
                CspFormat.EncodingRaw,
                CspBytes.CreateXorShiftBytes(192 * Kibibyte, (uint)(0x5EED7100 + i)),
                []));
        }

        byte[] expected = new FixtureCspBuilder
        {
            HashSuite = suite,
            TargetManifest = tcsm,
            BlockBytes = CspWriter.DefaultPayloadBlockBytes,
        }.AddEntries(entries).Build();

        using var actualStream = new MemoryStream();
        CspWriteResult writeResult;
        using (var writer = new CspWriter(actualStream, suite))
        {
            await writer.WriteTargetManifestAsync(new MemoryStream(tcsm, writable: false), tcsm.Length, CancellationToken.None);
            foreach (CspPatchEntry entry in entries)
            {
                await writer.AddPayloadEntryAsync(
                    new CspPayloadEntry(entry.ChunkId, entry.FirstTargetIndex, entry.Encoding, entry.DictionaryChunkIds),
                    entry.StoredBytes,
                    CancellationToken.None);
            }

            writeResult = await writer.CompleteAsync(CancellationToken.None);
        }

        Assert.Equal(expected, actualStream.ToArray());
        Assert.Equal(2UL, writeResult.PaylCount);
        Assert.Equal((ulong)entries.Count, writeResult.PayloadEntryCount);

        // 3. End-to-end >4 MiB self-contained patch via ChunkPatch.CreateAsync + ApplyAsync.
        byte[] largeTarget = CspBytes.CreateXorShiftBytes((5 * Mebibyte) + (256 * Kibibyte), 0x5EED7005u);
        byte[] largeManifest = await CreationTestSupport.CreateManifestAsync(largeTarget, suite);
        byte[] largePatch = await CreationExecutions.CreateAsync(
            null,
            null,
            largeManifest,
            largeTarget,
            CspEncoderPolicy.Default with { Level = 0 },
            CspCreateExecution.Default);

        IReadOnlyList<CspSectionInfo> paylSections = CspBytes.FindSections(largePatch, CspFormat.Payload);
        Assert.True(paylSections.Count >= 2);
        string outPath = Path.Combine(Path.GetTempPath(), $"chunkshift-large-{Guid.NewGuid():N}.bin");
        try
        {
            PatchApplyResult apply = await ChunkPatch.ApplyAsync(
                new MemoryStream(largePatch, writable: false),
                outPath);
            Assert.True(apply.IsApplied);
            Assert.Equal(largeTarget, await File.ReadAllBytesAsync(outPath));
        }
        finally
        {
            if (File.Exists(outPath))
            {
                File.Delete(outPath);
            }
        }
    }
}
