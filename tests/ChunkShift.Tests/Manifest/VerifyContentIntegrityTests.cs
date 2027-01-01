using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

namespace ChunkShift.Tests.Manifest;

public sealed class VerifyContentIntegrityTests : IDisposable
{
    private const string FixtureDirectory = "Fixtures/CsmV1";
    private readonly string _tempDirectory;

    public VerifyContentIntegrityTests()
    {
        _tempDirectory = Path.Combine(
            Path.GetTempPath(),
            "chunkshift-verify-integrity-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(_tempDirectory);
    }

    public void Dispose()
    {
        try
        {
            if (Directory.Exists(_tempDirectory))
            {
                Directory.Delete(_tempDirectory, recursive: true);
            }
        }
        catch (IOException)
        {
        }
    }

    [Theory]
    [InlineData(0, "blake3")]
    [InlineData(1, "blake3")]
    [InlineData(16 * 1024 - 1, "blake3")]
    [InlineData(512 * 1024 + 37, "blake3")]
    [InlineData(0, "sha256")]
    [InlineData(1, "sha256")]
    [InlineData(512 * 1024 + 37, "sha256")]
    public async Task ValidContent_MemoryAndNonSeekable_MatchesVerifyAsyncWithBoundariesFalse(
        int length,
        string suiteName)
    {
        HashSuiteId suite = suiteName == "sha256"
            ? HashSuiteIds.Sha256V1
            : HashSuiteIds.Blake3256V1;
        byte[] content = CreateBytes(length, 0xC0FE_1860u + (uint)length);
        byte[] manifest = await CreateManifestAsync(content, suite);

        ManifestVerificationResult full = await ChunkManifest.VerifyAsync(
            new MemoryStream(content, writable: false),
            new MemoryStream(manifest, writable: false));
        Assert.True(full.IsValid);
        Assert.True(full.ContentBoundariesVerified);

        ManifestVerificationResult mem = await ChunkManifest.VerifyContentIntegrityAsync(
            new MemoryStream(content, writable: false),
            new MemoryStream(manifest, writable: false));
        Assert.True(mem.IsValid);
        Assert.False(mem.ContentBoundariesVerified);
        Assert.Equal(full.Manifest.ManifestId, mem.Manifest.ManifestId);
        Assert.Equal(full.Manifest.FileDigest, mem.Manifest.FileDigest);

        // Non-seekable 1-byte and alternating short reads on both content and manifest.
        using var nsContent = new ShortReadStream(content, [1, 7, 4096, 13], seekable: false);
        using var nsManifest = new ShortReadStream(manifest, [1, 3, 257], seekable: false);
        ManifestVerificationResult nonSeek = await ChunkManifest.VerifyContentIntegrityAsync(
            nsContent,
            nsManifest);
        Assert.True(nonSeek.IsValid);
        Assert.False(nonSeek.ContentBoundariesVerified);
        Assert.False(nsContent.Disposed);
        Assert.False(nsManifest.Disposed);
    }

    [Theory]
    [InlineData("blake3", false)]
    [InlineData("blake3", true)]
    [InlineData("sha256", false)]
    public async Task ValidAndMutatedLargeFile_ExercisesParallelFileStreamPath(
        string suiteName,
        bool asyncHandle)
    {
        HashSuiteId suite = suiteName == "sha256"
            ? HashSuiteIds.Sha256V1
            : HashSuiteIds.Blake3256V1;
        const int length = (5 << 20) + 12345; // > 4 MiB triggers parallel FileStream path
        byte[] content = CreateBytes(length, 0xABCD_1861u);
        byte[] manifest = await CreateManifestAsync(content, suite);
        string contentPath = WriteTemp("large.bin", content);

        FileOptions options = asyncHandle ? FileOptions.Asynchronous : FileOptions.None;
        using (var fs = new FileStream(contentPath, FileMode.Open, FileAccess.Read, FileShare.Read, 4096, options))
        {
            ManifestVerificationResult result = await ChunkManifest.VerifyContentIntegrityAsync(
                fs,
                new MemoryStream(manifest, writable: false));
            Assert.True(result.IsValid);
            Assert.False(result.ContentBoundariesVerified);
            Assert.Equal(length, fs.Position);
        }

        // Non-zero starting Position in a prefixed file.
        const int prefix = 137;
        byte[] prefixed = new byte[prefix + length];
        prefixed.AsSpan(0, prefix).Fill(0xEE);
        content.CopyTo(prefixed, prefix);
        string prefixedPath = WriteTemp("prefixed.bin", prefixed);
        using (var fs = File.OpenRead(prefixedPath))
        {
            fs.Position = prefix;
            ManifestVerificationResult result = await ChunkManifest.VerifyContentIntegrityAsync(
                fs,
                new MemoryStream(manifest, writable: false));
            Assert.True(result.IsValid);
            Assert.False(result.ContentBoundariesVerified);
            Assert.Equal(prefix + length, fs.Position);
        }

        // Single-byte mutation near start, middle, and end.
        foreach (int pos in new[] { 0, length / 2, length - 1 })
        {
            byte[] mutated = (byte[])content.Clone();
            mutated[pos] ^= 0x01;
            string mutatedPath = WriteTemp($"mut-{pos}.bin", mutated);
            using var fs = File.OpenRead(mutatedPath);
            ManifestVerificationResult result = await ChunkManifest.VerifyContentIntegrityAsync(
                fs,
                new MemoryStream(manifest, writable: false));
            Assert.Equal(ManifestVerificationFailure.Content, result.Failures);
            Assert.False(result.ContentBoundariesVerified);
        }

        // Truncated and extended files.
        string truncPath = WriteTemp("trunc.bin", content.AsSpan(0, length - 1).ToArray());
        using (var fs = File.OpenRead(truncPath))
        {
            ManifestVerificationResult result = await ChunkManifest.VerifyContentIntegrityAsync(
                fs,
                new MemoryStream(manifest, writable: false));
            Assert.Equal(ManifestVerificationFailure.Content, result.Failures);
            Assert.False(result.ContentBoundariesVerified);
        }

        byte[] extended = [.. content, 0x42];
        string extPath = WriteTemp("ext.bin", extended);
        using (var fs = File.OpenRead(extPath))
        {
            ManifestVerificationResult result = await ChunkManifest.VerifyContentIntegrityAsync(
                fs,
                new MemoryStream(manifest, writable: false));
            Assert.Equal(ManifestVerificationFailure.Content, result.Failures);
            Assert.False(result.ContentBoundariesVerified);
        }
    }

    [Fact]
    public async Task LargeFile_DamagedManifest_FallsBackToCdcWithBoundariesTrue()
    {
        const int length = (5 << 20) + 123;
        byte[] content = CreateBytes(length, 0xDEAD_1862u);
        byte[] manifest = await CreateManifestAsync(content, HashSuiteIds.Blake3256V1);

        // Corrupt stored ManifestId and repair FileDigest so only ManifestId fails.
        int cend = CsmBytes.FindSection(manifest, CsmFormat.ChunkEnd);
        manifest[CsmBytes.PayloadOffset(cend) + 16] ^= 0x01;
        CsmBytes.RewritePhysicalDigest(manifest);

        string path = WriteTemp("fallback-large.bin", content);
        using var fs = File.OpenRead(path);
        ManifestVerificationResult result = await ChunkManifest.VerifyContentIntegrityAsync(
            fs,
            new MemoryStream(manifest, writable: false));

        Assert.Equal(ManifestVerificationFailure.ManifestId, result.Failures);
        Assert.True(result.ContentBoundariesVerified);
    }

    [Fact]
    public async Task DamagedManifest_SeekableAndNonSeekable_MatchesVerifyAsync()
    {
        byte[] content = CreateBytes(400_000, 0x5555_1863u);
        byte[] baseManifest = await CreateManifestAsync(content, HashSuiteIds.Blake3256V1);

        // 1. Bad CBLK CRC.
        byte[] badCrc = (byte[])baseManifest.Clone();
        int cblk = CsmBytes.FindSection(badCrc, CsmFormat.ChunkBlock);
        badCrc[cblk + CsmBytes.GetSectionRecordLength(badCrc, cblk) - sizeof(uint)] ^= 0x01;
        CsmBytes.RewritePhysicalDigest(badCrc);

        // 2. Bad stored ManifestId.
        byte[] badMid = (byte[])baseManifest.Clone();
        int cend = CsmBytes.FindSection(badMid, CsmFormat.ChunkEnd);
        badMid[CsmBytes.PayloadOffset(cend) + 16] ^= 0x01;
        CsmBytes.RewritePhysicalDigest(badMid);

        // 3. Bad FileDigest.
        byte[] badDigest = (byte[])baseManifest.Clone();
        badDigest[badDigest.Length - CsmFormat.TrailerSize + 24] ^= 0x01;

        // 4. Bad CBLK ChunkId (with repaired CRC & FileDigest).
        byte[] badChunkId = (byte[])baseManifest.Clone();
        int cblk2 = CsmBytes.FindSection(badChunkId, CsmFormat.ChunkBlock);
        badChunkId[CsmBytes.PayloadOffset(cblk2) + CsmFormat.CblkPrefixSize + 1] ^= 0x01;
        int cblk2CrcOffset = cblk2 + CsmBytes.GetSectionRecordLength(badChunkId, cblk2) - sizeof(uint);
        System.Buffers.Binary.BinaryPrimitives.WriteUInt32LittleEndian(
            badChunkId.AsSpan(cblk2CrcOffset, sizeof(uint)),
            Crc32C.Compute(badChunkId.AsSpan(cblk2, cblk2CrcOffset - cblk2)));
        CsmBytes.RewritePhysicalDigest(badChunkId);

        foreach (byte[] manifest in new[] { badCrc, badMid, badDigest, badChunkId })
        {
            ManifestVerificationResult full = await ChunkManifest.VerifyAsync(
                new MemoryStream(content, writable: false),
                new MemoryStream(manifest, writable: false));

            ManifestVerificationResult integrity = await ChunkManifest.VerifyContentIntegrityAsync(
                new MemoryStream(content, writable: false),
                new MemoryStream(manifest, writable: false));

            Assert.Equal(full.Failures, integrity.Failures);
            Assert.True(integrity.ContentBoundariesVerified);
        }

        // Non-seekable valid content with bad stored ManifestId: reports ManifestId without Content.
        using var nsContent = new ShortReadStream(content, [64 * 1024], seekable: false);
        ManifestVerificationResult nsMid = await ChunkManifest.VerifyContentIntegrityAsync(
            nsContent,
            new MemoryStream(badMid, writable: false));
        Assert.Equal(ManifestVerificationFailure.ManifestId, nsMid.Failures);
        Assert.False(nsMid.ContentBoundariesVerified);

        // Non-seekable valid content with bad FileDigest: reports FileDigest without Content.
        using var nsContent2 = new ShortReadStream(content, [64 * 1024], seekable: false);
        ManifestVerificationResult nsDigest = await ChunkManifest.VerifyContentIntegrityAsync(
            nsContent2,
            new MemoryStream(badDigest, writable: false));
        Assert.Equal(ManifestVerificationFailure.FileDigest, nsDigest.Failures);
        Assert.False(nsDigest.ContentBoundariesVerified);

        // Non-seekable content with bad CBLK CRC: reports BlockCrc without falsely reporting Content.
        using var nsContent3 = new ShortReadStream(content, [64 * 1024], seekable: false);
        ManifestVerificationResult nsCrc = await ChunkManifest.VerifyContentIntegrityAsync(
            nsContent3,
            new MemoryStream(badCrc, writable: false));
        Assert.Equal(ManifestVerificationFailure.BlockCrc, nsCrc.Failures);
        // No entries were delivered from the first bad block, so content
        // is still unread and even a forward-only stream can use strict CDC.
        Assert.True(nsCrc.ContentBoundariesVerified);
    }

    [Fact]
    public async Task DeclaredDifferenceD1_FixedSliceManifest_AcceptedOnlyByIntegrityOnly()
    {
        byte[] content = CreateBytes(1 << 20, 0xD1D1_1864u);
        byte[] fixedManifest = await CreateFixedSliceManifestAsync(content, HashSuiteIds.Blake3256V1, 64 * 1024);

        ManifestVerificationResult full = await ChunkManifest.VerifyAsync(
            new MemoryStream(content, writable: false),
            new MemoryStream(fixedManifest, writable: false));
        Assert.Equal(ManifestVerificationFailure.Content, full.Failures);
        Assert.True(full.ContentBoundariesVerified);

        ManifestVerificationResult integrity = await ChunkManifest.VerifyContentIntegrityAsync(
            new MemoryStream(content, writable: false),
            new MemoryStream(fixedManifest, writable: false));
        Assert.True(integrity.IsValid);
        Assert.False(integrity.ContentBoundariesVerified);

        // Any content mutation still fails integrity-only verification.
        byte[] tampered = (byte[])content.Clone();
        tampered[12345] ^= 0x01;
        ManifestVerificationResult integrityTampered = await ChunkManifest.VerifyContentIntegrityAsync(
            new MemoryStream(tampered, writable: false),
            new MemoryStream(fixedManifest, writable: false));
        Assert.Equal(ManifestVerificationFailure.Content, integrityTampered.Failures);
        Assert.False(integrityTampered.ContentBoundariesVerified);
    }

    [Theory]
    [InlineData(255)]
    [InlineData(256)]
    [InlineData(257)]
    [InlineData(4095)]
    [InlineData(4096)]
    [InlineData(4097)]
    public async Task RecordedSlices_CrossBatchAndBlockLimits_WithoutProvingCdc(int records)
    {
        foreach (HashSuiteId suite in new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 })
        {
            // One byte per record is intentionally not a legal sequence of stable CDC cuts.
            byte[] content = CreateBytes(records, 0xC0FE_186Au);
            byte[] manifest = await CreateFixedSliceManifestAsync(content, suite, 1);
            using var source = new ShortReadStream(content, [1, 3, 5, 257], seekable: false);
            using var encoded = new ShortReadStream(manifest, [257, 1024, 17], seekable: false);
            var integrity = await ChunkManifest.VerifyContentIntegrityAsync(source, encoded);
            Assert.True(integrity.IsValid);
            Assert.Equal(records, integrity.Manifest.ChunkCount);
            Assert.False(integrity.ContentBoundariesVerified);

            var strict = await ChunkManifest.VerifyAsync(
                new MemoryStream(content, writable: false),
                new MemoryStream(manifest, writable: false));
            Assert.Equal(ManifestVerificationFailure.Content, strict.Failures);
            Assert.True(strict.ContentBoundariesVerified);

            content[^1] ^= 0x80;
            var damaged = await ChunkManifest.VerifyContentIntegrityAsync(
                new MemoryStream(content, writable: false),
                new MemoryStream(manifest, writable: false));
            Assert.Equal(ManifestVerificationFailure.Content, damaged.Failures);
            Assert.False(damaged.ContentBoundariesVerified);
        }
    }

