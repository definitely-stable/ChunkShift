using System.Buffers.Binary;
using ChunkShift.Patching.Application;
using ChunkShift.Patching.Format;
using ChunkShift.Patching.Hashing;
using ChunkShift.Patching.Tests.Creation;
using ChunkShift.Patching.Tests.Format;
using ChunkShift.Primitives;

namespace ChunkShift.Patching.Tests.Application;

// Isolate process-wide allocation checks from other test collections. An async
// continuation may run on a different thread from the caller.
[CollectionDefinition(nameof(ForwardResourceTests), DisableParallelization = true)]
public sealed class ForwardAllocationIsolation;

[Collection(nameof(ForwardResourceTests))]
public sealed class ForwardResourceTests : IDisposable
{
    private readonly string _directory =
        Directory.CreateTempSubdirectory("chunkshift-forward-bounds-").FullName;

    public void Dispose() => Directory.Delete(_directory, recursive: true);

    [Theory]
    [InlineData("TCSM")]
    [InlineData("PAYL")]
    [InlineData("PIDX")]
    [InlineData("AUX0")]
    public async Task HostileOversizedSectionPayloadLength_RejectsWithoutAllocating(string fourCc)
    {
        byte[] content = [1, 2, 3];
        byte[] manifest = await CreationTestSupport.CreateManifestAsync(content, HashSuiteIds.Sha256V1);
        byte[] patch = BuildPatch(content, manifest);
        string destination = Path.Combine(_directory, "oversized.bin");

        // Start each section after an otherwise valid prefix. PAYL and PIDX
        // must reach their own readers, rather than fail the TCSM-first check.
        int offset = CspBytes.FindSection(patch, fourCc switch
        {
            "TCSM" => CspFormat.TargetManifest,
            "PAYL" => CspFormat.Payload,
            _ => CspFormat.PayloadIndex,
        }).Offset;
        if (fourCc == "AUX0")
        {
            "AUX0"u8.CopyTo(patch.AsSpan(offset));
            BinaryPrimitives.WriteUInt32LittleEndian(patch.AsSpan(offset + 4), 0);
        }

        // Test both overflowing UInt64 end offsets and representable lengths
        // that are larger than the actual stream (rule 7 before rule 9).
        foreach (ulong length in new[] { ulong.MaxValue, (ulong)long.MaxValue })
        {
            BinaryPrimitives.WriteUInt64LittleEndian(patch.AsSpan(offset + 8), length);
            var source = new ForwardOnlyReadStream(patch);
            long before = GC.GetTotalAllocatedBytes(precise: true);

            await Assert.ThrowsAsync<InvalidDataException>(() => ChunkPatch.ApplyAsync(source, destination));

            AssertBounded(before);
            Assert.Empty(Directory.GetFileSystemEntries(_directory));
        }
    }

    [Theory]
    [InlineData(nameof(ChunkingCheck.Boundary), 1_048_575)]
    [InlineData(nameof(ChunkingCheck.Boundary), 1_048_577)]
    [InlineData(nameof(ChunkingCheck.Sequential), 8_388_608)]
    [InlineData(nameof(ChunkingCheck.Overlapped), 8_388_608)]
    public async Task LongOptionalMetadataIsSkippedWithoutReplayingThePhysicalCsm(
        string checkName,
        int manifestLength)
    {
        byte[] content = CspBytes.CreateXorShiftBytes(4096, 42);
        byte[] canonical = await CreationTestSupport.CreateManifestAsync(content, HashSuiteIds.Sha256V1);
        byte[] extended = AddOptionalMetadata(canonical, manifestLength);
        ManifestVerificationResult expected = await ChunkManifest.VerifyManifestAsync(new MemoryStream(canonical));
        ManifestVerificationResult observed = await ChunkManifest.VerifyManifestAsync(new MemoryStream(extended));
        Assert.True(observed.IsValid);
        Assert.Equal(expected.Manifest.ManifestId, observed.Manifest.ManifestId);
        Assert.NotEqual(expected.Manifest.FileDigest, observed.Manifest.FileDigest);
        byte[] patch = BuildPatch(content, extended);
        string destination = Path.Combine(_directory, "metadata.bin");
        var source = new ForwardOnlyReadStream(patch);
        ChunkingCheck check = Enum.Parse<ChunkingCheck>(checkName);
        long before = GC.GetTotalAllocatedBytes(precise: true);

        PatchApplyResult result = await CspApplier.ApplyAsync(
            source,
            baseManifest: null,
            baseContent: null,
            destination,
            CspFormat.DefaultMaximumPayloadEntries,
            check,
            CancellationToken.None);

        AssertBounded(before);
        Assert.True(result.IsApplied, result.Failures.ToString());
        Assert.Equal(observed.Manifest.FileDigest, result.Target!.FileDigest);
        Assert.Equal(content, File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));

