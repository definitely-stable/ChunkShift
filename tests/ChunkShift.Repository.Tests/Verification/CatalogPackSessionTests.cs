using System.Buffers.Binary;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Tests;

public sealed class CatalogPackSessionTests : IDisposable
{
    private readonly string _directory = Directory.CreateTempSubdirectory("verified-catalog-").FullName;
    private static readonly VerificationBudget Budget = new(8, 1 << 20);
    private static readonly HashSuiteId Sha = HashSuiteIds.Sha256V1;
    private static readonly byte[] Data = new byte[16384];

    public void Dispose() => Directory.Delete(_directory, recursive: true);

    private static ChunkObjectKey Key(byte[] bytes, HashSuiteId suite) => new(suite, ChunkDigest.Hash(suite, bytes));

    private async Task<PackDescriptor> WriteAsync(byte[] bytes, HashSuiteId suite)
    {
        using var session = new PackIngest(_directory, new() { CompressionLevel = 3 });
        await session.AppendAsync(bytes, Key(bytes, suite));
        return Assert.Single((await session.CompleteAsync()).Packs);
    }

    private Task<VerifiedPackSession> OpenAsync(PackDescriptor pack, RepositoryLimits policy,
        VerificationBudget? budget = null) =>
        VerifiedPackSession.OpenCatalogAsync(_directory, new RepositoryStore(_directory).Head("main")!.Value,
            pack.PackId, policy, budget ?? Budget);

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task CompressedHitRequiresTheSameRepresentationAndChargesBothBuffers(bool blake)
    {
        var suite = blake ? HashSuiteIds.Blake3256V1 : Sha;
        var activity = new PackCodecActivity();
        var limits = new RepositoryLimits { Index = new() { Pack = new() { Activity = activity } } };
        var pack = await WriteAsync(Data, suite);
        var key = Key(Data, suite);
        var store = new RepositoryStore(_directory, limits);
        var published = await store.PublishAsync("main", null, [pack]);
        var frame = Assert.Single(store.Open("main").Locate(key)).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, frame.Encoding);
        int charge = frame.StoredLength + Data.Length;
        using var session = await OpenAsync(pack, limits, new(1, charge));
        Assert.Equal(published.Head.Id.Value, session.Generation);
        Assert.Equal(pack.PackId.Value, session.PackId);
        Assert.Equal(pack.PackDigest.Value, session.PackDigest);
        long opened = activity.DecoderCalls;
        var one = await session.ReadAsync(key, Data.Length);
        Assert.Equal(Data, one);
        Assert.Equal(opened + 1, activity.DecoderCalls);
        one[0] = 1;
        var two = await session.ReadAsync(key, Data.Length);
        Assert.Equal(Data, two);
        two[1] = 2;
        Assert.Equal(Data, await session.ReadAsync(key, Data.Length));
        Assert.Equal(opened + 1, activity.DecoderCalls);
        Assert.Equal(charge, session.RetainedBytes);
        Assert.Equal(Data.Length, session.VerifiedBytes);
        Assert.Equal(2 * Data.Length, session.AvoidedBytes);
        await session.ScrubAsync();
        Assert.Equal(opened + 2, activity.DecoderCalls);