    [Fact]
    public async Task BadSecondBlockCrc_OnlyRewindableContentCanFallBackAfterReading()
    {
        // The first valid CBLK exceeds a 4 MiB range. It starts content
        // reads before the reader suppresses the second CBLK's entries.
        const int recordBytes = 1025;
        byte[] content = CreateBytes(4097 * recordBytes, 0xC0FE_186Bu);
        byte[] manifest = await CreateFixedSliceManifestAsync(
            content, HashSuiteIds.Blake3256V1, recordBytes);
        int second = CsmBytes.FindSection(manifest, CsmFormat.ChunkBlock, occurrence: 1);
        manifest[second + CsmBytes.GetSectionRecordLength(manifest, second) - 1] ^= 1;
        CsmBytes.RewritePhysicalDigest(manifest);

        using var forward = new ShortReadStream(content, [1024, 8192], seekable: false);
        var partial = await ChunkManifest.VerifyContentIntegrityAsync(
            forward, new MemoryStream(manifest, writable: false));
        Assert.True(forward.ReadCalls > 0);
        Assert.Equal(ManifestVerificationFailure.BlockCrc, partial.Failures);
        Assert.False(partial.ContentBoundariesVerified);
        Assert.False(forward.Disposed);

        var strict = await ChunkManifest.VerifyAsync(
            new MemoryStream(content, writable: false),
            new MemoryStream(manifest, writable: false));
        Assert.Equal(ManifestVerificationFailure.BlockCrc | ManifestVerificationFailure.Content,
            strict.Failures);
        using var seekable = new MemoryStream(content, writable: false);
        var fallback = await ChunkManifest.VerifyContentIntegrityAsync(
            seekable, new MemoryStream(manifest, writable: false));
        Assert.Equal(strict.Failures, fallback.Failures);
        Assert.True(fallback.ContentBoundariesVerified);
        Assert.True(seekable.CanRead);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task InvalidTotals_FallbackRewindsOnlyToTheInitialPosition(bool file)
    {
        int length = file ? (5 << 20) + 99 : 400_000;
        byte[] content = CreateBytes(length, 0xC0FE_186Cu);
        byte[] manifest = await CreateManifestAsync(content, HashSuiteIds.Blake3256V1);
        int cend = CsmBytes.FindSection(manifest, CsmFormat.ChunkEnd);
        manifest[CsmBytes.PayloadOffset(cend) + 8] ^= 1;
        CsmBytes.RewritePhysicalDigest(manifest);

        var strict = await ChunkManifest.VerifyAsync(
            new MemoryStream(content, writable: false),
            new MemoryStream(manifest, writable: false));
        Assert.Equal(ManifestVerificationFailure.LogicalTotals, strict.Failures);
        byte[] prefixed = [0xAA, 0xBB, 0xCC, .. content];
        using Stream source = file
            ? File.OpenRead(WriteTemp("prefixed-totals.bin", prefixed))
            : new MemoryStream(prefixed, writable: false);
        source.Position = 3;
        var fallback = await ChunkManifest.VerifyContentIntegrityAsync(
            source, new MemoryStream(manifest, writable: false));
        Assert.Equal(strict.Failures, fallback.Failures);
        Assert.True(fallback.ContentBoundariesVerified);
        Assert.True(source.CanRead);

        using var forward = new ShortReadStream(content, [8192, 4096], seekable: false);
        var partial = await ChunkManifest.VerifyContentIntegrityAsync(
            forward, new MemoryStream(manifest, writable: false));
        Assert.Equal(ManifestVerificationFailure.LogicalTotals, partial.Failures);
        Assert.False(partial.ContentBoundariesVerified);
    }

    [Fact]
    public async Task DenseRanges_ReuseStorageAndVerifyTheShortFinalRange()
    {
        // More ranges than the producer, channel and four workers can hold.
        // These legal fixed slices exercise the record-count cap before 4 MiB.
        const int recordBytes = 64;
        const int records = 17 * 4096 + 13;
        byte[] content = CreateBytes(recordBytes * records, 0xC0FE_1868u);
        byte[] manifest = await CreateFixedSliceManifestAsync(content, HashSuiteIds.Blake3256V1, recordBytes);

        using var source = new MemoryStream(content, writable: false);
        using var metadata = new MemoryStream(manifest, writable: false);
        Assert.True((await ChunkManifest.VerifyContentIntegrityAsync(source, metadata)).IsValid);
        source.Position = metadata.Position = 0;

        // Both memory streams complete their reads synchronously. Two lists
        // of up to 4096 records fit the range budget.
        const long rangeBudget = 2L << 20;
#if NET8_0 && DEBUG
        // As in HashSuiteHasherTests, the unoptimized .NET 8 wrapper pays
        // the backend's 64 bytes per early call until the JIT tiers up.
        const long hashBudget = 64L * records;
#else
        const long hashBudget = 0;
#endif
        long start = GC.GetAllocatedBytesForCurrentThread();
        ManifestVerificationResult valid = await ChunkManifest.VerifyContentIntegrityAsync(source, metadata);
        long allocated = GC.GetAllocatedBytesForCurrentThread() - start;
        Assert.True(valid.IsValid);
        Assert.False(valid.ContentBoundariesVerified);
        Assert.Equal(records, valid.Manifest.ChunkCount);
        Assert.InRange(allocated, 0, rangeBudget + hashBudget);

        string path = WriteTemp("dense.bin", content);
        using (var file = File.OpenRead(path))
        {
            metadata.Position = 0;
            ManifestVerificationResult parallel = await ChunkManifest.VerifyContentIntegrityAsync(file, metadata);
            Assert.True(parallel.IsValid);
            Assert.Equal(valid.Manifest.ManifestId, parallel.Manifest.ManifestId);
            Assert.Equal(content.Length, file.Position);
        }

        content[^1] ^= 0x80;
        File.WriteAllBytes(path, content);
        using var changed = File.OpenRead(path);
        foreach (Stream input in new Stream[] { source, changed })
        {
            input.Position = metadata.Position = 0;
            ManifestVerificationResult invalid = await ChunkManifest.VerifyContentIntegrityAsync(input, metadata);
            Assert.Equal(ManifestVerificationFailure.Content, invalid.Failures);
        }
    }

    [Fact]
    public async Task CancellationDuringBufferGrowth_LeavesStreamsOpen()
    {
        // The first record uses five 1 MiB pieces. The last 2 MiB record
        // needs a larger buffer. Cancel during its first read.
        byte[] content = CreateBytes(7 << 20, 0xC0FE_1869u);
        byte[] manifest = await CreateFixedSliceManifestAsync(content, HashSuiteIds.Blake3256V1, 5 << 20);
        using var cancellation = new CancellationTokenSource();
        using var source = new ShortReadStream(content, [1 << 20], seekable: false,
            cancelOnRead: 6, cts: cancellation);
        using var metadata = new MemoryStream(manifest, writable: false);

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            ChunkManifest.VerifyContentIntegrityAsync(source, metadata, cancellation.Token));
        Assert.False(source.Disposed);
        Assert.True(metadata.CanRead);
    }

