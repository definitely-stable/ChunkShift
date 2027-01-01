using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.Tests;

public sealed partial class VerifiedRangeTests
{
    private static readonly Hash256 Generation = Hash256.FromBytes(SHA256.HashData("range"u8));
    private static readonly HashSuiteId Suite = HashSuiteIds.Sha256V1;
    private static readonly byte[] A = "abcdef"u8.ToArray();
    private static readonly byte[] B = "ghijkl"u8.ToArray();
    private static readonly byte[] C = "mnopqr"u8.ToArray();

    private static ChunkObjectKey Key(byte[] value) => new(Suite, ChunkDigest.Hash(Suite, value));
    private static ChunkSlice Slice(byte[] value, int target = 0) => new(Key(value), value.Length, 0, value.Length, target);
    private sealed record Pack(VerifiedRawPack Index, byte[] Bytes)
    {
        internal RangePack Identity => RangePack.FromRaw(Generation, Index.Descriptor);

        internal ValueTask Read(long offset, long total, Memory<byte> output, CancellationToken ct)
        {
            ct.ThrowIfCancellationRequested();
            Assert.Equal(Bytes.Length, total);
            Bytes.AsMemory((int)offset, output.Length).CopyTo(output);
            return ValueTask.CompletedTask;
        }

        internal Task<RangeOutboard> BuildAsync(int block = 16384) =>
            RangeOutboard.BuildAsync(new MemoryStream(Bytes), Identity.Id, Identity.Digest, Bytes.Length, block);

        internal VerifiedRangeReader Reader(FetchPolicy? policy = null, RangeOutboard? proof = null,
            RangeRead? read = null) =>
            VerifiedRangeReader.FromRaw(Generation, [(Index, new(Identity, read ?? Read, proof))], policy);
    }

    private static async Task<Pack> WriteAsync(params byte[][] data)
    {
        using var file = new MemoryStream();
        RawPackDescriptor expected;
        using (var writer = new PrivateRawPackWriter(file, new(16 << 20, 16 << 20, 256, 1 << 20), Suite))
        {
            foreach (var item in data)
                Assert.Equal(RawPackPlacement.Append, await writer.AppendMemoryAsync(item, Key(item)));
            expected = await writer.CompleteAsync();
        }
        var index = await RawPackReader.VerifyAsync(file, new(16 << 20, 256, 1 << 20, 8 << 20), expected);
        return new(index, file.ToArray());
    }

    [Theory]
    [InlineData(0, 2)]
    [InlineData(5, 2)]
    [InlineData(6, 1)]
    public async Task HttpVerifiesWholeFramesBeforeSlicingAndDeduplicatesAcrossOffsets(int gap, int requests)
    {
        var pack = await WriteAsync(A, B, C);
        await using var server = new RangeLoopback(pack.Bytes);
        using var http = new HttpRangeSource(server.Uri, "\"test-v1\"");
        var reader = pack.Reader(new(GapBytes: gap), read: http.ReadAsync);
        var slices = ChunkSlice.FromRun([new(Key(C), 6), new(Key(A), 6), new(Key(C), 6)], 3, 14);
        using var output = new MemoryStream();
        var result = await reader.RestoreAsync(slices, output);
        Assert.Equal("pqrabcdefmnopq"u8.ToArray(), output.ToArray());
        Assert.Equal(14, result.OutputBytes);
        Assert.Equal(2, result.UniqueFrames);
        Assert.Equal(requests, result.Ranges);
        Assert.Equal(requests, server.Requests);
        Assert.Equal(requests == 1 ? 18 : 12, result.TransferBytes);
        Assert.Equal(0, result.AuthenticatedBytes);
        Assert.Equal(result.TransferBytes, http.ReceivedBytes);

        // A changed byte outside the requested slice of C must still fail.
        pack.Bytes[64 + 12 + 5] ^= 0x80;
        output.SetLength(0);
        await Assert.ThrowsAsync<InvalidDataException>(() => reader.RestoreAsync(
            new[] { new ChunkSlice(Key(C), 6, 0, 5, 0) }, output));
        Assert.Empty(output.ToArray());
        Assert.Equal(0, http.Retries);
    }

