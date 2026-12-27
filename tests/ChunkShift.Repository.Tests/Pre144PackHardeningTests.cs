using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.Tests;

/// <summary>
/// Pre-#144 hardening tests closing remaining #133 / #10 / provisional P0 pack gaps:
/// seeded mutational fuzzing on RawPackReader, hostile stream contracts, partial-pack
/// rejection, N-writer concurrent duplicate convergence, valid-vs-corrupt conflict,
/// orphan isolation, and multi-pack / multi-suite destructive derived-index rebuild.
/// </summary>
public sealed class Pre144PackHardeningTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("chunkshift-pre144-").FullName;
    private static readonly RawPackReadLimits Limits = new(1024 * 1024, 4096, 512 * 1024, 512 * 1024);
    private static HashSuiteId Sha => HashSuiteIds.Sha256V1;
    private static HashSuiteId Blake => HashSuiteIds.Blake3256V1;

    [Fact]
    public async Task RawPackReaderSeededMutationalFuzzOnlyThrowsInvalidDataException()
    {
        byte[] valid = await BuildValidPackAsync(Sha, [
            "alpha"u8.ToArray(),
            [],
            Enumerable.Range(0, 5000).Select(i => (byte)(i * 31)).ToArray(),
            "delta-chunk-payload"u8.ToArray(),
        ]);

        var rng = new Random(14402026);
        int rejected = 0;
        int packIdOnlyChanged = 0;
        RawPackDescriptor expected;
        using (var orig = new MemoryStream(valid))
        {
            expected = (await RawPackReader.VerifyAsync(orig, Limits)).Descriptor;
        }

        for (int iter = 0; iter < 500; iter++)
        {
            byte[] mut = (byte[])valid.Clone();
            int mode = iter % 6;
            bool touchedPackIdOnly = false;
            switch (mode)
            {
                case 0: // single-bit flip anywhere
                    int flipPos = rng.Next(mut.Length);
                    mut[flipPos] ^= (byte)(1 << rng.Next(8));
                    touchedPackIdOnly = flipPos is >= 16 and < 48;
                    break;
                case 1: // burst corruption
                    int start = rng.Next(mut.Length);
                    int len = Math.Min(rng.Next(1, 16), mut.Length - start);
                    for (int k = 0; k < len; k++) mut[start + k] ^= (byte)rng.Next(1, 256);
                    touchedPackIdOnly = start >= 16 && (start + len) <= 48;
                    break;
                case 2: // hostile trailer physical length or footer offset with valid CRC
                    int tOff = mut.Length - 40;
                    if (iter % 2 == 0)
                        BinaryPrimitives.WriteUInt64LittleEndian(mut.AsSpan(tOff + 24), (ulong)rng.NextInt64(0, long.MaxValue));
                    else
                        BinaryPrimitives.WriteUInt64LittleEndian(mut.AsSpan(tOff + 8), ulong.MaxValue);
                    BinaryPrimitives.WriteUInt32LittleEndian(mut.AsSpan(tOff + 32),
                        ~RawPackCrc32C.Append(uint.MaxValue, mut.AsSpan(tOff, 32)));
                    break;
                case 3: // hostile footer frame count / section lengths
                    int fOff = mut.Length - 104;
                    int field = rng.Next(6);
                    if (field == 0)
                        BinaryPrimitives.WriteUInt32LittleEndian(mut.AsSpan(fOff + 8), (uint)rng.Next(int.MaxValue));
                    else
                        BinaryPrimitives.WriteUInt64LittleEndian(mut.AsSpan(fOff + 16 + (field - 1) * 8), ulong.MaxValue - (ulong)rng.Next(16));
                    break;
                case 4: // truncate or append junk
                    mut = (iter % 2 == 0) ? mut[..rng.Next(mut.Length)] : [.. mut, (byte)rng.Next(256)];
                    break;
                case 5: // corrupt reserved/flags/suite -> always reject even without expected descriptor
                    int hMode = iter % 3;
                    if (hMode == 0) mut[14] ^= 0x01; // header flags
                    else if (hMode == 1) mut[12] = 0x7F; // unknown suite
                    else mut[56] ^= 0x40; // header reserved
                    break;
            }

            // Skip rare no-op mutation where random bytes matched original.
            if (mut.AsSpan().SequenceEqual(valid)) continue;

            using var ms = new MemoryStream(mut);
            if (touchedPackIdOnly)
            {
                // PackId is opaque identity covered by PackDigest (not a header CRC):
                // without expected descriptor it is self-consistent with a new PackId & PackDigest;
                // WITH expected descriptor it MUST be rejected.
                VerifiedRawPack obs = await RawPackReader.VerifyAsync(ms, Limits);
                Assert.NotEqual(expected.PackId, obs.Descriptor.PackId);
                Assert.NotEqual(expected.PackDigest, obs.Descriptor.PackDigest);
                await Assert.ThrowsAsync<InvalidDataException>(() => RawPackReader.VerifyAsync(ms, Limits, expected));
                packIdOnlyChanged++;
            }
            else
            {
                await Assert.ThrowsAsync<InvalidDataException>(() => RawPackReader.VerifyAsync(ms, Limits));
                rejected++;
            }
        }

        Assert.True(rejected + packIdOnlyChanged >= 490);
        Assert.True(rejected >= 450);
    }

    [Fact]
    public async Task RawPackReaderRejectsHostileStreamsAndNonZeroStartPosition()
    {
        byte[] valid = await BuildValidPackAsync(Sha, ["hello"u8.ToArray(), "world"u8.ToArray()]);

        // Non-zero initial position on valid stream must still succeed (tail/header use absolute seeks).
        using (var ms = new MemoryStream(valid))
        {
            ms.Position = 17;
            VerifiedRawPack ok = await RawPackReader.VerifyAsync(ms, Limits);
            Assert.Equal(2, ok.Descriptor.FrameCount);
        }

        // Non-seekable stream rejected with ArgumentException.
        using (var nonSeek = new NonSeekableStream(valid))
        {
            await Assert.ThrowsAsync<ArgumentException>(() => RawPackReader.VerifyAsync(nonSeek, Limits));
        }

        // Stream reporting invalid oversized read count rejected with InvalidDataException.
        using (var badRead = new BadReadCountStream(valid))
        {
            await Assert.ThrowsAsync<InvalidDataException>(() => RawPackReader.VerifyAsync(badRead, Limits));
        }

        // Stream whose Length grows mid-verification rejected with InvalidDataException.
        using (var growing = new GrowingOnSecondLengthStream(valid))
        {
            await Assert.ThrowsAsync<InvalidDataException>(() => RawPackReader.VerifyAsync(growing, Limits));
        }

        // Tiny 1..7 byte short-read stream must succeed identically.
        using (var tiny = new ChunkedReadStream(valid, 7))
        {
            VerifiedRawPack ok = await RawPackReader.VerifyAsync(tiny, Limits);
            Assert.Equal(2, ok.Descriptor.FrameCount);
        }
    }

    [Fact]
    public async Task PartialOrUnfinalizedPacksNeverPassReaderOrRebuilder()
    {
        byte[] valid = await BuildValidPackAsync(Blake, [new byte[4096], [1, 2, 3, 4]]);
        int[] partialCuts =
        [
            0,             // empty
            64,            // header only
            64 + 1000,     // header + partial payload
            64 + 4100,     // header + full payload, no index
            64 + 4100 + 32,// partial directory
            valid.Length - 104, // missing footer + trailer
            valid.Length - 40,  // missing trailer
            valid.Length - 1,   // 1 byte short of finalized trailer
        ];

        var rebuildLimits = new RawPackRebuildLimits(Limits, 8, 4 * 1024 * 1024, 1024);
        foreach (int cut in partialCuts)
        {
            string path = Path.Combine(_root, $"partial-{cut}.pack-private");
            File.WriteAllBytes(path, valid[..cut]);
            await using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                await Assert.ThrowsAsync<InvalidDataException>(() => RawPackReader.VerifyAsync(fs, Limits));
            }

            await Assert.ThrowsAsync<InvalidDataException>(() =>
                RawPackRebuilder.RebuildAsync([path], rebuildLimits));
        }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task ConcurrentNWritersConvergeOnSingleLogicalWinnerAndRejectConflict(bool blake)
    {
        HashSuiteId suite = blake ? Blake : Sha;
        string stageDir = Path.Combine(_root, $"stage-{suite.Value}");
        byte[] payload = new byte[16384];
        new Random(133001).NextBytes(payload);
        ChunkObjectKey key = ComputeKey(payload, suite);

        var budget = new StagingBudget(1024 * 1024, 16, 16);
        var stager = new VerifiedChunkStager(stageDir, payload.Length, budget: budget);
        using var set = new VerifiedStageSet(16);

        // 8 concurrent writers ingesting identical logical bytes -> deterministic single owner, zero leaks.
        Task<VerifiedStagedChunk>[] stageTasks = Enumerable.Range(0, 8).Select(async _ =>
        {
            using var ms = new MemoryStream(payload, writable: false);
            return await stager.StageAsync(ms, key, payload.Length);
        }).ToArray();

        VerifiedStagedChunk[] stagedAll = await Task.WhenAll(stageTasks);
        // Single-consumer reconciliation per VerifiedStageSet contract: first wins ownership,
        // remaining duplicates are byte+digest verified and left caller-owned for disposal.
        int winners = 0;
        int duplicates = 0;
        foreach (VerifiedStagedChunk staged in stagedAll)
        {
            bool adopted = await set.TryAddAsync(staged);
            if (adopted)
            {
                winners++;
            }
            else
            {
                duplicates++;
                staged.Dispose();
            }
        }

        Assert.Equal(1, winners);
        Assert.Equal(7, duplicates);
        Assert.Equal(1, set.Count);

        // Verify stored winner bytes match payload byte-for-byte.
        using (Stream read = set.OpenRead(key))
        using (var ms = new MemoryStream())
        {
            await read.CopyToAsync(ms);
            Assert.Equal(payload, ms.ToArray());
        }

        // Competing writer attempting to stage corrupt/conflicting bytes under same claimed key must fail
        // and MUST NOT replace or damage the valid winner.
        byte[] corrupt = (byte[])payload.Clone();
        corrupt[100] ^= 0xFF;
        using (var badMs = new MemoryStream(corrupt, writable: false))
        {
            await Assert.ThrowsAsync<InvalidDataException>(() => stager.StageAsync(badMs, key, corrupt.Length));
        }

        // Winner remains intact and readable.
        using (Stream read = set.OpenRead(key))
        using (var ms = new MemoryStream())
        {
            await read.CopyToAsync(ms);
            Assert.Equal(payload, ms.ToArray());
        }

        // Dispose cleans up every staging artifact.
        set.Dispose();
        Assert.Empty(Directory.EnumerateFiles(stageDir));
    }

    [Fact]
    public async Task MultiPackMultiSuiteDestructiveRebuildRecoversAllLocationsAndAlternates()
    {
        string packDir = Path.Combine(_root, "packs-live");
        string orphanDir = Path.Combine(_root, "orphans");
        Directory.CreateDirectory(packDir);
        Directory.CreateDirectory(orphanDir);

        var rng = new Random(10144);
        byte[] sharedA = new byte[4096];
        byte[] sharedB = new byte[12000];
        rng.NextBytes(sharedA);
        rng.NextBytes(sharedB);
        byte[] empty = [];

        var packSpecs = new (string Name, HashSuiteId Suite, byte[][] Chunks)[]
        {
            ("p0-sha.pack-private", Sha, [sharedA, empty, RandomBytes(rng, 2048)]),
            ("p1-sha.pack-private", Sha, [sharedA, sharedB, RandomBytes(rng, 777)]),
            ("p2-sha.pack-private", Sha, [sharedB, RandomBytes(rng, 10000)]),
            ("p3-b3.pack-private", Blake, [sharedA, empty, RandomBytes(rng, 3000)]),
            ("p4-b3.pack-private", Blake, [sharedA, sharedB, RandomBytes(rng, 500)]),
            ("p5-b3.pack-private", Blake, [RandomBytes(rng, 9000), sharedB]),
        };

        // Track ground-truth bytes and expected physical locations before destroying all in-memory state.
        var expectedBytes = new Dictionary<ChunkObjectKey, byte[]>();
        var expectedLocations = new HashSet<RebuiltPhysicalLocation>();
        var packPaths = new List<string>();
        long expectedTotalPhys = 0;

        foreach (var spec in packSpecs)
        {
            string full = Path.Combine(packDir, spec.Name);
            await using var fs = new FileStream(full, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            using var writer = new PrivateRawPackWriter(fs,
                new RawPackPolicy(Limits.MaximumPhysicalBytes, Limits.MaximumPhysicalBytes, 1024, 512 * 1024),
                spec.Suite);
            foreach (byte[] c in spec.Chunks)
            {
                ChunkObjectKey k = ComputeKey(c, spec.Suite);
                expectedBytes[k] = c;
                await writer.AppendMemoryAsync(c, k);
            }

            RawPackDescriptor desc = await writer.CompleteAsync();
            await fs.FlushAsync();
            await fs.DisposeAsync();
            expectedTotalPhys += desc.PhysicalBytes;
            packPaths.Add(full);

            // Capture locations independently, then discard writer/verified snapshot.
            await using var rfs = new FileStream(full, FileMode.Open, FileAccess.Read, FileShare.Read);
            VerifiedRawPack verified = await RawPackReader.VerifyAsync(rfs, Limits, desc);
            foreach (RawPackLocation loc in verified.GetLocations())
            {
                expectedLocations.Add(new RebuiltPhysicalLocation(
                    loc.Key, desc.PackId, loc.Ordinal, loc.Offset, loc.Length, loc.Length, 0, loc.Crc32C));
            }
        }

        // Drop an unrelated orphan/temp file beside the valid packs; rebuild must NOT discover or delete it.
        string orphanFile = Path.Combine(packDir, "stale-staging.tmp");
        File.WriteAllText(orphanFile, "orphan-bytes-from-crash");

        // Destructive rebuild from explicit valid pack files alone (zero derived index or coordinator state).
        var rebuildLimits = new RawPackRebuildLimits(Limits, 16, 16 * 1024 * 1024, 4096);
        RebuiltPhysicalIndex rebuilt = await RawPackRebuilder.RebuildAsync(packPaths, rebuildLimits);
        Assert.Equal(expectedTotalPhys, rebuilt.TotalPhysicalBytes);
        Assert.Equal(6, rebuilt.GetPacks().Length);
        Assert.True(expectedLocations.SetEquals(rebuilt.GetLocations()));
        Assert.True(File.Exists(orphanFile));

        // Verify alternate locations survived for shared chunks in both suites.
        Assert.Equal(2, rebuilt.GetLocations().Count(l => l.Key == ComputeKey(sharedA, Sha)));
        Assert.Equal(2, rebuilt.GetLocations().Count(l => l.Key == ComputeKey(sharedA, Blake)));
        Assert.Equal(2, rebuilt.GetLocations().Count(l => l.Key == ComputeKey(sharedB, Sha)));
        Assert.Equal(2, rebuilt.GetLocations().Count(l => l.Key == ComputeKey(sharedB, Blake)));

        // Re-read and verify every single chunk from every single physical location via RawPackReader.
        Dictionary<RawPackId, string> idToPath = rebuilt.GetPacks().ToDictionary(p => p.Descriptor.PackId, p => p.Path);
        foreach (RebuiltPackFile pf in rebuilt.GetPacks())
        {
            await using var fs = new FileStream(pf.Path, FileMode.Open, FileAccess.Read, FileShare.Read);
            VerifiedRawPack vp = await RawPackReader.VerifyAsync(fs, Limits, pf.Descriptor);
            foreach (RebuiltPhysicalLocation loc in rebuilt.GetLocations().Where(l => l.PackId == pf.Descriptor.PackId))
            {
                byte[] restored = await vp.ReadFrameAsync(fs, loc.Key, (int)loc.RawLength);
                Assert.Equal(expectedBytes[loc.Key], restored);
            }
        }
    }

    private static async Task<byte[]> BuildValidPackAsync(HashSuiteId suite, byte[][] chunks)
    {
        using var ms = new MemoryStream();
        using var writer = new PrivateRawPackWriter(ms,
            new RawPackPolicy(Limits.MaximumPhysicalBytes, Limits.MaximumPhysicalBytes, 1024, 512 * 1024),
            suite);
        foreach (byte[] chunk in chunks)
        {
            await writer.AppendMemoryAsync(chunk, ComputeKey(chunk, suite));
        }

        _ = await writer.CompleteAsync();
        return ms.ToArray();
    }

    private static byte[] RandomBytes(Random rng, int len)
    {
        byte[] buf = new byte[len];
        rng.NextBytes(buf);
        return buf;
    }

    private static ChunkObjectKey ComputeKey(ReadOnlySpan<byte> bytes, HashSuiteId suite)
    {
        using var digest = new ChunkDigest(suite);
        digest.Append(bytes);
        return new ChunkObjectKey(suite, digest.Finish());
    }

    public void Dispose() => Directory.Delete(_root, recursive: true);

    private sealed class NonSeekableStream(byte[] data) : Stream
    {
        private readonly MemoryStream _inner = new(data);
        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override int Read(byte[] buffer, int offset, int count) => _inner.Read(buffer, offset, count);
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }

    private sealed class BadReadCountStream(byte[] data) : MemoryStream(data)
    {
        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default) =>
            ValueTask.FromResult(buffer.Length + 1);
    }

    private sealed class GrowingOnSecondLengthStream(byte[] data) : MemoryStream(data)
    {
        private int _lengthChecks;
        public override long Length => (++_lengthChecks > 1) ? base.Length + 1 : base.Length;
    }

    private sealed class ChunkedReadStream(byte[] data, int maxRead) : MemoryStream(data)
    {
        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default) =>
            base.ReadAsync(buffer[..Math.Min(maxRead, buffer.Length)], cancellationToken);
    }
}