    [Fact]
    public async Task SingleRecordLargerThanRangeBytes_UsesIncrementalHashing()
    {
        // A valid CSM with one 5 MiB record (> 4 MiB RangeBytes).
        const int length = 5 << 20;
        byte[] content = CreateBytes(length, 0x9999_1865u);
        byte[] manifest = await CreateFixedSliceManifestAsync(content, HashSuiteIds.Blake3256V1, length);

        // Sequential path (MemoryStream).
        ManifestVerificationResult memOk = await ChunkManifest.VerifyContentIntegrityAsync(
            new MemoryStream(content, writable: false),
            new MemoryStream(manifest, writable: false));
        Assert.True(memOk.IsValid);
        Assert.False(memOk.ContentBoundariesVerified);

        // Parallel FileStream path (> 4 MiB).
        string path = WriteTemp("single-5m.bin", content);
        using (var fs = File.OpenRead(path))
        {
            ManifestVerificationResult fileOk = await ChunkManifest.VerifyContentIntegrityAsync(
                fs,
                new MemoryStream(manifest, writable: false));
            Assert.True(fileOk.IsValid);
            Assert.False(fileOk.ContentBoundariesVerified);
        }

        // Mutated byte near the end of the 5 MiB record fails.
        byte[] bad = (byte[])content.Clone();
        bad[length - 10] ^= 0x80;
        string badPath = WriteTemp("single-5m-bad.bin", bad);
        using (var fs = File.OpenRead(badPath))
        {
            ManifestVerificationResult fileBad = await ChunkManifest.VerifyContentIntegrityAsync(
                fs,
                new MemoryStream(manifest, writable: false));
            Assert.Equal(ManifestVerificationFailure.Content, fileBad.Failures);
        }
    }

