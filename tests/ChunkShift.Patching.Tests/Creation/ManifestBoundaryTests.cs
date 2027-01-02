using ChunkShift.Patching.Creation;
using ChunkShift.Patching.Format;
using ChunkShift.Patching.Hashing;
using ChunkShift.Patching.Tests.Application;
using ChunkShift.Primitives;

namespace ChunkShift.Patching.Tests.Creation;

public sealed class ManifestBoundaryTests
{
    [Theory]
    [InlineData(65_535, "h0", 2)]
    [InlineData(65_536, "h0", 2)]
    [InlineData(65_537, "h0", 3)]
    [InlineData(65_535, "h2-w2", 2)]
    [InlineData(65_536, "h2-w2", 2)]
    [InlineData(65_537, "h2-w2", 3)]
    public async Task CachedAndStreamingPassesCopyTheSameBytes(int count, string mode, int passes)
    {
        byte[] image = await RepeatedManifestAsync(count);
        using var manifest = new ShortReads(image);
        using var content = new MemoryStream(new byte[count]);
        byte[] patch = await CreationExecutions.CreateAsync(
            null, null, manifest, content, CspEncoderPolicy.Default, CreationExecutions.Parse(mode));

        Assert.Equal(passes, manifest.Pass);
        Assert.Equal(image.Length * (long)passes, manifest.BytesRead);
        Assert.Equal(image, patch.AsSpan(CspFormat.PreambleSize + CspFormat.SectionHeaderSize, image.Length).ToArray());
        Assert.True(manifest.CanRead);
    }

    [Theory]
    [InlineData(1, 2, "h0")]
    [InlineData(65_537, 2, "h2-w2")]
    [InlineData(65_537, 3, "h0")]
    [InlineData(65_537, 3, "h2-w2")]
    public async Task TrailerOnlyChangeIsRejectedOnEveryReplay(int count, int changedPass, string mode)
    {
        using var manifest = new ShortReads(await RepeatedManifestAsync(count), changedPass);
        using var content = new MemoryStream(new byte[count]);
        await Assert.ThrowsAsync<InvalidDataException>(() => CreationExecutions.CreateAsync(
            null, null, manifest, content, CspEncoderPolicy.Default, CreationExecutions.Parse(mode)));
        Assert.Equal(changedPass, manifest.Pass);
        Assert.True(manifest.CanRead);
    }

    [Theory]
    [InlineData(0L)]
    [InlineData(long.MaxValue)]
    [InlineData(long.MinValue)]
    public async Task LengthChangeFailsBeforeWriting(long length)
    {
        using var manifest = new ShortReads(await RepeatedManifestAsync(1)) { ReplayLength = length };
        using var content = new MemoryStream([0]);
        using var patch = new MemoryStream();
        await Assert.ThrowsAsync<InvalidDataException>(() => ChunkPatch.CreateAsync(manifest, content, patch));
        Assert.Equal(2, manifest.Pass);
        Assert.Equal(0, patch.Length);
    }

    // One repeated one-byte chunk exercises the cache boundary without a
    // multi-gigabyte content fixture. Unknown profiles are valid for Create.
    private static Task<byte[]> RepeatedManifestAsync(int count)
    {
        var suite = HashSuiteIds.Sha256V1;
        var id = new ChunkId(PatchHashing.Hash(suite, [0]));
        return RecutManifests.WriteRecordsAsync(
            Enumerable.Repeat((id, 1), count).ToArray(),
            suite,
            new ChunkingProfileId("fixture.csm.synthetic.v1"),
            new ProfileFingerprint(Hash256.FromBytes(new byte[32])));
    }

    private sealed class ShortReads : MemoryStream
    {
        private readonly int _changedPass;

        internal ShortReads(byte[] image, int changedPass = 0)
        {
            WriteByte(42);
            Write(image);
            base.Position = 1;
            _changedPass = changedPass;
        }

        internal int Pass { get; private set; } = 1;
        internal long BytesRead { get; private set; }
        internal long? ReplayLength { get; init; }

        public override long Length => Pass > 1 ? ReplayLength ?? base.Length : base.Length;

        public override long Position
        {
            get => base.Position;
            set
            {
                Pass++;
                if (Pass == _changedPass)
                {
                    GetBuffer()[(int)Length - 40] ^= 1; // First stored FileDigest byte in the trailer.
                }
                base.Position = value;
            }
        }

        public override async ValueTask<int> ReadAsync(
            Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            int read = await base.ReadAsync(buffer[..Math.Min(Pass * 173, buffer.Length)], cancellationToken);
            BytesRead += read;
            return read;
        }
    }
}
