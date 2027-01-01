using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.Tests;

public sealed class VerifiedPackSessionTests : IDisposable
{
    private static readonly RawPackReadLimits Limits = new(4096, 8, 1024, 1024);
    private static readonly Hash256 Generation = Hash256.FromBytes(SHA256.HashData("generation"u8));
    // Two bytes plus their little-endian CRC32C. Both frames have CRC32C 0x48674bc7.
    private static readonly byte[] Frame = [0, 1, 209, 244, 10, 3];
    private static readonly byte[] Changed = [0, 2, 37, 7, 90, 16];
    private static readonly byte[] Small = "xy"u8.ToArray();
    private static readonly byte[] Other = "abc"u8.ToArray();
    private readonly string _path = Path.GetTempFileName();

    public void Dispose() => File.Delete(_path);

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task FirstReadVerifiesAndNeitherMissNorHitExposesProofBytes(bool blake)
    {
        HashSuiteId suite = blake ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        using var session = await OpenAsync(await WriteAsync(suite));
        ChunkObjectKey key = Key(Frame, suite);
        Assert.Equal(0, session.Count);
        Assert.Equal(0, session.VerifiedBytes);

        byte[] first = await session.ReadAsync(key, Frame.Length);
        Assert.Equal(Frame, first);
        Assert.Equal(0, session.Hits);
        Assert.Equal(Frame.Length, session.VerifiedBytes);
        first[0] ^= 1;
        byte[] second = await session.ReadAsync(key, Frame.Length);
        Assert.Equal(Frame, second);
        second[^1] ^= 1;
        Assert.Equal(Frame, await session.ReadAsync(key, Frame.Length));
        Assert.Equal(2, session.Hits);
        Assert.Equal(2 * Frame.Length, session.AvoidedBytes);
        Assert.Equal(Frame.Length, session.VerifiedBytes);
        Assert.Equal(Frame.Length, session.RetainedBytes);
    }