        using var tooSmall = await OpenAsync(pack, limits, new(1, charge - 1));
        await tooSmall.ReadAsync(key, Data.Length);
        await tooSmall.ReadAsync(key, Data.Length);
        Assert.Equal(0, tooSmall.Count);
        Assert.Equal(2 * Data.Length, tooSmall.VerifiedBytes);
    }

    [Fact]
    public async Task EvictedDecodedStorageDoesNotAliasCallerResultsOrRetainItsOldIdentity()
    {
        var other = (byte[])Data.Clone();
        other[^1] = 1;
        using var ingest = new PackIngest(_directory, new() { CompressionLevel = 3 });
        await ingest.AppendAsync(Data, Key(Data, Sha));
        await ingest.AppendAsync(other, Key(other, Sha));
        var pack = Assert.Single((await ingest.CompleteAsync()).Packs);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [pack]);
        var view = store.Open("main");
        var firstFrame = Assert.Single(view.Locate(Key(Data, Sha))).Frame;
        var secondFrame = Assert.Single(view.Locate(Key(other, Sha))).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, firstFrame.Encoding);
        Assert.Equal(PackEncoding.ZstdSingleChunk, secondFrame.Encoding);

        var activity = new PackCodecActivity();
        using var session = await OpenAsync(pack,
            new() { Index = new() { Pack = new() { Activity = activity } } }, new(1, 1 << 20));
        long opened = activity.DecoderCalls;
        var initial = await session.ReadAsync(Key(Data, Sha), Data.Length);
        var hit = await session.ReadAsync(Key(Data, Sha), Data.Length);
        var different = await session.ReadAsync(Key(other, Sha), other.Length);
        Assert.Equal(Data, initial);
        Assert.Equal(Data, hit);
        Assert.Equal(other, different);
        Assert.Equal(other.Length + secondFrame.StoredLength, session.RetainedBytes);
        different[^1] = 2;
        initial[^1] = 3;
        hit[^1] = 4;
        Assert.Equal(other, await session.ReadAsync(Key(other, Sha), other.Length));
        Assert.Equal(Data, await session.ReadAsync(Key(Data, Sha), Data.Length));
        Assert.Equal(2, session.Hits);
        Assert.Equal(opened + 3, activity.DecoderCalls);
        Assert.Equal(Data.Length + firstFrame.StoredLength, session.RetainedBytes);
    }

    [Fact]
    public async Task ActiveDirectCopiesDoNotShareProofsAcrossPacksOrGenerations()
    {
        var store = new RepositoryStore(_directory);
        var first = await WriteAsync(Data, Sha);
        var second = await WriteAsync(Data, Sha);
        var key = Key(Data, Sha);
        var initial = await store.PublishAsync("main", null, [first]);
        using var old = await OpenAsync(first, new());
        await old.ReadAsync(key, Data.Length);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => OpenAsync(second, new()));
        var appended = await store.PublishAsync("main", initial.Head, [second]);
        Assert.Equal(2, store.Open("main").Locate(key).Length);
        await Assert.ThrowsAsync<KeyNotFoundException>(() =>
            VerifiedPackSession.OpenCatalogAsync(_directory, initial.Head, second.PackId, new(), Budget));
        using var pinned = await VerifiedPackSession.OpenCatalogAsync(_directory, initial.Head,
            first.PackId, new(), Budget);
        Assert.Equal(old.Generation, pinned.Generation);
        Assert.Equal(Data, await pinned.ReadAsync(key, Data.Length));
        Assert.Equal(0, pinned.Hits);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            VerifiedPackSession.OpenCatalogAsync(_directory, initial.Head with { Sequence = appended.Head.Sequence },
                first.PackId, new(), Budget));
        using var next = await OpenAsync(first, new());
        using var other = await OpenAsync(second, new());
        Assert.Equal(appended.Head.Id.Value, next.Generation);
        Assert.NotEqual(old.Generation, next.Generation);
        Assert.NotEqual(other.PackId, next.PackId);
        await next.ReadAsync(key, Data.Length);
        await other.ReadAsync(key, Data.Length);
        Assert.Equal(0, next.Hits);
        Assert.Equal(0, other.Hits);
        await store.RebuildAsync("main", appended.Head);
        using var rebuilt = await OpenAsync(first, new());
        Assert.NotEqual(next.Generation, rebuilt.Generation);
        Assert.Equal(Data, await rebuilt.ReadAsync(key, Data.Length));
        Assert.Equal(0, rebuilt.Hits);
        Assert.Equal(Data, await old.ReadAsync(key, Data.Length));
        Assert.Equal(1, old.Hits);
    }

    [Fact]
    public async Task ActiveRawLookupMustSelectThisPackAndRespectLimits()
    {
        byte[] raw = [1, 2, 3];
        var first = await WriteAsync(raw, Sha);
        var second = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [first, second]);
        var key = Key(raw, Sha);
        Assert.Equal(PackEncoding.Raw, Assert.Single(store.Open("main").Locate(key)).Frame.Encoding);
        // An all-raw pack fits the base metadata allowance with no copy bindings.
        using var session = await OpenAsync(first, new()
        {
            Index = new() { Pack = new() { MaxMetadataBytes = 168 + 64 } }
        });
        await session.ReadAsync(key, raw.Length);
        Assert.Equal(raw, await session.ReadAsync(key, raw.Length));
        Assert.Equal(1, session.Hits);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => session.ReadAsync(Key(Data, Sha), Data.Length).AsTask());
        Assert.True(session.IsClosed);
        using var capped = await OpenAsync(second, new() { Index = new() { Pack = new() { MaxMaterializedBytes = 2 } } });
        await Assert.ThrowsAsync<PackLimitException>(() => capped.ReadAsync(Key(Data, Sha), Data.Length).AsTask());
        Assert.Equal(0, capped.Count);
    }

    [Fact]
    public async Task RepresentationBindingBudgetIsEnforcedBeforeDecode()
    {
        var pack = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [pack]);
        var activity = new PackCodecActivity();
        var limits = new RepositoryLimits
        {
            Index = new() { Pack = new() { MaxMetadataBytes = 168 + 96 - 1, Activity = activity } }
        };
        await Assert.ThrowsAsync<PackLimitException>(() => OpenAsync(pack, limits));
        Assert.Equal(0, activity.DecoderCalls);
        using var allowed = await OpenAsync(pack, new()
        {
            Index = new() { Pack = new() { MaxMetadataBytes = 168 + 96 } }
        });
        Assert.Equal(Data, await allowed.ReadAsync(Key(Data, Sha), Data.Length));
    }

    [Fact]
    public async Task InternallyValidReplacementUnderTheSamePackIdCannotOpen()
    {
        var pinned = await WriteAsync([1, 2, 3], Sha);
        var replacement = await WriteAsync([4, 5, 6], Sha);
        Assert.Equal(pinned.PhysicalBytes, replacement.PhysicalBytes);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [pinned]);
        string path = Path.Combine(_directory, pinned.PackId.Value.ToHexLower() + ".pack");
        var bytes = await File.ReadAllBytesAsync(Path.Combine(_directory,
            replacement.PackId.Value.ToHexLower() + ".pack"));
        pinned.PackId.Value.CopyTo(bytes.AsSpan(16, 32));
        ResealSingleFrameMetadata(bytes, 64 + 3);
        using var source = new MemoryStream(bytes, writable: false);
        var observed = (await PackReader.VerifyAsync(source, new())).Descriptor;
        Assert.NotEqual(pinned.PackDigest, observed.PackDigest);
        Assert.Equal(pinned, observed with { PackDigest = pinned.PackDigest });
        await File.WriteAllBytesAsync(path, bytes);
        await Assert.ThrowsAsync<PackDescriptorMismatchException>(() => OpenAsync(pinned, new()));
    }

    private static void ResealSingleFrameMetadata(byte[] bytes, int directory)
    {
        uint crc = RawPackCrc32C.Append(uint.MaxValue, bytes.AsSpan(0, 64), true);
        BinaryPrimitives.WriteUInt32LittleEndian(bytes.AsSpan(^92),
            ~RawPackCrc32C.Append(crc, bytes.AsSpan(directory, 60), true));
        BinaryPrimitives.WriteUInt32LittleEndian(bytes.AsSpan(^8),
            ~RawPackCrc32C.Append(uint.MaxValue, bytes.AsSpan(^104..^8), true));
    }

    [Fact]
    public async Task DecodedDigestIsRequiredEvenWithValidFrameAndMetadataChecksums()
    {
        var pack = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [pack]);
        var frame = Assert.Single(store.Open("main").Locate(Key(Data, Sha))).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, frame.Encoding);
        string path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        byte[] bytes = await File.ReadAllBytesAsync(path);
        // Keep the compressed frame unchanged. Change only its logical identity
        // in the single-row hash index and reseal both non-cryptographic checksums.
        int directory = checked((int)frame.Offset + frame.StoredLength);
        bytes[directory + 24] ^= 1;
        ResealSingleFrameMetadata(bytes, directory);
        await File.WriteAllBytesAsync(path, bytes);
        var activity = new PackCodecActivity();
        var error = await Assert.ThrowsAsync<InvalidDataException>(() =>
            OpenAsync(pack, new() { Index = new() { Pack = new() { Activity = activity } } }));
        Assert.Equal(1, activity.DecoderCalls);
        Assert.Contains("Logical chunk digest", error.Message);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ChangedRepresentationWithUnchangedCrcFailsBeforeDecode(bool bypass)
    {
        var pack = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [pack]);
        var key = Key(Data, Sha);
        var frame = Assert.Single(store.Open("main").Locate(key)).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, frame.Encoding);
        var activity = new PackCodecActivity();
        using var session = await OpenAsync(pack,
            new() { Index = new() { Pack = new() { Activity = activity } } },
            bypass ? new(1, Data.Length) : Budget);
        if (bypass) await session.ReadAsync(key, Data.Length);
        Assert.Equal(0, session.Count);
        string path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        if (OperatingSystem.IsWindows())
        {
            Assert.ThrowsAny<IOException>(() => File.OpenHandle(path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite));
            return;
        }

        long decoded = activity.DecoderCalls;
        using var writer = File.OpenHandle(path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite);
        var stored = File.ReadAllBytes(path).AsSpan((int)frame.Offset, frame.StoredLength).ToArray();
        // Difference of the two equal-CRC test payloads in VerifiedPackSessionTests.
        byte[] delta = [0, 3, 244, 243, 80, 19];
        for (int i = 0; i < delta.Length; ++i) stored[i] ^= delta[i];
        Assert.Equal(frame.Crc32C, ~RawPackCrc32C.Append(uint.MaxValue, stored, true));
        RandomAccess.Write(writer, stored, frame.Offset);
        var error = await Assert.ThrowsAsync<InvalidDataException>(() => session.ReadAsync(key, Data.Length).AsTask());
        Assert.Contains("Changed encoded frame", error.Message);
        Assert.Equal(decoded, activity.DecoderCalls);
        Assert.True(session.IsClosed);
    }

    [Fact]
    public async Task ChangedZstdDictionaryFlagCannotInheritAHit()
    {
        var pack = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [pack]);
        var key = Key(Data, Sha);
        var frame = Assert.Single(store.Open("main").Locate(key)).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, frame.Encoding);
        string path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        using var session = await OpenAsync(pack, new());
        await session.ReadAsync(key, Data.Length);
        if (OperatingSystem.IsWindows())
        {
            Assert.ThrowsAny<IOException>(() => File.OpenHandle(path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite));
            return;
        }
        using var writer = File.OpenHandle(path, FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite);
        byte[] flag = new byte[1];
        Assert.Equal(1, RandomAccess.Read(writer, flag, frame.Offset + 4));
        flag[0] |= 1;
        RandomAccess.Write(writer, flag, frame.Offset + 4);
        await Assert.ThrowsAsync<InvalidDataException>(() => session.ReadAsync(key, Data.Length).AsTask());
        Assert.True(session.IsClosed);
        Assert.Equal(0, session.Count);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task MixedRestoreBatchesPinnedLocationsWithoutSharingCallerOrDecoderState(bool blake)
    {
        var suite = blake ? HashSuiteIds.Blake3256V1 : Sha;
        var random = new Random(139);
        byte[][] data = [new byte[16_384], new byte[16_384], new byte[65_537], new byte[40_003], [], new byte[1]];
        random.NextBytes(data[0]);
        random.NextBytes(data[3]);
        var keys = data.Select(bytes => Key(bytes, suite)).ToArray();
        using var ingest = new PackIngest(_directory, new() { CompressionLevel = 3 });
        for (int i = 0; i < data.Length; ++i) await ingest.AppendAsync(data[i], keys[i]);
        var pack = Assert.Single((await ingest.CompleteAsync()).Packs);
        var store = new RepositoryStore(_directory);
        var root = await store.PublishAsync("main", null, [pack]);
        var view = store.Open(root.Head);
        var frames = keys.Select(k => Assert.Single(view.Locate(k)).Frame).ToArray();
        Assert.Equal(PackEncoding.Raw, frames[0].Encoding);
        Assert.Equal(PackEncoding.ZstdSingleChunk, frames[1].Encoding);
        Assert.Equal(PackEncoding.ZstdSingleChunk, frames[2].Encoding);
        int[] order = [0, 1, 2, 3, 4, 5, 1, 2, 0];
        var requests = order.Select(i => new RestoreRequest(keys[i], data[i].Length)).ToArray();
        var expected = order.SelectMany(i => data[i]).ToArray();
        var output = new byte[expected.Length];
        var activity = new PackCodecActivity();
        using var reader = await OpenAsync(pack,
            new() { Index = new() { Pack = new() { Activity = activity } } });
        var opened = activity.DecoderCalls;
        await reader.RestoreWindowAsync(requests, output);
        Assert.Equal(expected, output);
        Assert.Equal(3, reader.Hits);
        Assert.Equal(3, reader.Count);
        // Sorted physical runs [0], [0,1], [1,2], [2,3,4,5]. The repeated
        // physical frames must be read again even though the output is batched.
        Assert.Equal(4, reader.ReadOperations);
        Assert.Equal(opened + 2, activity.DecoderCalls);
        Assert.Equal(frames[1].StoredLength + frames[2].StoredLength, reader.StoredHashedBytes);
        Array.Fill(output, (byte)0xab);
        await reader.RestoreWindowAsync(requests, output);
        Assert.Equal(expected, output);
        Assert.Equal(opened + 2, activity.DecoderCalls);
        Assert.Equal(9, reader.Hits);
        Assert.Equal(2L * expected.Length, reader.VerifiedBytes + reader.AvoidedBytes);
        await reader.ScrubAsync();
        Assert.Equal(opened + 4, activity.DecoderCalls);
    }

    [Fact]
    public async Task RestoreRequiresEveryRequestedKeyInThisPack()
    {
        var first = await WriteAsync(Data, Sha);
        byte[] other = [3, 4, 5];
        var second = await WriteAsync(other, Sha);
        await new RepositoryStore(_directory).PublishAsync("main", null, [first, second]);
        using var reader = await OpenAsync(first, new());
        await reader.ReadAsync(Key(Data, Sha), Data.Length);
        var requests = new RestoreRequest[] { new(Key(Data, Sha), Data.Length), new(Key(other, Sha), other.Length) };
        var output = new byte[Data.Length + other.Length];
        await Assert.ThrowsAsync<KeyNotFoundException>(() => reader.RestoreWindowAsync(requests, output).AsTask());
        Assert.True(reader.IsClosed);
        Assert.Equal(0, reader.Count);
        Assert.All(output, value => Assert.Equal(0, value));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task VerifiedRangeDecodesRemoteFramesThroughPinnedDirectLocations(bool authenticated)
    {
        var activity = new PackCodecActivity();
        var limits = new RepositoryLimits { Index = new() { Pack = new() { Activity = activity } } };
        var pack = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory, limits);
        var initial = await store.PublishAsync("main", null, [pack]);
        var key = Key(Data, Sha);
        var item = Assert.Single(store.Open(initial.Head).Locate(key)).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, item.Encoding);
        var path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        byte[] bytes = await File.ReadAllBytesAsync(path);
        await using var server = new RangeLoopback(bytes);
        using var remote = new HttpRangeSource(server.Uri, "\"test-v1\"");
        var identity = new RangePack(initial.Head.Id.Value, pack.PackId.Value, pack.PackDigest.Value,
            pack.HashSuite, pack.PhysicalBytes, pack.FrameCount);
        var proof = authenticated
            ? await RangeOutboard.BuildAsync(new MemoryStream(bytes), identity.Id, identity.Digest, bytes.Length, 16384)
            : null;
        var endpoint = new RangeEndpoint(identity, remote.ReadAsync, proof);
        var snapshot = new VerifiedRepositorySnapshot(_directory, "main", limits);
        var added = await WriteAsync(Data, Sha);
        var newer = await store.PublishAsync("main", initial.Head, [added]);
        var reader = snapshot.OpenRanges([endpoint]);
        var current = new VerifiedRepositorySnapshot(_directory, "main", limits);
        Assert.Equal(newer.Head, current.Head);
        Assert.Throws<InvalidDataException>(() => current.OpenRanges([endpoint]));
        Assert.Throws<InvalidDataException>(() =>
            VerifiedRangeReader.FromCatalog(_directory, newer.Head, limits, [endpoint]));
        Assert.Throws<InvalidDataException>(() => VerifiedRangeReader.FromCatalog(_directory, initial.Head, limits,
            [endpoint with { Pack = identity with { Digest = default } }]));

        // The metadata must suffice without a local payload or an advance to the new ref.
        File.Delete(path);
        var slices = new ChunkSlice[] { new(key, Data.Length, 8, 41, 0), new(key, Data.Length, 17, 107, 41) };
        long opened = activity.DecoderCalls;
        for (int i = 1; i <= 2; ++i)
        {
            using var output = new MemoryStream();
            var stats = await reader.RestoreAsync(slices, output);
            Assert.Equal(1, stats.UniqueFrames);
            Assert.Equal(authenticated ? bytes.Length : item.StoredLength, stats.TransferBytes);
            Assert.Equal(authenticated ? bytes.Length : 0, stats.AuthenticatedBytes);
            Assert.Equal(new byte[148], output.ToArray());
            Assert.Equal(opened + i, activity.DecoderCalls);
        }
        Assert.Equal(2, server.Requests);

        bytes[(int)item.Offset] ^= 1;
        using var rejected = new MemoryStream();
        await Assert.ThrowsAsync<InvalidDataException>(() => reader.RestoreAsync(slices, rejected));
        Assert.Equal(0, rejected.Length);
        Assert.Equal(opened + 2, activity.DecoderCalls);
        Assert.Equal(3, server.Requests);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task VerifiedRangeHonorsAggregateDecodeLimitBeforeFetchingPartialSlices(bool split)
    {
        byte[] other = new byte[Data.Length];
        other[0] = 1;
        using var ingest = new PackIngest(_directory, new() { CompressionLevel = 3 });
        await ingest.AppendAsync(Data, Key(Data, Sha));
        await ingest.AppendAsync(other, Key(other, Sha));
        var pack = Assert.Single((await ingest.CompleteAsync()).Packs);
        var writerLimits = new RepositoryLimits { Index = new() { MaxSegmentLocations = split ? 1 : 2 } };
        var store = new RepositoryStore(_directory, writerLimits);
        var root = await store.PublishAsync("main", null, [pack]);
        var limits = new RepositoryLimits { Index = new() { Pack = new() { MaxDecodedBytes = Data.Length } } };
        var identity = new RangePack(root.Head.Id.Value, pack.PackId.Value, pack.PackDigest.Value,
            pack.HashSuite, pack.PhysicalBytes, pack.FrameCount);
        var reader = VerifiedRangeReader.FromCatalog(_directory, root.Head, limits,
            [new(identity, (_, _, _, _) => throw new InvalidOperationException("unexpected fetch"))]);
        ChunkSlice[] request = [new(Key(Data, Sha), Data.Length, 0, 1, 0), new(Key(other, Sha), other.Length, 0, 1, 1)];
        // A segment can enforce its own decoded limit. With two separate
        // segments the restore must also enforce the sum across both hits.
        if (split) await Assert.ThrowsAsync<PackLimitException>(() => reader.RestoreAsync(request, Stream.Null));
        else await Assert.ThrowsAsync<IndexLimitException>(() => reader.RestoreAsync(request, Stream.Null));
    }

    [Fact]
    public async Task ReusingEqualLengthCompressedArraysReplacesBothPrivateWitnesses()
    {
        static byte[] Frame(int seed)
        {
            var value = new byte[65536];
            new Random(seed).NextBytes(value.AsSpan(0, 16384));
            for (int i = 1; i < 4; ++i) value.AsSpan(0, 16384).CopyTo(value.AsSpan(i * 16384));
            return value;
        }

        byte[] left = Frame(139), right = Frame(148);
        using var ingest = new PackIngest(_directory, new() { CompressionLevel = 3 });
        await ingest.AppendAsync(left, Key(left, Sha));
        await ingest.AppendAsync(right, Key(right, Sha));
        var pack = Assert.Single((await ingest.CompleteAsync()).Packs);
        var store = new RepositoryStore(_directory);
        var root = await store.PublishAsync("main", null, [pack]);
        var view = store.Open(root.Head);
        var original = Assert.Single(view.Locate(Key(left, Sha))).Frame;
        var replacement = Assert.Single(view.Locate(Key(right, Sha))).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, original.Encoding);
        Assert.Equal(PackEncoding.ZstdSingleChunk, replacement.Encoding);
        Assert.Equal(original.StoredLength, replacement.StoredLength);
        var charge = original.StoredLength + original.RawLength;
        using var reader = await OpenAsync(pack, new(), new(1, charge));
        byte[] output = new byte[2 * left.Length];
        for (int step = 0; step < 4; ++step)
        {
            var value = (step & 1) == 0 ? left : right;
            var req = new RestoreRequest(Key(value, Sha), value.Length);
            await reader.RestoreWindowAsync(new[] { req, req }, output);
            Assert.True(output.AsSpan(0, value.Length).SequenceEqual(value));
            Assert.True(output.AsSpan(value.Length).SequenceEqual(value));
            output.AsSpan().Fill(0xab);
            Assert.Equal(value, await reader.ReadAsync(req.Key, req.RawLength));
            Assert.Equal(charge, reader.RetainedBytes);
            Assert.Equal(1, reader.Count);
            Assert.Equal(2 * (step + 1), reader.Hits);
            Assert.Equal((step + 1) * original.StoredLength, reader.StoredHashedBytes);
        }
    }

    [Fact]
    public async Task PublishedSnapshotRetainsItsHeadAcrossAppendCompactionAndRebuild()
    {
        var limits = new RepositoryLimits();
        var store = new RepositoryStore(_directory, limits);
        var key = Key(Data, Sha);
        var first = await WriteAsync(Data, Sha);
        var second = await WriteAsync(Data, Sha);
        var initial = await store.PublishAsync("main", null, [first]);
        var pinned = new VerifiedRepositorySnapshot(_directory, "main", limits);
        using var old = await pinned.OpenPackAsync(first.PackId, Budget);
        Assert.Equal(Data, await old.ReadAsync(key, Data.Length));

        var appended = await store.PublishAsync("main", initial.Head, [second]);
        var compacted = await store.CompactAsync("main", appended.Head);
        Assert.True(compacted.Changed);
        var afterCompact = new VerifiedRepositorySnapshot(_directory, "main", limits);
        Assert.Equal(compacted.Head, afterCompact.Head);
        var rebuilt = await store.RebuildAsync("main", compacted.Head);
        Assert.True(rebuilt.Changed);
        var latest = new VerifiedRepositorySnapshot(_directory, "main", limits);
        Assert.Equal(rebuilt.Head, latest.Head);

        // Open new handles from older snapshots only after the ref has advanced.
        Assert.Equal(initial.Head, pinned.Head);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => pinned.OpenPackAsync(second.PackId, Budget));
        foreach (var snapshot in new[] { afterCompact, latest })
        {
            using var fresh = await snapshot.OpenPackAsync(first.PackId, Budget);
            Assert.Equal(snapshot.Head.Id.Value, fresh.Generation);
            Assert.Equal(Data, await fresh.ReadAsync(key, Data.Length));
            Assert.Equal(0, fresh.Hits);
            Assert.Equal(Data.Length, fresh.VerifiedBytes);
            using var copy = await snapshot.OpenPackAsync(second.PackId, Budget);
            Assert.Equal(Data, await copy.ReadAsync(key, Data.Length));
            Assert.Equal(0, copy.Hits);
        }
        Assert.Equal(Data, await old.ReadAsync(key, Data.Length));
        Assert.Equal(1, old.Hits);
    }

    [Fact]
    public async Task PublishedSnapshotCannotOpenAnUnpublishedGeneration()
    {
        var pack = await WriteAsync(Data, Sha);
        var failing = new RepositoryStore(_directory, checkpoint: point =>
        {
            if (point == PublicationPoint.GenerationInstalled) throw new IOException("injected");
        });
        await Assert.ThrowsAsync<IOException>(() => failing.PublishAsync("main", null, [pack]));
        Assert.Single(Directory.GetFiles(_directory, "*.gen"));
        Assert.Null(failing.Head("main"));
        Assert.Throws<FileNotFoundException>(() => new VerifiedRepositorySnapshot(_directory, "main", new()));
        Assert.Throws<OperationCanceledException>(() =>
            new VerifiedRepositorySnapshot(_directory, "main", new(), new CancellationToken(true)));
    }

    [Fact]
    public async Task RemoteRangeWithConsistentStoredCrcRejectsADictionaryBeforeDecode()
    {
        var activity = new PackCodecActivity();
        var limits = new RepositoryLimits { Index = new() { Pack = new() { Activity = activity } } };
        var pack = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory, limits);
        var head = (await store.PublishAsync("main", null, [pack])).Head;
        using var view = store.Open(head);
        var key = Key(Data, Sha);
        var frame = Assert.Single(view.Locate(key)).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, frame.Encoding);
        var path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        byte[] image = await File.ReadAllBytesAsync(path);
        int start = checked((int)frame.Offset);
        image[start + 4] |= 1;

        // A pinned partial read has no whole-pack proof. Give the fixture
        // a matching CRC and consistent index envelopes so the decoder's
        // explicit ban on Dictionary_ID is what must stop the read.
        uint crc = ~RawPackCrc32C.Append(uint.MaxValue, image.AsSpan(start, frame.StoredLength), false);
        var files = new PublicationFiles(_directory, limits, null);
        var space = view.Generation.IndexSpace;
        var index = files.Index(space);
        var segment = IndexSegment.Create([new(pack.PackId, frame with { Crc32C = crc })],
            new Dictionary<PackId, PackDescriptor> { [pack.PackId] = pack }, limits.Index);
        index.Put(segment);
        var catalog = IndexCatalog.Create([new(1, segment.Descriptor)], null, limits.Index);
        index.Put(catalog);
        var generation = CatalogGeneration.Encode(head, view.Root.Id, space, catalog.Id);
        var id = new GenerationId(IndexWire.Hash(generation.AsSpan(^IndexWire.Footer)));
        await File.WriteAllBytesAsync(files.GenerationPath(id), generation);
        await using var server = new RangeLoopback(image);
        using var remote = new HttpRangeSource(server.Uri, "\"test-v1\"");
        using var reader = VerifiedRangeReader.BindCatalog(_directory, store.Resolve(id), limits,
            source => remote.Endpoint(source));
        using var output = new MemoryStream();
        long calls = activity.DecoderCalls;
        var error = await Assert.ThrowsAsync<InvalidDataException>(() =>
            reader.RestoreAsync(new[] { new ChunkSlice(key, Data.Length, 0, 1, 0) }, output));
        Assert.Contains("Dictionary_ID", error.Message);
        Assert.Equal(1, remote.Requests);
        Assert.Equal(0, remote.Retries);
        Assert.Equal(calls, activity.DecoderCalls);
        Assert.Empty(output.ToArray());
        Assert.Equal(head, store.Head("main"));
    }
}
