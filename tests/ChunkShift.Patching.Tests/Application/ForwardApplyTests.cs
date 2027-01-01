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
/// deferred D21 precedence, mid-stream cancellation and single-pass read counting.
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

    [Theory]
    [InlineData(nameof(ChunkingCheck.Boundary), false)]
    [InlineData(nameof(ChunkingCheck.Boundary), true)]
    [InlineData(nameof(ChunkingCheck.Overlapped), false)]
    [InlineData(nameof(ChunkingCheck.Overlapped), true)]
    public async Task PhysicalEofFailureAfterTheWriteKeepsTheOriginal(string checkName, bool cancel)
    {
        byte[] content = CspBytes.CreateXorShiftBytes(4096, 73);
        byte[] manifest = await CreationTestSupport.CreateManifestAsync(content, HashSuiteIds.Sha256V1);
        using var buffer = new MemoryStream();
        await ChunkPatch.CreateAsync(new MemoryStream(manifest), new MemoryStream(content), buffer);

        string destination = Path.Combine(_directory, "previous.bin");
        byte[] original = [9, 8, 7];
        File.WriteAllBytes(destination, original);

        using var cancellation = new CancellationTokenSource();
        bool observed = false;
        using var source = new CountingForwardStream(buffer.ToArray(), () =>
        {
            // The body is complete, but physical EOF has yet to confirm the
            // trailer. A temporary file must exist, with the old target intact.
            observed = true;
            Assert.Equal(original, File.ReadAllBytes(destination));
            Assert.Single(Directory.GetFiles(_directory, "*.tmp"));
            if (cancel)
            {
                cancellation.Cancel();
                return;
            }

            throw new IOException("Final input read failed.");
        });

        Task<PatchApplyResult> operation = CspApplier.ApplyAsync(
            source,
            baseManifest: null,
            baseContent: null,
            destination,
            CspFormat.DefaultMaximumPayloadEntries,
            Enum.Parse<ChunkingCheck>(checkName),
            cancellation.Token);
        if (cancel)
        {
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => operation);
        }
        else
        {
            await Assert.ThrowsAsync<IOException>(() => operation);
        }

        Assert.True(observed);
        Assert.Equal(original, File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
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

    private sealed class CountingForwardStream(byte[] data, Action? atEnd = null) : Stream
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
            if (take == 0 && !buffer.IsEmpty)
            {
                atEnd?.Invoke();
            }

            return ValueTask.FromResult(take);
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