    [Fact]
    public async Task ReopenNewGenerationAndPackReplacementEachRequireFreshVerification()
    {
        RawPackDescriptor original = await WriteAsync();
        Hash256 next = Hash256.FromBytes(SHA256.HashData("next"u8));
        await AssertColdAsync(original, Generation);
        await AssertColdAsync(original, Generation);
        await AssertColdAsync(original, next);

        RawPackDescriptor replacement = await WriteAsync();
        await Assert.ThrowsAsync<InvalidDataException>(() => OpenAsync(original));
        await Assert.ThrowsAsync<InvalidDataException>(() => OpenAsync(replacement with { PackId = original.PackId }));
        await Assert.ThrowsAsync<InvalidDataException>(() => OpenAsync(replacement with { PackDigest = original.PackDigest }));
        await AssertColdAsync(replacement, next);

        async Task AssertColdAsync(RawPackDescriptor pack, Hash256 generation)
        {
            using var session = await OpenAsync(pack, generation: generation);
            Assert.Equal(generation, session.Generation);
            Assert.Equal(pack.PackId.Value, session.PackId);
            Assert.Equal(pack.PackDigest.Value, session.PackDigest);
            Assert.Equal(Frame, await session.ReadAsync(Key(Frame), Frame.Length));
            Assert.Equal(Frame.Length, session.VerifiedBytes);
            Assert.Equal(0, session.Hits);
            Assert.Equal(1, session.Count);
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task WarmEntryCannotAuthorizeAnotherSuiteOrLength(bool wrongSuite)
    {
        using var session = await OpenAsync(await WriteAsync());
        ChunkObjectKey key = Key(Frame);
        await session.ReadAsync(key, Frame.Length);
        if (wrongSuite)
        {
            var other = new ChunkObjectKey(HashSuiteIds.Blake3256V1, key.ChunkId);
            await Assert.ThrowsAsync<KeyNotFoundException>(() => session.ReadAsync(other, Frame.Length).AsTask());
        }
        else
        {
            await Assert.ThrowsAsync<InvalidDataException>(() => session.ReadAsync(key, Frame.Length + 1).AsTask());
        }

        AssertInvalidated(session);
        await Assert.ThrowsAsync<ObjectDisposedException>(() => session.ReadAsync(key, Frame.Length).AsTask());
    }

    [Fact]
    public async Task CorruptFrameBeforeOpenFailsEvenWithMatchingPhysicalDigestAndCrc()
    {
        RawPackDescriptor pack = await WriteAsync();
        byte[] bytes = await File.ReadAllBytesAsync(_path);
        Changed.CopyTo(bytes, RawPackLayout.HeaderBytes);
        await File.WriteAllBytesAsync(_path, bytes);
        var digest = new RawPackDigest(Hash256.FromBytes(SHA256.HashData(bytes)));
        await Assert.ThrowsAsync<InvalidDataException>(() => OpenAsync(pack with { PackDigest = digest }));
    }

    [Theory]
    [InlineData(false, false)]
    [InlineData(true, false)]
    [InlineData(false, true)]
    [InlineData(true, true)]
    public async Task InPlaceChangeInvalidatesAllEntriesEvenWhenCrcAndLengthMatch(bool warm, bool scrub)
    {
        RawPackDescriptor pack = await WriteAsync();
        using var session = await OpenAsync(pack);
        await session.ReadAsync(Key(Small), Small.Length);
        if (warm) await session.ReadAsync(Key(Frame), Frame.Length);

        if (OperatingSystem.IsWindows())
        {
            Assert.ThrowsAny<IOException>(() => File.OpenHandle(_path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite));
            return;
        }
        using var writer = File.OpenHandle(_path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite);
        Assert.Equal(RawPackCrc32C.Append(uint.MaxValue, Frame), RawPackCrc32C.Append(uint.MaxValue, Changed));
        RandomAccess.Write(writer, Changed, RawPackLayout.HeaderBytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => scrub
            ? session.ScrubAsync()
            : session.ReadAsync(Key(Frame), Frame.Length).AsTask());
        AssertInvalidated(session);
    }

    [Fact]
    public async Task AppendedBytesInvalidateAnUnchangedWarmFrame()
    {
        RawPackDescriptor pack = await WriteAsync();
        using var session = await OpenAsync(pack);
        await session.ReadAsync(Key(Frame), Frame.Length);
        if (OperatingSystem.IsWindows())
        {
            Assert.ThrowsAny<IOException>(() => File.OpenHandle(_path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite));
            return;
        }
        using var writer = File.OpenHandle(_path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite);
        RandomAccess.Write(writer, [0], pack.PhysicalBytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => session.ReadAsync(Key(Frame), Frame.Length).AsTask());
        AssertInvalidated(session);
    }

    [Theory]
    [InlineData(2, 5)] // Entry limit includes the empty frame.
    [InlineData(3, 4)] // Byte limit alone forces eviction.
    public async Task FifoEvictionCountsEmptyFramesAndOversizeBypassPreservesEntries(int entries, int bytes)
    {
        using var session = await OpenAsync(await WriteAsync(), new VerificationBudget(entries, bytes));
        await session.ReadAsync(Key(Small), Small.Length);
        await session.ReadAsync(Key([]), 0);
        Assert.Equal(2, session.Count);
        Assert.Equal(Small.Length, session.RetainedBytes);
        for (int i = 0; i < 2; i++)
            Assert.Equal(Frame, await session.ReadAsync(Key(Frame), Frame.Length));
        Assert.Equal(0, session.Hits);
        Assert.Equal(2 * Frame.Length + Small.Length, session.VerifiedBytes);
        await session.ReadAsync(Key(Small), Small.Length); // A hit does not change FIFO order.
        Assert.Equal(1, session.Hits);

        await session.ReadAsync(Key(Other), Other.Length);
        Assert.Equal(2, session.Count);
        Assert.Equal(Other.Length, session.RetainedBytes);
        Assert.Empty(await session.ReadAsync(Key([]), 0));
        Assert.Equal(2, session.Hits);
        await session.ReadAsync(Key(Small), Small.Length);
        Assert.Equal(2, session.Hits);
        Assert.InRange(session.RetainedBytes, 0, bytes);
    }

    [Fact]
    public async Task EvictionNeverOverwritesCallerArraysOrTransfersVerificationToAnotherFrame()
    {
        byte[] left = "left"u8.ToArray();
        byte[] right = "rght"u8.ToArray();
        RawPackDescriptor descriptor;
        await using (var file = File.Create(_path))
        using (var writer = new PrivateRawPackWriter(file, new(4096, 4096, 8, 1024), HashSuiteIds.Sha256V1))
        {
            await writer.AppendMemoryAsync(left, Key(left));
            await writer.AppendMemoryAsync(right, Key(right));
            descriptor = await writer.CompleteAsync();
        }

        using var session = await OpenAsync(descriptor, new(1, left.Length));
        var first = await session.ReadAsync(Key(left), left.Length);
        var hit = await session.ReadAsync(Key(left), left.Length);
        var replaced = await session.ReadAsync(Key(right), right.Length);
        Assert.Equal(left, first);
        Assert.Equal(left, hit);
        Assert.Equal(right, replaced);
        first[0] ^= 1;
        hit[1] ^= 1;
        replaced[2] ^= 1;
        Assert.Equal(right, await session.ReadAsync(Key(right), right.Length));
        Assert.Equal(left, await session.ReadAsync(Key(left), left.Length));
        Assert.Equal(2, session.Hits);
        Assert.Equal(3 * left.Length, session.VerifiedBytes);
        Assert.Equal(left.Length, session.RetainedBytes);
    }

    [Fact]
    public async Task DisabledCacheAlwaysVerifiesAndNegativeBudgetsAreRejected()
    {
        RawPackDescriptor pack = await WriteAsync();
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => OpenAsync(pack, new VerificationBudget(-1, 1)));
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => OpenAsync(pack, new VerificationBudget(1, -1)));
        using var session = await OpenAsync(pack, default(VerificationBudget));
        await session.ReadAsync(Key([]), 0);
        await session.ReadAsync(Key(Frame), Frame.Length);
        await session.ReadAsync(Key(Frame), Frame.Length);
        Assert.Equal(2 * Frame.Length, session.VerifiedBytes);
        Assert.Equal(0, session.Count);
        Assert.Equal(0, session.RetainedBytes);
        Assert.Equal(0, session.Hits);
    }