    [Fact]
    public async Task AllCommittedCsmVectors_MatchVerifyAsyncOutcomeAndFlags()
    {
        string fixtureDir = Path.Combine(AppContext.BaseDirectory, FixtureDirectory);
        string[] vectors = [.. Directory.GetFiles(fixtureDir, "*.csm").Order(StringComparer.Ordinal)];
        Assert.NotEmpty(vectors);

        byte[] random = CreateBytes(4096, 0xC0FE_0401u);

        foreach (string vector in vectors)
        {
            byte[] manifest = await File.ReadAllBytesAsync(vector);
            foreach (byte[] content in new[] { Array.Empty<byte>(), random })
            {
                (string fullOutcome, ManifestVerificationFailure fullFlags) = await CaptureAsync(
                    () => ChunkManifest.VerifyAsync(
                        new MemoryStream(content, writable: false),
                        new MemoryStream(manifest, writable: false)));
                (string intOutcome, ManifestVerificationFailure intFlags) = await CaptureAsync(
                    () => ChunkManifest.VerifyContentIntegrityAsync(
                        new MemoryStream(content, writable: false),
                        new MemoryStream(manifest, writable: false)));

                Assert.Equal(fullOutcome, intOutcome);
                Assert.Equal(fullFlags, intFlags);
            }
        }
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(1024 * 1024)]
    public async Task InvalidStreamReadCount_ThrowsInvalidOperationException(int badCount)
    {
        byte[] content = CreateBytes(128 * 1024, 0x7777_1866u);
        byte[] manifest = await CreateManifestAsync(content, HashSuiteIds.Blake3256V1);
        using var badStream = new BadCountStream(badCount);

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            ChunkManifest.VerifyContentIntegrityAsync(
                badStream,
                new MemoryStream(manifest, writable: false)));
    }

    [Fact]
    public async Task Cancellation_PreCancelledAndMidRead_PropagatesWithoutDisposing()
    {
        byte[] content = CreateBytes(256 * 1024, 0x4444_1867u);
        byte[] manifest = await CreateManifestAsync(content, HashSuiteIds.Blake3256V1);

        using (var cts = new CancellationTokenSource())
        {
            cts.Cancel();
            using var contentStream = new ShortReadStream(content, [1024], seekable: false);
            using var manifestStream = new ShortReadStream(manifest, [64], seekable: false);

            await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
                ChunkManifest.VerifyContentIntegrityAsync(contentStream, manifestStream, cts.Token));
            Assert.False(contentStream.Disposed);
            Assert.False(manifestStream.Disposed);
        }

        using (var cts = new CancellationTokenSource())
        {
            using var contentStream = new ShortReadStream(content, [1024], seekable: false, cancelOnRead: 1, cts: cts);
            using var manifestStream = new MemoryStream(manifest, writable: false);

            await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
                ChunkManifest.VerifyContentIntegrityAsync(contentStream, manifestStream, cts.Token));
            Assert.False(contentStream.Disposed);
        }
    }

    [Theory]
    [InlineData(1, 1024)]       // short read
    [InlineData(1, 65536)]      // last content read
    [InlineData(2, 65536)]      // trailing byte probe
    public async Task Cancellation_StreamIgnoringToken_StopsAfterTheCurrentRead(
        int cancelOnRead, int readSize)
    {
        byte[] content = CreateBytes(65536, 0xC0FE_1869u);
        using var manifest = new MemoryStream(
            await CreateManifestAsync(content, HashSuiteIds.Blake3256V1), writable: false);
        using var source = new CancellationTokenSource();
        using var stream = new ShortReadStream(
            content, [readSize], seekable: false, cancelOnRead, source, ignoreCancellation: true);

        var canceled = await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            ChunkManifest.VerifyContentIntegrityAsync(stream, manifest, source.Token));
        Assert.Equal(source.Token, canceled.CancellationToken);
        Assert.Equal(cancelOnRead, stream.ReadCalls);
        Assert.False(stream.Disposed);
        Assert.True(manifest.CanRead);
    }

    [Fact]
    public async Task ManifestOnlyAndReader_ReportContentBoundariesVerifiedFalse()
    {
        byte[] content = CreateBytes(128 * 1024, 0x2222_1868u);
        byte[] manifest = await CreateManifestAsync(content, HashSuiteIds.Blake3256V1);

        ManifestVerificationResult manifestOnly = await ChunkManifest.VerifyManifestAsync(
            new MemoryStream(manifest, writable: false));
        Assert.True(manifestOnly.IsValid);
        Assert.False(manifestOnly.ContentBoundariesVerified);

        await using ManifestReader reader = await ManifestReader.OpenAsync(
            new MemoryStream(manifest, writable: false));
        var buffer = new ChunkInfo[64];
        while (await reader.ReadAsync(buffer) != 0)
        {
        }

        Assert.True(reader.VerificationResult!.IsValid);
        Assert.False(reader.VerificationResult.ContentBoundariesVerified);
    }

    private string WriteTemp(string name, byte[] bytes)
    {
        string path = Path.Combine(_tempDirectory, name);
        File.WriteAllBytes(path, bytes);
        return path;
    }

    private static async Task<(string Outcome, ManifestVerificationFailure Flags)> CaptureAsync(
        Func<Task<ManifestVerificationResult>> action)
    {
        try
        {
            ManifestVerificationResult result = await action();
            return ("result", result.Failures);
        }
        catch (InvalidDataException)
        {
            return ("invalid-data", ManifestVerificationFailure.None);
        }
        catch (NotSupportedException)
        {
            return ("not-supported", ManifestVerificationFailure.None);
        }
    }

    private static async Task<byte[]> CreateManifestAsync(byte[] content, HashSuiteId suite)
    {
        using var destination = new MemoryStream();
        _ = await ChunkManifest.CreateAsync(
            new MemoryStream(content, writable: false),
            destination,
            new ManifestCreationOptions { HashSuite = suite });
        return destination.ToArray();
    }

    internal static async Task<byte[]> CreateFixedSliceManifestAsync(
        byte[] content,
        HashSuiteId suite,
        int recordBytes)
    {
        ChunkScanConfiguration.ProfileRegistration registration =
            ChunkScanConfiguration.ResolveProfileRegistration(requested: null);
        using var destination = new MemoryStream();

        using (CsmEncoderSession encoder = await CsmEncoderSession.CreateAsync(
            destination,
            suite,
            registration.Id,
            registration.Fingerprint,
            includeBlockIndex: false,
            CancellationToken.None))
        {
            for (int offset = 0; offset < content.Length; offset += recordBytes)
            {
                int length = Math.Min(recordBytes, content.Length - offset);
                await encoder.AppendAsync(
                    new ChunkId(HashSuiteHasher.Hash(suite, content.AsSpan(offset, length))),
                    (uint)length,
                    CancellationToken.None);
            }

            _ = await encoder.CompleteAsync(CancellationToken.None);
        }

        return destination.ToArray();
    }

    private static byte[] CreateBytes(int length, uint seed)
    {
        byte[] bytes = new byte[length];
        uint state = seed == 0 ? 1u : seed;
        for (int i = 0; i < bytes.Length; i++)
        {
            state ^= state << 13;
            state ^= state >> 17;
            state ^= state << 5;
            bytes[i] = (byte)state;
        }
        return bytes;
    }

    private sealed class ShortReadStream(
        byte[] data,
        int[] schedule,
        bool seekable,
        int cancelOnRead = -1,
        CancellationTokenSource? cts = null,
        bool ignoreCancellation = false) : Stream
    {
        private int _position;
        private int _calls;

        public int ReadCalls => _calls;
        public bool Disposed { get; private set; }
        public override bool CanRead => true;
        public override bool CanSeek => seekable;
        public override bool CanWrite => false;
        public override long Length => seekable ? data.Length : throw new NotSupportedException();
        public override long Position
        {
            get => seekable ? _position : throw new NotSupportedException();
            set => _position = seekable ? checked((int)value) : throw new NotSupportedException();
        }

        public override int Read(byte[] buffer, int offset, int count) =>
            ReadCore(buffer.AsSpan(offset, count));

        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (!ignoreCancellation)
            {
                cancellationToken.ThrowIfCancellationRequested();
            }
            return ValueTask.FromResult(ReadCore(buffer.Span));
        }

        private int ReadCore(Span<byte> destination)
        {
            _calls++;
            if (cancelOnRead > 0 && _calls == cancelOnRead)
            {
                cts!.Cancel();
            }
            if (destination.IsEmpty || _position == data.Length)
            {
                return 0;
            }
            int limit = schedule[(_calls - 1) % schedule.Length];
            int count = Math.Min(Math.Min(limit, destination.Length), data.Length - _position);
            data.AsSpan(_position, count).CopyTo(destination);
            _position += count;
            return count;
        }

        protected override void Dispose(bool disposing)
        {
            Disposed = true;
            base.Dispose(disposing);
        }

        public override void Flush() => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }

    private sealed class BadCountStream(int returnCount) : Stream
    {
        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override int Read(byte[] buffer, int offset, int count) => returnCount;
        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default) =>
            ValueTask.FromResult(returnCount);
        public override void Flush() => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