        // Alter only a skipped CSM byte. Re-chunking must never replace
        // verification of either input digest, or publish on their failure.
        patch[CspFormat.PreambleSize + CspFormat.SectionHeaderSize + (manifestLength / 2)] ^= 1;
        byte[] original = [9, 8, 7];
        File.WriteAllBytes(destination, original);
        PatchApplyResult corrupt = await CspApplier.ApplyAsync(
            new ForwardOnlyReadStream(patch),
            baseManifest: null,
            baseContent: null,
            destination,
            CspFormat.DefaultMaximumPayloadEntries,
            check,
            CancellationToken.None);

        Assert.Equal(PatchApplyFailure.EmbeddedManifest | PatchApplyFailure.PatchFileDigest, corrupt.Failures);
        Assert.Equal(original, File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task TrailerAndCrcPrecedeUnknownEncodingOnEitherInput(bool seekable)
    {
        byte[] content = [1, 2, 3];
        byte[] manifest = await CreationTestSupport.CreateManifestAsync(content, HashSuiteIds.Sha256V1);
        byte[] patch = BuildPatch(content, manifest);
        int payl = CspBytes.FindSection(patch, CspFormat.Payload).Offset;
        int entry = Assert.Single(CspBytes.ReadAllPaylEntries(patch)).RecordOffset;
        string destination = Path.Combine(_directory, "malformed.bin");

        Task<PatchApplyResult> ApplyAsync() => ChunkPatch.ApplyAsync(
            seekable ? new MemoryStream(patch) : new ForwardOnlyReadStream(patch),
            destination);

        // A bad PAYL CRC masks the unsupported encoding. With the CRC
        // repaired, the encoding beats a stale PIDX and FileDigest.
        patch[entry + 36] = 0xff;
        await Assert.ThrowsAsync<InvalidDataException>(ApplyAsync);

        CspBytes.RewriteSectionCrc(patch, payl);
        await Assert.ThrowsAsync<NotSupportedException>(ApplyAsync);

        patch[^CspFormat.TrailerSize] ^= 1;
        await Assert.ThrowsAsync<InvalidDataException>(ApplyAsync);
        Assert.Empty(Directory.GetFiles(_directory));
    }

    [Fact]
    public async Task MatchingLargeDeclarationsDoNotReserveMissingPayloadOrBaseBytes()
    {
        const int length = 32 * 1024 * 1024;
        byte[] tiny = [7];
        var id = new ChunkId(PatchHashing.Hash(HashSuiteIds.Sha256V1, tiny));
        byte[] manifest = await SingleRecordAsync(id, length);
        ManifestVerificationResult target = await ChunkManifest.VerifyManifestAsync(new MemoryStream(manifest));
        Assert.True(target.IsValid);
        string destination = Path.Combine(_directory, "missing.bin");

        // A valid embedded CSM and a PAYL length that agrees with it do
        // not prove that the declared bytes exist in the forward stream.
        byte[] patch = BuildPatch(tiny, manifest);
        CspSectionInfo payl = CspBytes.FindSection(patch, CspFormat.Payload);
        int entry = Assert.Single(CspBytes.ReadAllPaylEntries(patch)).RecordOffset;
        BinaryPrimitives.WriteUInt32LittleEndian(patch.AsSpan(entry + 32), length);
        BinaryPrimitives.WriteUInt64LittleEndian(
            patch.AsSpan(payl.Offset + 8),
            payl.PayloadLength + length - 1);

        long before = GC.GetTotalAllocatedBytes(precise: true);
        await Assert.ThrowsAsync<InvalidDataException>(() => ChunkPatch.ApplyAsync(
            new ForwardOnlyReadStream(patch), destination));
        AssertBounded(before);

        // A matching base manifest is independent of the actual base length.
        byte[] reuse = new CspPatchBuilder
        {
            TargetManifest = manifest,
            ExpectedBase = target.Manifest.ManifestId,
        }.Build();

        before = GC.GetTotalAllocatedBytes(precise: true);
        PatchApplyResult result = await ChunkPatch.ApplyAsync(
            new ForwardOnlyReadStream(reuse),
            new ForwardOnlyReadStream(manifest),
            new MemoryStream(tiny),
            destination);

        AssertBounded(before);
        Assert.Equal(PatchApplyFailure.BaseChunk, result.Failures);
        Assert.Empty(Directory.GetFiles(_directory));
    }

    [Fact]
    public async Task ImpossibleFrameExtentFailsBeforeLargeOutputAllocationButAfterDigest()
    {
        const int length = 32 * 1024 * 1024;
        var id = new ChunkId(PatchHashing.Hash(HashSuiteIds.Sha256V1, [7]));
        var builder = new CspPatchBuilder { TargetManifest = await SingleRecordAsync(id, length) };
        builder.Entries.Add(new CspPatchEntry(id, 0, CspFormat.EncodingZstd, RleFrame(length, 1), []));
        byte[] patch = builder.Build();
        string destination = Path.Combine(_directory, "impossible.bin");

        long before = GC.GetTotalAllocatedBytes(precise: true);
        await Assert.ThrowsAsync<InvalidDataException>(() => ChunkPatch.ApplyAsync(
            new ForwardOnlyReadStream(patch), destination));
        AssertBounded(before);

        patch[^40] ^= 1;
        PatchApplyResult result = await ChunkPatch.ApplyAsync(new ForwardOnlyReadStream(patch), destination);
        Assert.Equal(PatchApplyFailure.PatchFileDigest, result.Failures);
        Assert.Empty(Directory.GetFiles(_directory));
    }

    [Theory]
    [InlineData("raw")]
    [InlineData("base")]
    [InlineData("zstd")]
    public async Task LargeUnregisteredRecordStillApplies(string source)
    {
        const int length = 2 * 1024 * 1024;
        byte[] content = new byte[length];
        Array.Fill(content, (byte)7);
        var id = new ChunkId(PatchHashing.Hash(HashSuiteIds.Sha256V1, content));
        byte[] manifest = await SingleRecordAsync(id, length);
        var builder = new CspPatchBuilder { TargetManifest = manifest };
        if (source == "base")
        {
            builder.ExpectedBase = (await ChunkManifest.VerifyManifestAsync(new MemoryStream(manifest)))
                .Manifest.ManifestId;
        }
        else
        {
            bool compressed = source == "zstd";
            builder.Entries.Add(new CspPatchEntry(
                id,
                0,
                compressed ? CspFormat.EncodingZstd : CspFormat.EncodingRaw,
                compressed ? RleFrame(length, 16) : content,
                []));
        }

        string destination = Path.Combine(_directory, "large.bin");
        var patch = new ForwardOnlyReadStream(builder.Build());
        PatchApplyResult result = source == "base"
            ? await ChunkPatch.ApplyAsync(patch, new ForwardOnlyReadStream(manifest), new MemoryStream(content), destination)
            : await ChunkPatch.ApplyAsync(patch, destination);
        Assert.True(result.IsApplied, result.Failures.ToString());
        Assert.Equal(content, File.ReadAllBytes(destination));
    }

    private static Task<byte[]> SingleRecordAsync(ChunkId id, int length) =>
        RecutManifests.WriteRecordsAsync(
            [(id, length)],
            HashSuiteIds.Sha256V1,
            new ChunkingProfileId("fixture.csm.synthetic.v1"),
            new ProfileFingerprint(Hash256.FromBytes(new byte[32])));

    // Non-single-segment zstd frame, 1 MiB window, 128 KiB RLE blocks.
    private static byte[] RleFrame(int contentSize, int blocks)
    {
        byte[] frame = new byte[10 + (4 * blocks)];
        ReadOnlySpan<byte> prefix = [0x28, 0xb5, 0x2f, 0xfd, 0x80, 0x50];
        prefix.CopyTo(frame);
        BinaryPrimitives.WriteUInt32LittleEndian(frame.AsSpan(6), (uint)contentSize);
        for (int i = 0; i < blocks; i++)
        {
            int offset = 10 + (4 * i);
            uint header = (131072u << 3) | 2u | (i == blocks - 1 ? 1u : 0u);
            BinaryPrimitives.WriteUInt32LittleEndian(frame.AsSpan(offset), header);
            frame[offset + 3] = 7;
        }

        return frame;
    }

    private static void AssertBounded(long before)
    {
        long allocated = GC.GetTotalAllocatedBytes(precise: true) - before;
        Assert.InRange(allocated, 0, (4 * 1024 * 1024) - 1);
    }

    private static byte[] BuildPatch(byte[] content, byte[] manifest)
    {
        var builder = new CspPatchBuilder { TargetManifest = manifest };
        var id = new ChunkId(PatchHashing.Hash(HashSuiteIds.Sha256V1, content));
        builder.Entries.Add(new CspPatchEntry(id, 0, CspFormat.EncodingRaw, content, []));
        return builder.Build();
    }

    // CSM §§9, 11, 12. Insert AUX0 before FOOT in a manifest without BIDX.
    // No earlier section moves. Only trailer fields and physical digest change.
    private static byte[] AddOptionalMetadata(byte[] canonical, int size)
    {
        const int trailerSize = 64;
        int foot = checked((int)BinaryPrimitives.ReadUInt64LittleEndian(canonical.AsSpan(canonical.Length - trailerSize + 8)));
        int padding = size - canonical.Length;
        byte[] extended = new byte[size];
        canonical.AsSpan(0, foot).CopyTo(extended);
        "AUX0"u8.CopyTo(extended.AsSpan(foot));
        BinaryPrimitives.WriteUInt64LittleEndian(extended.AsSpan(foot + 8), checked((ulong)(padding - 16)));
        canonical.AsSpan(foot).CopyTo(extended.AsSpan(foot + padding));

        Span<byte> trailer = extended.AsSpan(size - trailerSize);
        BinaryPrimitives.WriteUInt64LittleEndian(trailer[8..], (ulong)(foot + padding));
        BinaryPrimitives.WriteUInt64LittleEndian(trailer[16..], (ulong)size);
        PatchHashing.Hash(HashSuiteIds.Sha256V1, extended.AsSpan(0, size - trailerSize)).CopyTo(trailer[24..]);
        return extended;
    }
}