    [Fact]
    public async Task CancellationAfterLogicalVerificationCannotPublishFirstEntry()
    {
        using var cancel = new CancellationTokenSource();
        using var session = await OpenAsync(await WriteAsync(), beforeAdmission: cancel.Cancel);
        var error = await Assert.ThrowsAnyAsync<OperationCanceledException>(
            () => session.ReadAsync(Key(Frame), Frame.Length, cancel.Token).AsTask());
        Assert.Equal(cancel.Token, error.CancellationToken);
        Assert.Equal(0, session.VerifiedBytes);
        AssertInvalidated(session);
    }

    [Fact]
    public async Task FailureBeforeAdmissionDropsPreviouslyVerifiedEntries()
    {
        var failure = new IOException("Injected admission failure.");
        int calls = 0;
        using var session = await OpenAsync(await WriteAsync(), beforeAdmission: () =>
        {
            if (++calls == 2) throw failure;
        });
        await session.ReadAsync(Key(Small), Small.Length);
        var error = await Assert.ThrowsAsync<IOException>(() => session.ReadAsync(Key(Frame), Frame.Length).AsTask());
        Assert.Same(failure, error);
        AssertInvalidated(session);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task IndependentReaderProgressesWhileSameHandleRejectsOverlap(bool disposeInFlight)
    {
        RawPackDescriptor pack = await WriteAsync();
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        using var first = await OpenAsync(pack, beforeAdmission: () =>
        {
            entered.SetResult();
            Assert.True(release.Wait(TimeSpan.FromSeconds(30)));
        });
        using var second = await OpenAsync(pack);
        ChunkObjectKey key = Key(Frame);
        Task<byte[]> pending = Task.Run(() => first.ReadAsync(key, Frame.Length).AsTask());
        try
        {
            await entered.Task.WaitAsync(TimeSpan.FromSeconds(10));
            await Assert.ThrowsAsync<InvalidOperationException>(() => first.ReadAsync(key, Frame.Length).AsTask());
            Assert.Equal(Frame, await second.ReadAsync(key, Frame.Length));
            Assert.Equal(Frame.Length, second.VerifiedBytes);
            Assert.Equal(0, second.Hits);
            if (disposeInFlight) first.Dispose();
        }
        finally
        {
            release.Set();
        }

        if (disposeInFlight)
        {
            await Assert.ThrowsAsync<ObjectDisposedException>(() => pending);
            AssertInvalidated(first);
        }
        else
        {
            Assert.Equal(Frame, await pending);
            Assert.Equal(Frame.Length, first.VerifiedBytes);
            Assert.Equal(1, first.Count);
        }
    }

    [Fact]
    public async Task DownloadRequiresAPinnedVersionAndVerifiedWholeObject()
    {
        var pack = await WriteAsync();
        var v1 = new RemoteObjectVersion("bucket/a", "v1");
        var v2 = v1 with { Version = "v2" };
        Task<VerifiedPackSession> Download(RemoteObjectVersion requested, RemoteObjectVersion observed) =>
            VerifiedPackSession.OpenDownloadedAsync(_path, Generation, pack, Limits, new(3, 100), requested, observed);

        foreach (var missing in new[] { default, new RemoteObjectVersion("bucket/a", ""), v1 with { Version = "null" } })
            await Assert.ThrowsAsync<InvalidDataException>(() => Download(missing, missing));
        await Assert.ThrowsAsync<InvalidDataException>(() => Download(v1, v2));
        await Assert.ThrowsAsync<InvalidDataException>(() => Download(v1, v1 with { ObjectName = "bucket/b" }));
        using (var first = await Download(v1, v1))
        {
            await first.ReadAsync(Key(Frame), Frame.Length);
            await first.ReadAsync(Key(Frame), Frame.Length);
            Assert.Equal(1, first.Hits);
            Assert.Equal(v1, first.Remote);
            using var next = await Download(v2, v2);
            Assert.Equal(v2, next.Remote);
            Assert.Equal(Frame, await next.ReadAsync(Key(Frame), Frame.Length));
            Assert.Equal(0, next.Hits);
        }

        // Even a version match cannot promote a different or incomplete response.
        var data = await File.ReadAllBytesAsync(_path);
        data[RawPackLayout.HeaderBytes] ^= 1;
        await File.WriteAllBytesAsync(_path, data);
        await Assert.ThrowsAsync<InvalidDataException>(() => Download(v1, v1));
        await File.WriteAllBytesAsync(_path, Frame);
        await Assert.ThrowsAsync<InvalidDataException>(() => Download(v1, v1));
    }

    [Fact]
    public async Task MutablePathsRevalidateEvenWhenTheRequestedBytesStillMatch()
    {
        var pack = await WriteAsync();
        Task<byte[]> Read() => VerifiedPackSession.ReadExternalAsync(_path, Generation, pack, Limits,
            Key(Small), Small.Length);
        Assert.Equal(Small, await Read());
        var bytes = await File.ReadAllBytesAsync(_path);
        bytes[RawPackLayout.HeaderBytes] ^= 1;
        await File.WriteAllBytesAsync(_path, bytes);
        await Assert.ThrowsAsync<InvalidDataException>(Read);
        await WriteAsync();
        await Assert.ThrowsAsync<InvalidDataException>(Read);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task CancelledHitOrScrubRevokesWarmEntries(bool scrub)
    {
        using var session = await OpenAsync(await WriteAsync());
        await session.ReadAsync(Key(Frame), Frame.Length);
        var cancelled = new CancellationToken(true);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => scrub
            ? session.ScrubAsync(cancelled)
            : session.ReadAsync(Key(Frame), Frame.Length, cancelled).AsTask());
        AssertInvalidated(session);
    }

    [Fact]
    public async Task ReplacedPathDoesNotReplaceTheOpenHandle()
    {
        var original = await WriteAsync();
        using var session = await OpenAsync(original);
        await session.ReadAsync(Key(Frame), Frame.Length);
        if (OperatingSystem.IsWindows())
        {
            Assert.ThrowsAny<IOException>(() => File.Delete(_path));
            return;
        }
        File.Delete(_path);
        var replacement = await WriteAsync();
        Assert.NotEqual(original.PackId, replacement.PackId);
        Assert.Equal(Frame, await session.ReadAsync(Key(Frame), Frame.Length));
        Assert.Equal(1, session.Hits);
        await session.ScrubAsync();
        await Assert.ThrowsAsync<InvalidDataException>(() => OpenAsync(original));
        using var fresh = await OpenAsync(replacement);
        Assert.Equal(Frame, await fresh.ReadAsync(Key(Frame), Frame.Length));
        Assert.Equal(0, fresh.Hits);
    }

    private static void AssertInvalidated(VerifiedPackSession session)
    {
        Assert.True(session.IsClosed);
        Assert.Equal(0, session.Count);
        Assert.Equal(0, session.RetainedBytes);
        Assert.Equal(0, session.Hits);
        Assert.Equal(0, session.AvoidedBytes);
    }

    private Task<VerifiedPackSession> OpenAsync(RawPackDescriptor pack, VerificationBudget? budget = null,
        Action? beforeAdmission = null, Hash256? generation = null) =>
        VerifiedPackSession.OpenLocalAsync(_path, generation ?? Generation, pack, Limits,
            budget ?? new VerificationBudget(4, 1024), beforeAdmission);

    private async Task<RawPackDescriptor> WriteAsync(HashSuiteId? suite = null)
    {
        suite ??= HashSuiteIds.Sha256V1;
        await using var file = File.Create(_path);
        using var writer = new PrivateRawPackWriter(file, new RawPackPolicy(4096, 4096, 8, 1024), suite);
        foreach (byte[] bytes in new byte[][] { Frame, Small, Other, [] })
            Assert.Equal(RawPackPlacement.Append, await writer.AppendMemoryAsync(bytes, Key(bytes, suite)));
        return await writer.CompleteAsync();
    }

    private static ChunkObjectKey Key(byte[] bytes, HashSuiteId? suite = null) =>
        new(suite ?? HashSuiteIds.Sha256V1, ChunkDigest.Hash(suite ?? HashSuiteIds.Sha256V1, bytes));

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RestoreReadsEveryOccurrenceAndAdmitsOnlyRepeats(bool caching)
    {
        using var session = await OpenAsync(await WriteAsync(), caching ? new(2, 1024) : default(VerificationBudget));
        RestoreRequest[] requests = [new(Key(Frame), Frame.Length), new(Key(Small), Small.Length),
            new(Key(Other), Other.Length), new(Key([]), 0), new(Key(Small), Small.Length)];
        byte[] expected = [.. Frame, .. Small, .. Other, .. Small];
        byte[] output = new byte[expected.Length];
        await session.RestoreWindowAsync(requests, output);
        Assert.Equal(expected, output);
        Assert.Equal(2, session.ReadOperations);
        Assert.Equal(caching ? 1 : 0, session.Count);
        Assert.Equal(caching ? 1 : 0, session.Hits);
        Assert.Equal(caching ? Small.Length : 0, session.AdmittedBytes);
        Assert.Equal(expected.Length, session.VerifiedBytes + session.AvoidedBytes);
        output[^1] ^= 1;
        Assert.Equal(Small, await session.ReadAsync(Key(Small), Small.Length));
        await session.ScrubAsync();
    }

    [Fact]
    public async Task PlannedReadChecksWarmBytesAndLeavesRejectedOutputUntouched()
    {
        using var session = await OpenAsync(await WriteAsync());
        await session.ReadAsync(Key(Frame), Frame.Length);
        RestoreRequest[] requests = [new(Key(Frame), Frame.Length)];
        byte[] output = Enumerable.Repeat((byte)77, Frame.Length).ToArray();
        if (OperatingSystem.IsWindows())
        {
            Assert.ThrowsAny<IOException>(() => File.OpenHandle(_path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite));
            return;
        }
        using var writer = File.OpenHandle(_path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite);
        RandomAccess.Write(writer, Changed, RawPackLayout.HeaderBytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => session.RestoreWindowAsync(requests, output).AsTask());
        Assert.All(output, value => Assert.Equal(77, value));
        AssertInvalidated(session);
    }

    [Fact]
    public async Task RestoreValidatesAllBoundsBeforeOutputAndRevokesOnCancellation()
    {
        var pack = await WriteAsync();
        byte[] output = new byte[Frame.Length * 2];
        RestoreRequest request = new(Key(Frame), Frame.Length);
        using var wrong = await OpenAsync(pack);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            wrong.RestoreWindowAsync(new[] { request, request with { RawLength = -1 } }, output).AsTask());
        Assert.Equal(0, wrong.ReadOperations);
        AssertInvalidated(wrong);

        using var tooMany = await OpenAsync(pack);
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => tooMany.RestoreWindowAsync(
            new RestoreRequest[VerifiedPackSession.WindowRequests + 1], output).AsTask());
        AssertInvalidated(tooMany);