    [Theory]
    [InlineData(16 << 10)]
    [InlineData(64 << 10)]
    [InlineData(256 << 10)]
    [InlineData(1 << 20)]
    public async Task SidecarCoversDisjointBlocksAndBindsEveryByteIncludingTheShortTail(int block)
    {
        var pack = await WriteAsync(A, new byte[block * 2 + 13], C);
        var outboard = await pack.BuildAsync(block);
        byte[] leaves = outboard.Export();
        Assert.Equal(3 * 32, leaves.Length);
        await using var server = new RangeLoopback(leaves);
        using var proofHttp = new HttpRangeSource(server.Uri, "\"test-v1\"");
        var cached = await RangeOutboard.FetchAsync(outboard.Anchor, proofHttp.ReadAsync);
        leaves[0] ^= 1;
        Assert.Equal(outboard.Export(), cached.Export());
        await Assert.ThrowsAsync<InvalidDataException>(() => RangeOutboard.FetchAsync(outboard.Anchor, proofHttp.ReadAsync));

        await using var data = new RangeLoopback(pack.Bytes);
        using var http = new HttpRangeSource(data.Uri, "\"test-v1\"");
        var reader = pack.Reader(new(RequireProof: true), cached, http.ReadAsync);
        ChunkSlice[] slices = [Slice(C), Slice(A, 6)];
        for (int i = 0; i < 2; ++i)
        {
            using var output = new MemoryStream();
            var result = await reader.RestoreAsync(slices, output);
            Assert.Equal(pack.Bytes.Length - block, result.TransferBytes);
            Assert.Equal(result.TransferBytes, result.AuthenticatedBytes);
            Assert.Equal(2, result.Ranges);
            Assert.Equal((byte[])[.. C, .. A], output.ToArray());
        }
        Assert.Equal(4, data.Requests);
        Assert.Equal(2, server.Requests);
        pack.Bytes[^1] ^= 1;
        using var sink = new MemoryStream();
        await Assert.ThrowsAsync<InvalidDataException>(() => reader.RestoreAsync(slices, sink));
        Assert.Equal(0, sink.Length);
        // No proof is a distinct policy. Frame-only integrity does not cover the trailer.
        var logical = await pack.Reader().RestoreAsync(slices, sink);
        Assert.Equal(0, logical.AuthenticatedBytes);
        Assert.Equal(12, logical.TransferBytes);
    }

