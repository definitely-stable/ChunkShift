using System.Buffers.Binary;
using System.IO.Pipelines;
using ChunkShift.Patching.Application;
using ChunkShift.Patching.Format;
using ChunkShift.Patching.Tests.Creation;
using ChunkShift.Patching.Tests.Format;
using ChunkShift.Primitives;

namespace ChunkShift.Patching.Tests.Application;

/// <summary>
/// Targeted tests for forward-only streaming CSP v1 application over
/// non-seekable streams: async producer-consumer pipes, zero-byte targets,
/// hostile oversized section headers, deferred D21 precedence, mid-stream
/// cancellation, single-pass read counting, and bounded allocations.
/// </summary>
public sealed class ForwardApplyTests : IDisposable
{
    private readonly string _directory =
        Directory.CreateTempSubdirectory("chunkshift-forward-apply-").FullName;

    public void Dispose() => Directory.Delete(_directory, recursive: true);

    public static TheoryData<string, string> ScenarioCases => ApplyRoundTripTests.ScenarioCases;

    [Theory]
    [MemberData(nameof(ScenarioCases))]
    public async Task PipeStream_ReconstructsEveryScenarioInSinglePass(
        string hashSuite,
        string scenarioName)
    {
        var suite = new HashSuiteId(hashSuite);
        PatchScenario scenario = PatchScenarios.Find(scenarioName);
        byte[] baseManifest = await CreationTestSupport.CreateManifestAsync(
            scenario.BaseContent,
            suite);
        byte[] targetManifest = await CreationTestSupport.CreateManifestAsync(
            scenario.TargetContent,
            suite);
        (byte[] patch, PatchInfo info) = await CreationTestSupport.CreatePatchAsync(
            scenario,
            baseManifest,
            targetManifest);

        // Stream the patch asynchronously through a bounded Pipe in small
        // network-sized frames while ApplyAsync consumes it concurrently.
        var pipe = new Pipe(new PipeOptions(
            pauseWriterThreshold: 32 * 1024,
            resumeWriterThreshold: 16 * 1024,
            useSynchronizationContext: false));

        Task producer = Task.Run(async () =>
        {
            int offset = 0;
            while (offset < patch.Length)
            {
                int count = Math.Min(4093, patch.Length - offset);
                await pipe.Writer.WriteAsync(patch.AsMemory(offset, count));
                offset += count;
            }

            await pipe.Writer.CompleteAsync();
        });

        await using Stream pipeStream = pipe.Reader.AsStream();
        Assert.False(pipeStream.CanSeek);

        string destination = Path.Combine(_directory, $"{scenarioName}-{hashSuite}.bin");
        PatchApplyResult result = scenario.SelfContained
            ? await ChunkPatch.ApplyAsync(pipeStream, destination)
            : await ChunkPatch.ApplyAsync(
                pipeStream,
                new ForwardOnlyReadStream(baseManifest),
                new MemoryStream(scenario.BaseContent, writable: false),
                destination);

        await producer;

        Assert.True(result.IsApplied, result.Failures.ToString());
        Assert.NotNull(result.Target);
        Assert.Equal(info.TargetManifestId, result.Target!.ManifestId);
        Assert.Equal(suite, result.Target.HashSuite);
        Assert.Equal(scenario.TargetContent, File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Theory]
    [InlineData("chunkshift.blake3-256.v1", nameof(ChunkingCheck.Off))]
    [InlineData("chunkshift.blake3-256.v1", nameof(ChunkingCheck.Sequential))]
    [InlineData("chunkshift.blake3-256.v1", nameof(ChunkingCheck.Overlapped))]
    [InlineData("chunkshift.blake3-256.v1", nameof(ChunkingCheck.Boundary))]
    [InlineData("chunkshift.sha256.v1", nameof(ChunkingCheck.Off))]
    [InlineData("chunkshift.sha256.v1", nameof(ChunkingCheck.Sequential))]
    [InlineData("chunkshift.sha256.v1", nameof(ChunkingCheck.Overlapped))]
    [InlineData("chunkshift.sha256.v1", nameof(ChunkingCheck.Boundary))]
    public async Task EmptyTarget_ZeroBytes_AppliesCleanlyOverNonSeekablePatch(
        string hashSuite,
        string checkName)
    {
        var suite = new HashSuiteId(hashSuite);
        ChunkingCheck check = Enum.Parse<ChunkingCheck>(checkName);
        byte[] emptyManifest = await CreationTestSupport.CreateManifestAsync([], suite);

        using var patchBuffer = new MemoryStream();
        PatchInfo info = await ChunkPatch.CreateAsync(
            new MemoryStream(emptyManifest, writable: false),
            new MemoryStream([], writable: false),
            patchBuffer);

        byte[] patch = patchBuffer.ToArray();
        string destination = Path.Combine(_directory, "empty.bin");
        File.WriteAllBytes(destination, [1, 2, 3, 4]);

        PatchApplyResult result = await CspApplier.ApplyAsync(
            new ForwardOnlyReadStream(patch),
            baseManifest: null,
            baseContent: null,
            destination,
            CspFormat.DefaultMaximumPayloadEntries,
            check,
            CancellationToken.None);

        Assert.True(result.IsApplied, result.Failures.ToString());
        Assert.Equal(info.TargetManifestId, result.Target!.ManifestId);
        Assert.Empty(File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Theory]
    [InlineData("TCSM")]
    [InlineData("PAYL")]
    [InlineData("PIDX")]
    [InlineData("AUX0")]
    public async Task HostileOversizedSectionPayloadLength_RejectsWithoutAllocating(string fourCc)
    {
        // Build a tiny crafted stream with valid PREAMBLE, a section declaring
        // ulong.MaxValue payload bytes, and a valid-looking 64-byte TRAILER.
        byte[] crafted = new byte[CspFormat.PreambleSize + CspFormat.SectionHeaderSize + CspFormat.TrailerSize];
        CspFormat.PreambleMagic.CopyTo(crafted);
        BinaryPrimitives.WriteUInt16LittleEndian(crafted.AsSpan(4), CspFormat.FormatMajor);
        BinaryPrimitives.WriteUInt16LittleEndian(crafted.AsSpan(6), CspFormat.PreambleSize);

        int sectionAt = CspFormat.PreambleSize;
        for (int i = 0; i < 4; i++)
        {
            crafted[sectionAt + i] = (byte)fourCc[i];
        }

        uint flags = fourCc == "AUX0" ? 0u : CspFormat.RequiredSectionFlag;
        BinaryPrimitives.WriteUInt32LittleEndian(crafted.AsSpan(sectionAt + 4), flags);
        BinaryPrimitives.WriteUInt64LittleEndian(crafted.AsSpan(sectionAt + 8), ulong.MaxValue);

        int trailerAt = crafted.Length - CspFormat.TrailerSize;
        CspFormat.TrailerMagic.CopyTo(crafted.AsSpan(trailerAt));
        BinaryPrimitives.WriteUInt16LittleEndian(crafted.AsSpan(trailerAt + 4), CspFormat.FormatMajor);
        BinaryPrimitives.WriteUInt16LittleEndian(crafted.AsSpan(trailerAt + 6), CspFormat.TrailerSize);
        BinaryPrimitives.WriteUInt64LittleEndian(crafted.AsSpan(trailerAt + 16), (ulong)crafted.Length);

        string destination = Path.Combine(_directory, "oversized.bin");
        long before = GC.GetAllocatedBytesForCurrentThread();

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            ChunkPatch.ApplyAsync(new ForwardOnlyReadStream(crafted), destination));

        long allocated = GC.GetAllocatedBytesForCurrentThread() - before;
        Assert.True(allocated < 4 * 1024 * 1024, $"Unexpected allocation: {allocated} bytes.");
        Assert.Empty(Directory.GetFileSystemEntries(_directory));
    }

    [Fact]
    public async Task MidStreamPatchCancellation_DeletesTempFileAndPreservesDestination()
    {
        PatchScenario scenario = PatchScenarios.Find(PatchScenarios.Inserted);
        byte[] baseManifest = await CreationTestSupport.CreateManifestAsync(
            scenario.BaseContent,
            HashSuiteIds.Blake3256V1);
        byte[] targetManifest = await CreationTestSupport.CreateManifestAsync(
            scenario.TargetContent,
            HashSuiteIds.Blake3256V1);
        (byte[] patch, _) = await CreationTestSupport.CreatePatchAsync(
            scenario,
            baseManifest,
            targetManifest);

        string destination = Path.Combine(_directory, "preserved.bin");
        byte[] original = [0xDE, 0xAD, 0xBE, 0xEF];
        File.WriteAllBytes(destination, original);

        using var cancellation = new CancellationTokenSource();
        using var patchStream = new CancellingForwardStream(patch, cancelAfterBytes: patch.Length / 2, cancellation);

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => ChunkPatch.ApplyAsync(
            patchStream,
            new ForwardOnlyReadStream(baseManifest),
            new MemoryStream(scenario.BaseContent, writable: false),
            destination,
            cancellation.Token));

        Assert.Equal(original, File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Fact]
    public async Task PatchFileDigestFailure_PrecedesBaseMismatchAndPublishesNothing()
    {
        PatchScenario scenario = PatchScenarios.Find(PatchScenarios.Inserted);
        byte[] baseManifest = await CreationTestSupport.CreateManifestAsync(
            scenario.BaseContent,
            HashSuiteIds.Blake3256V1);
        byte[] targetManifest = await CreationTestSupport.CreateManifestAsync(
            scenario.TargetContent,
            HashSuiteIds.Blake3256V1);
        (byte[] patch, _) = await CreationTestSupport.CreatePatchAsync(
            scenario,
            baseManifest,
            targetManifest);

        // Corrupt the stored TRAILER FileDigest AND supply a wrong base:
        // D21 requires Stage B+C (PatchFileDigest) to take precedence over
        // Stage E (BaseMismatch), even though BASE arrived earlier in the stream.
        byte[] badDigestPatch = (byte[])patch.Clone();
        badDigestPatch[^40] ^= 0xFF;

        byte[] wrongBase = CspBytes.CreateXorShiftBytes(scenario.BaseContent.Length, 0x5EED9001u);
        byte[] wrongManifest = await CreationTestSupport.CreateManifestAsync(
            wrongBase,
            HashSuiteIds.Blake3256V1);

        string destination = Path.Combine(_directory, "d21-order.bin");
        PatchApplyResult result = await ChunkPatch.ApplyAsync(
            new ForwardOnlyReadStream(badDigestPatch),
            new ForwardOnlyReadStream(wrongManifest),
            new MemoryStream(wrongBase, writable: false),
            destination);

        Assert.False(result.IsApplied);
        Assert.Equal(PatchApplyFailure.PatchFileDigest, result.Failures);
        Assert.Empty(Directory.GetFileSystemEntries(_directory));
    }

    [Fact]
    public async Task NonSeekablePatch_ReadsEveryPatchByteExactlyOnce()
    {
        PatchScenario scenario = PatchScenarios.Find(PatchScenarios.EditedChunks);
        byte[] baseManifest = await CreationTestSupport.CreateManifestAsync(
            scenario.BaseContent,
            HashSuiteIds.Blake3256V1);
        byte[] targetManifest = await CreationTestSupport.CreateManifestAsync(
            scenario.TargetContent,
            HashSuiteIds.Blake3256V1);
        (byte[] patch, _) = await CreationTestSupport.CreatePatchAsync(
            scenario,
            baseManifest,
            targetManifest);

        using var countingPatch = new CountingForwardStream(patch);
        string destination = Path.Combine(_directory, "single-pass.bin");

        PatchApplyResult result = await ChunkPatch.ApplyAsync(
            countingPatch,
            new ForwardOnlyReadStream(baseManifest),
            new MemoryStream(scenario.BaseContent, writable: false),
            destination);

        Assert.True(result.IsApplied, result.Failures.ToString());
        Assert.Equal(patch.LongLength, countingPatch.BytesRead);
        Assert.Equal(scenario.TargetContent, File.ReadAllBytes(destination));
    }

    private sealed class CancellingForwardStream(
        byte[] data,
        int cancelAfterBytes,
        CancellationTokenSource cancellation) : Stream
    {
        private int _position;

        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count) =>
            throw new NotSupportedException();

        public override ValueTask<int> ReadAsync(
            Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            cancellationToken.ThrowIfCancellationRequested();
            int take = Math.Min(Math.Min(buffer.Length, 4096), data.Length - _position);
            data.AsSpan(_position, take).CopyTo(buffer.Span);
            _position += take;

            if (_position >= cancelAfterBytes)
            {
                cancellation.Cancel();
            }

            return ValueTask.FromResult(take);
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }

    private sealed class CountingForwardStream(byte[] data) : Stream
    {
        private int _position;

        internal long BytesRead { get; private set; }

        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count) =>
            throw new NotSupportedException();

        public override ValueTask<int> ReadAsync(
            Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            cancellationToken.ThrowIfCancellationRequested();
            int take = Math.Min(buffer.Length, data.Length - _position);
            data.AsSpan(_position, take).CopyTo(buffer.Span);
            _position += take;
            BytesRead += take;
            return ValueTask.FromResult(take);
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