        using var canceled = new CancellationTokenSource();
        using var reader = await OpenAsync(pack, beforeAdmission: canceled.Cancel);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            reader.RestoreWindowAsync(new[] { request, request }, output, canceled.Token).AsTask());
        AssertInvalidated(reader);
        Assert.All(output, value => Assert.Equal(0, value));
    }

    [Fact]
    public async Task WindowPinsRequestsAndDoesNotRecycleCallerStorage()
    {
        RestoreRequest[] items = [new(Key(Small), Small.Length), new(Key(Other), Other.Length), new(Key(Small), Small.Length)];
        using var reader = await OpenAsync(await WriteAsync(), beforeAdmission: () => Array.Clear(items));
        byte[] output = new byte[Small.Length * 2 + Other.Length];
        await reader.RestoreWindowAsync(items, output);
        Assert.Equal((byte[])[.. Small, .. Other, .. Small], output);
        Assert.Equal(1, reader.Hits);
        Assert.Equal(Small.Length, reader.RetainedBytes);
        Array.Fill(output, (byte)0xff);
        Assert.Equal(Small, await reader.ReadAsync(Key(Small), Small.Length));
        await reader.RestoreWindowAsync(ReadOnlyMemory<RestoreRequest>.Empty, Memory<byte>.Empty);
    }

    [Fact]
    public async Task OneEntryCoversDistantRepeatsWithoutRearrangingLogicalOutput()
    {
        using var reader = await OpenAsync(await WriteAsync(), new(1, 16));
        byte[][] order = [Other, Frame, Small, Other, Small, Frame];
        var requests = order.Select(item => new RestoreRequest(Key(item), item.Length)).ToArray();
        byte[] expected = order.SelectMany(item => item).ToArray();
        byte[] output = new byte[expected.Length];
        await reader.RestoreWindowAsync(requests, output);
        Assert.Equal(expected, output);
        Assert.Equal(3, reader.Hits);
        Assert.Equal(1, reader.Count);
        Assert.Equal(expected.Length / 2, reader.AdmittedBytes);
        Assert.Equal(expected.Length / 2, reader.AvoidedBytes);
        Assert.Equal(4, reader.ReadOperations);
    }

    [Fact]
    public async Task ReusedPointEntryCanDeferEvictionButEveryBypassStillVerifies()
    {
        using var reader = await OpenAsync(await WriteAsync(), new(1, 16, ProtectRepeated: true));
        for (int i = 0; i < 5; ++i) await reader.ReadAsync(Key(Small), Small.Length);
        var first = await reader.ReadAsync(Key(Frame), Frame.Length);
        Assert.Equal(Frame, first);
        Assert.Equal(Small.Length, reader.RetainedBytes);
        Assert.Equal(Frame.Length + Small.Length, reader.VerifiedBytes);
        Assert.Equal(Small.Length, reader.AdmittedBytes);

        first[0] ^= 1;
        Assert.Equal(Frame, await reader.ReadAsync(Key(Frame), Frame.Length));
        Assert.Equal(2 * Frame.Length + Small.Length, reader.VerifiedBytes);
        Assert.Equal(Frame.Length + Small.Length, reader.AdmittedBytes);
        Assert.Equal(Frame, await reader.ReadAsync(Key(Frame), Frame.Length));
        Assert.Equal(5, reader.Hits);
        Assert.Equal(8, reader.ReadOperations);
    }

    [Fact]
    public async Task PointProtectionAgesOutAndNeverOverridesWindowLookahead()
    {
        using var reader = await OpenAsync(await WriteAsync(), new(1, 16, ProtectRepeated: true));
        for (int i = 0; i < 100; ++i) await reader.ReadAsync(Key(Small), Small.Length);
        for (int i = 0; i < 8; ++i)
        {
            var next = (i & 1) == 0 ? Frame : Other;
            Assert.Equal(next, await reader.ReadAsync(Key(next), next.Length));
        }
        Assert.Equal(Small.Length + Other.Length, reader.AdmittedBytes);
        for (int i = 0; i < 5; ++i) await reader.ReadAsync(Key(Other), Other.Length);
        var output = new byte[Frame.Length * 2];
        var request = new RestoreRequest(Key(Frame), Frame.Length);
        long before = reader.Hits;
        await reader.RestoreWindowAsync(new[] { request, request }, output);
        Assert.Equal((byte[])[.. Frame, .. Frame], output);
        Assert.Equal(before + 1, reader.Hits);
        Assert.Equal(Frame.Length, reader.RetainedBytes);
    }
}