    [Fact]
    public async Task OutboardRejectsMismatchedMetadataPartialBlocksAndUntrustedRoots()
    {
        var pack = await WriteAsync(A, B, C);
        var proof = await pack.BuildAsync();
        var anchor = proof.Anchor;
        byte[] leaves = proof.Export();
        foreach (var wrong in new[]
        {
            anchor with { PackId = default }, anchor with { PackDigest = default }, anchor with { Root = default },
            anchor with { PhysicalBytes = anchor.PhysicalBytes - 1 }, anchor with { PhysicalBytes = long.MaxValue },
            anchor with { BlockBytes = 65536 }, anchor with { BlockBytes = 0 }
        })
            Assert.Throws<InvalidDataException>(() => RangeOutboard.Import(wrong, leaves));
        Assert.Throws<InvalidDataException>(() => RangeOutboard.Import(anchor, leaves.AsSpan(0, leaves.Length - 1)));
        Assert.Throws<InvalidDataException>(() => proof.Verify(1, pack.Bytes.AsSpan(1), default));
        Assert.Throws<InvalidDataException>(() => proof.Verify(0, pack.Bytes.AsSpan(0, pack.Bytes.Length - 1), default));
        Assert.Throws<InvalidDataException>(() => proof.Verify(long.MaxValue, pack.Bytes, default));
        Assert.Throws<InvalidDataException>(() => proof.Cover(-1, 0));
        Assert.Throws<InvalidDataException>(() => proof.Cover(1, long.MaxValue));
        Assert.Throws<InvalidDataException>(() => pack.Reader(new(RequireProof: true)));
        var other = await WriteAsync(A, B, C);
        Assert.Throws<InvalidDataException>(() => other.Reader(proof: proof));
        pack.Bytes[^1] ^= 1;
        await Assert.ThrowsAsync<InvalidDataException>(() => pack.BuildAsync());
        await Assert.ThrowsAsync<InvalidDataException>(() => pack.BuildAsync(1024));
        using var cancellation = new CancellationTokenSource();
        cancellation.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            RangeOutboard.FetchAsync(anchor, pack.Read, cancellation.Token));
    }

    [Fact]
    public async Task ValidChecksumNeverReplacesTheLogicalDigest()
    {
        byte[] original = [0, 1, 209, 244, 10, 3];
        byte[] changed = [0, 2, 37, 7, 90, 16];
        var pack = await WriteAsync(original);
        changed.CopyTo(pack.Bytes, 64);
        using var output = new MemoryStream();
        var error = await Assert.ThrowsAsync<InvalidDataException>(() =>
            pack.Reader().RestoreAsync(new[] { Slice(original) }, output));
        Assert.Contains("logical", error.Message);
        Assert.Equal(0, output.Length);
    }

    [Fact]
    public async Task AnAlternateIsExplicitReportedAndBounded()
    {
        var first = await WriteAsync(A, B);
        var next = await WriteAsync(A);
        var inputs = new[] { (first.Index, new RangeEndpoint(first.Identity, first.Read)),
            (next.Index, new RangeEndpoint(next.Identity, next.Read)) };
        // Whichever candidate sorts first, the only one containing B is first.
        ChunkSlice[] both = [Slice(B), Slice(A, 6)];
        var reader = VerifiedRangeReader.FromRaw(Generation, inputs);
        using var output = new MemoryStream();
        Assert.Equal(1, (await reader.RestoreAsync(both, output)).Packs);
        output.SetLength(0);
        first.Bytes[64] ^= 1;
        // An explicitly enabled fallback cannot turn a lost required copy into a miss.
        reader = VerifiedRangeReader.FromRaw(Generation, inputs, new(Alternates: 1));
        await Assert.ThrowsAsync<InvalidDataException>(() => reader.RestoreAsync(both, output));
        Assert.Equal(0, output.Length);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => reader.RestoreAsync(new[] { Slice(C) }, output));
        var active = string.CompareOrdinal(first.Identity.Id.ToHexLower(), next.Identity.Id.ToHexLower()) < 0;
        if (!active)
        {
            first.Bytes[64] ^= 1;
            next.Bytes[64] ^= 1;
        }
        var slices = new[] { Slice(A) };
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            VerifiedRangeReader.FromRaw(Generation, inputs).RestoreAsync(slices, output));
        var success = await reader.RestoreAsync(slices, output);
        Assert.Equal(active ? first.Identity.Id : next.Identity.Id, Assert.Single(success.RejectedPacks));
        Assert.Equal(A, output.ToArray());
        (active ? next : first).Bytes[64] ^= 1;
        output.SetLength(0);
        await Assert.ThrowsAsync<InvalidDataException>(() => reader.RestoreAsync(slices, output));
        Assert.Equal(0, output.Length);
    }

    [Fact]
    public async Task ExcessCopiesFailAsAResourceLimitWithoutDroppingVerifiedAlternatives()
    {
        byte[][] keys = Enumerable.Range(0, 256).Select(i => new[] { (byte)i }).ToArray();
        var copies = new (VerifiedRawPack, RangeEndpoint)[17];
        for (int i = 0; i < 17; ++i)
        {
            var pack = await WriteAsync(keys);
            copies[i] = (pack.Index, new(pack.Identity, pack.Read));
        }
        using var output = new MemoryStream();
        using var reader = VerifiedRangeReader.FromRaw(Generation, copies);
        var slices = keys.Select((key, target) => Slice(key, target)).ToArray();
        await Assert.ThrowsAsync<FetchLimitException>(() => reader.RestoreAsync(slices, output));
        Assert.Empty(output.ToArray());
        using var exact = VerifiedRangeReader.FromRaw(Generation, copies.AsSpan(0, 16));
        var result = await exact.RestoreAsync(slices, output);
        Assert.Equal(4096, result.CandidateLocations);
        Assert.Equal(keys.SelectMany(key => key), output.ToArray());
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task CorruptPrimaryRemainsReportedIfAlternateTransportFails(bool denied)
    {
        var packs = new[] { await WriteAsync(A), await WriteAsync(A) }.OrderBy(
            p => p.Identity.Id.ToHexLower(), StringComparer.Ordinal).ToArray();
        packs[0].Bytes[64] ^= 1;
        var reader = VerifiedRangeReader.FromRaw(Generation,
            [(packs[0].Index, new(packs[0].Identity, packs[0].Read)),
             (packs[1].Index, new(packs[1].Identity, (_, _, _, _) => throw (denied
                 ? (Exception)new UnauthorizedAccessException("offline")
                 : new HttpRequestException("offline"))))],
            new(Alternates: 1));
        var error = await Assert.ThrowsAsync<InvalidDataException>(() =>
            reader.RestoreAsync(new[] { Slice(A) }, Stream.Null));
        Assert.Contains(packs[0].Identity.Id.ToHexLower(), error.ToString());
        Assert.Contains("offline", error.ToString());
    }

    [Fact]
    public async Task LargeUnusableCoverageDoesNotExcludeASmallerReplica()
    {
        // Only planning geometry is needed. No 17 MiB transfer.
        var window = new FetchWindow([Slice(A), Slice(B, 6), Slice(C, 12)]);
        var pack = await WriteAsync(A, B, C);
        var other = await WriteAsync(A, B, C);
        List<StoredFrame> Dense(long stride) =>
        [
            new(Key(A), 0, 0, 6, 6, 0, 0),
            new(Key(B), 1, stride, 6, 6, 0, 0),
            new(Key(C), 2, 2 * stride, 6, 6, 0, 0)
        ];
        var large = new FetchCandidate(pack.Identity with { Bytes = 24 << 20 }, null, Dense(8 << 20));
        for (int i = 0; i < 3; ++i)
            large.Frames[i] = large.Frames[i] with { StoredLength = 8 << 20, Encoding = 1 };
        var small = new FetchCandidate(other.Identity, null, Dense(6));
        var selected = Assert.Single(window.Select([large, small], new(), [], default));
        Assert.Equal(other.Identity, selected.Pack);
        Assert.Equal(18, Assert.Single(selected.Ranges).Length);
        Assert.Throws<InvalidDataException>(() => window.Select([large], new(), [], default));
    }

    [Fact]
    public async Task CancellationWatchdogAndFailureNeverExposeAPartialWindow()
    {
        var pack = await WriteAsync(A, B, C);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        async ValueTask Block(long offset, long total, Memory<byte> output, CancellationToken ct)
        {
            if (offset == 64)
            {
                await pack.Read(offset, total, output, ct);
                return;
            }
            started.TrySetResult();
            await Task.Delay(Timeout.Infinite, ct);
        }

        ChunkSlice[] request = [Slice(A), Slice(C, 6)];
        using var output = new MemoryStream();
        var reader = pack.Reader(new(Parallelism: 1), read: Block);
        using var caller = new CancellationTokenSource();
        var work = reader.RestoreAsync(request, output, caller.Token);
        await started.Task.WaitAsync(TimeSpan.FromSeconds(10));
        Assert.Equal(0, output.Length);
        await Assert.ThrowsAsync<InvalidOperationException>(() => reader.RestoreAsync(request, output));
        caller.Cancel();
        var error = await Assert.ThrowsAnyAsync<OperationCanceledException>(() => work);
        Assert.Equal(caller.Token, error.CancellationToken);
        var stalled = pack.Reader(new(NoProgress: TimeSpan.FromMilliseconds(150)), read: Block);
        await Assert.ThrowsAsync<TimeoutException>(() => stalled.RestoreAsync(request, output));
        Assert.Equal(0, output.Length);
    }

    private sealed class StalledStream : MemoryStream
    {
        internal readonly TaskCompletionSource Started = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            Started.TrySetResult();
            return new(Task.Delay(Timeout.Infinite, cancellationToken));
        }
    }

    [Theory]
    [InlineData(false, false)]
    [InlineData(true, false)]
    [InlineData(false, true)]
    [InlineData(true, true)]
    public async Task ABlockedOutputRemainsUnderWatchdogAndCallerCancellation(bool callerCancels, bool alternate)
    {
        var pack = await WriteAsync(A);
        var other = await WriteAsync(A, B);
        if (alternate)
        {
            var first = string.CompareOrdinal(pack.Identity.Id.ToHexLower(), other.Identity.Id.ToHexLower()) < 0
                ? pack : other;
            first.Bytes[64] ^= 1;
        }
        using var reader = VerifiedRangeReader.FromRaw(Generation,
            [(pack.Index, new(pack.Identity, pack.Read)), (other.Index, new(other.Identity, other.Read))],
            new(Alternates: alternate ? 1 : 0,
                NoProgress: callerCancels ? TimeSpan.FromSeconds(30) : TimeSpan.FromSeconds(1)));
        using var blocked = new StalledStream();
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        var work = reader.RestoreAsync(new[] { Slice(A) }, blocked, deadline.Token);
        await blocked.Started.Task.WaitAsync(deadline.Token);
        if (callerCancels)
        {
            deadline.Cancel();
            var error = await Assert.ThrowsAnyAsync<OperationCanceledException>(() => work);
            Assert.Equal(deadline.Token, error.CancellationToken);
        }
        else await Assert.ThrowsAsync<TimeoutException>(() => work);
        Assert.Empty(blocked.ToArray());
        using var output = new MemoryStream();
        var retry = await reader.RestoreAsync(new[] { Slice(A) }, output);
        Assert.Equal(alternate ? 1 : 0, retry.RejectedPacks.Length);
        Assert.Equal(A, output.ToArray());
    }

    [Fact]
    public async Task PrivateFileCanCommitOutOfOrderAtExplicitOffsets()
    {
        var pack = await WriteAsync(A, B, C);
        string path = Path.GetTempFileName();
        try
        {
            using var target = File.OpenHandle(path, FileMode.Open, FileAccess.ReadWrite, FileShare.None, FileOptions.Asynchronous);
            using var cancel = new CancellationTokenSource(TimeSpan.FromSeconds(15));
            var slow = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var ready = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            async ValueTask Reverse(long offset, long total, Memory<byte> output, CancellationToken ct)
            {
                if (offset == 64)
                {
                    slow.SetResult();
                    await ready.Task.WaitAsync(ct);
                }
                else await slow.Task.WaitAsync(ct);
                await pack.Read(offset, total, output, ct);
            }

            var reader = pack.Reader(read: Reverse);
            ChunkSlice[] request = [Slice(A), Slice(C, 6)];
            var task = reader.RestoreAtAsync(request, target, 4, cancel.Token);
            while (RandomAccess.GetLength(target) < 16) await Task.Delay(5, cancel.Token);
            var buffer = new byte[16];
            Assert.Equal(16, RandomAccess.Read(target, buffer, 0));
            Assert.Equal(C, buffer[10..]);
            Assert.Equal(new byte[6], buffer[4..10]);
            ready.SetResult();
            var result = await task;
            Assert.Equal(12, result.OutputBytes);
            Assert.Equal(16, RandomAccess.Read(target, buffer, 0));
            Assert.Equal((byte[])[.. new byte[4], .. A, .. C], buffer);
            await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => reader.RestoreAtAsync(request, target, long.MaxValue));
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public async Task LogicalAndPhysicalBoundsAreCheckedBeforeDispatch()
    {
        var pack = await WriteAsync(A, B, C);
        var reader = pack.Reader(read: (_, _, _, _) => throw new InvalidOperationException("unexpected read"));
        Assert.Empty(ChunkSlice.FromRun([new(Key(A), A.Length)], A.Length, 0));
        Assert.Throws<InvalidDataException>(() => ChunkSlice.FromRun([new(Key(A), A.Length)], long.MaxValue, 0));
        Assert.Throws<InvalidDataException>(() => ChunkSlice.FromRun([new(Key(A), A.Length)], A.Length, 1));
        var empty = await reader.RestoreAsync(ReadOnlyMemory<ChunkSlice>.Empty, Stream.Null);
        Assert.Equal(0, empty.Ranges);
        var item = Slice(A);
        foreach (var bad in new[]
        {
            item with { Target = 1 }, item with { Target = -1 }, item with { Offset = int.MaxValue },
            item with { Length = int.MaxValue }, item with { RawLength = 7 }, item with { Length = 0 },
            item with { Key = default }, item with { RawLength = int.MaxValue }
        })
            await Assert.ThrowsAsync<InvalidDataException>(() => reader.RestoreAsync(new[] { bad }, Stream.Null));
        await Assert.ThrowsAsync<InvalidDataException>(() => reader.RestoreAsync(
            new[] { item, item with { Target = 6, RawLength = 7 } }, Stream.Null));
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() =>
            reader.RestoreAsync(new ChunkSlice[VerifiedPackSession.WindowRequests + 1], Stream.Null));
        foreach (var stale in new[] { pack.Identity with { Id = default }, pack.Identity with { Digest = default },
            pack.Identity with { Generation = default }, pack.Identity with { Bytes = -1 } })
            Assert.Throws<InvalidDataException>(() =>
                VerifiedRangeReader.FromRaw(Generation, [(pack.Index, new(stale, pack.Read))]));
        foreach (var bad in new FetchPolicy[] { new(Parallelism: 9), new(GapBytes: int.MaxValue),
            new(PrimaryOnly: true, PreferLocal: true), new(RequestBytes: 1), new(Alternates: 3), new(NoProgress: TimeSpan.Zero) })
            Assert.Throws<ArgumentOutOfRangeException>(() => pack.Reader(bad));
    }

    [Fact]
    public async Task SplitTransfersPreserveBoundariesAndTheFullDigest()
    {
        var bytes = new byte[49000];
        new Random(139).NextBytes(bytes);
        var pack = await WriteAsync(bytes);
        int reads = 0;
        ValueTask Read(long offset, long length, Memory<byte> data, CancellationToken ct)
        {
            Assert.Equal(64 + reads++ * 16384, offset);
            Assert.InRange(data.Length, 1, 16384);
            return pack.Read(offset, length, data, ct);
        }
        var reader = pack.Reader(new(RequestBytes: 16384), read: Read);
        using var output = new MemoryStream();
        var result = await reader.RestoreAsync(new[] { Slice(bytes) }, output);
        Assert.Equal(3, reads);
        Assert.Equal(1, result.Ranges);
        Assert.Equal(bytes, output.ToArray());
    }

    [Fact]
    public async Task IndependentOutboardVectorIncludesTheFinalPartialBlock()
    {
        // Python blake3 1.0.12. Consecutive 16 KiB block hashes under a
        // BLAKE3 parent with pack identities, <QI> length and block size.
        byte[] bytes = Enumerable.Range(0, 33001).Select(i => (byte)(i % 251)).ToArray();
        var proof = await RangeOutboard.BuildAsync(new MemoryStream(bytes),
            Hash256.FromBytes(SHA256.HashData("pack"u8)), Hash256.FromBytes(SHA256.HashData(bytes)), bytes.Length, 16384);
        Assert.Equal("138dce9f23ede09267c4646bdccb7ee3f1e8eccdc67c14cd19ace5119f7bc2ad", proof.Anchor.Root.ToHexLower());
        Assert.Equal("f875d6646de28985646f34ee13be9a576fd515f76b5b0a26bb324735041ddde4" +
            "c067bc07cb5931a401fc6c4695ec6a01ac5c2d7bc1beb15fb6c50d189ac230ec" +
            "983dc1b9522f0da7d811ffc43ad6864a6b68fae712d0d0732d3977be94c32d4a", Convert.ToHexStringLower(proof.Export()));
    }

    [Theory]
    [InlineData(true, 2)]
    [InlineData(false, 1)]
    public async Task CallerOrderAndGreedyCoverUseTheSameLocalAndRemotePlan(bool primary, int packs)
    {
        var local = await WriteAsync(A);
        var full = await WriteAsync(A, B);
        string path = Path.GetTempFileName();
        try
        {
            await File.WriteAllBytesAsync(path, local.Bytes);
            using var handle = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.Read, FileOptions.Asynchronous);
            var file = RangeEndpoint.FromFile(local.Identity, handle, await local.BuildAsync());
            await using var server = new RangeLoopback(full.Bytes);
            using var http = new HttpRangeSource(server.Uri, "\"test-v1\"");
            var reader = VerifiedRangeReader.FromRaw(Generation,
                [(local.Index, file), (full.Index, new(full.Identity, http.ReadAsync))], new(PrimaryOnly: primary));
            using var output = new MemoryStream();
            var result = await reader.RestoreAsync(new[] { Slice(B), Slice(A, 6) }, output);
            Assert.Equal((byte[])[.. B, .. A], output.ToArray());
            Assert.Equal(packs, result.Packs);
            Assert.Equal(1, server.Requests);
            Assert.Equal(primary ? 6 : 12, http.ReceivedBytes);
            Assert.Equal(primary ? local.Bytes.Length : 0, result.AuthenticatedBytes);
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public async Task ATransportCannotChangeOutputByRetainingTheDestination()
    {
        var pack = await WriteAsync(A, B, C);
        Memory<byte> first = default;
        ValueTask Read(long offset, long total, Memory<byte> target, CancellationToken ct)
        {
            if (offset == 64) first = target;
            else first.Span.Fill(0xff);
            return pack.Read(offset, total, target, ct);
        }

        ChunkSlice[] request = [Slice(C), Slice(A, 6)];
        using var output = new MemoryStream();
        var reader = pack.Reader(new(Parallelism: 1), read: Read);
        await reader.RestoreAsync(request, output);
        Assert.Equal((byte[])[.. C, .. A], output.ToArray());
        Assert.All(first.ToArray(), b => Assert.Equal(0xff, b));
    }
}
