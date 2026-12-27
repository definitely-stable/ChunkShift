using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.Tests;

public sealed class RawPackCrc32CAccelerationTests
{
    private static readonly int[] BoundaryLengths =
        [0, 1, 2, 3, 4, 7, 8, 9, 15, 16, 31, 32, 63, 64, 127, 128, 255, 256, 257, 4095, 4096, 4097, 65535, 65536, 65537];

    private static readonly uint[] Seeds = [0u, uint.MaxValue, 0x12345678u, 0x80000001u];

    [Fact]
    public void AcceleratedMatchesPortableAcrossAlignmentsBoundariesAndSplits()
    {
        Assert.Equal(0xe3069283u, ~RawPackCrc32C.Append(uint.MaxValue, "123456789"u8, accelerated: false));
        Assert.Equal(0xe3069283u, ~RawPackCrc32C.Append(uint.MaxValue, "123456789"u8, accelerated: true));

        byte[] source = new byte[65537 + 16];
        Span<byte> seedBuf = stackalloc byte[4];
        Span<byte> hashBuf = stackalloc byte[32];
        for (int pos = 0; pos < source.Length; pos += 32)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seedBuf, pos / 32);
            SHA256.HashData(seedBuf, hashBuf);
            hashBuf[..Math.Min(32, source.Length - pos)].CopyTo(source.AsSpan(pos));
        }

        for (int offset = 0; offset < 16; offset++)
        {
            foreach (int length in BoundaryLengths)
            {
                ReadOnlySpan<byte> slice = source.AsSpan(offset, length);
                foreach (uint seed in Seeds)
                {
                    uint portable = RawPackCrc32C.Append(seed, slice, accelerated: false);
                    uint accelerated = RawPackCrc32C.Append(seed, slice, accelerated: true);
                    Assert.Equal(portable, accelerated);

                    int split = length / 2;
                    uint mid = RawPackCrc32C.Append(seed, slice[..split], accelerated: true);
                    uint combined = RawPackCrc32C.Append(mid, slice[split..], accelerated: false);
                    Assert.Equal(portable, combined);
                }
            }
        }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task VerifyWithCrcAsyncMatchesPortableAndRejectsCorruption(bool blake3)
    {
        HashSuiteId suite = blake3 ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        byte[] chunkA = new byte[70001];
        byte[] chunkB = new byte[12345];
        new Random(138).NextBytes(chunkA);
        Array.Fill(chunkB, (byte)0x42);

        ChunkObjectKey KeyOf(byte[] data)
        {
            using var d = new ChunkDigest(suite);
            d.Append(data);
            return new ChunkObjectKey(suite, d.Finish());
        }

        var keyA = KeyOf(chunkA);
        var keyB = KeyOf(chunkB);

        using var ms = new MemoryStream();
        using var writer = new PrivateRawPackWriter(ms, new RawPackPolicy(1024 * 1024, 2 * 1024 * 1024, 16, 4096), suite);
        Assert.Equal(RawPackPlacement.Append, await writer.AppendMemoryAsync(chunkA, keyA));
        Assert.Equal(RawPackPlacement.Append, await writer.AppendMemoryAsync(chunkB, keyB));
        RawPackDescriptor descriptor = await writer.CompleteAsync();
        byte[] packBytes = ms.ToArray();

        var limits = new RawPackReadLimits(2 * 1024 * 1024, 16, 4096, 262144);
        using var readStream = new MemoryStream((byte[])packBytes.Clone(), writable: true);

        // Pre-canceled token leaves stream position untouched
        var canceled = new CancellationToken(canceled: true);
        readStream.Position = 11;
        await Assert.ThrowsAsync<OperationCanceledException>(
            () => RawPackReader.VerifyWithCrcAsync(readStream, limits, acceleratedCrc: true, descriptor, canceled));
        Assert.Equal(11, readStream.Position);

        VerifiedRawPack portable = await RawPackReader.VerifyAsync(readStream, limits, descriptor);
        VerifiedRawPack accelerated = await RawPackReader.VerifyWithCrcAsync(readStream, limits, acceleratedCrc: true, descriptor);
        Assert.Equal(portable.Descriptor, accelerated.Descriptor);

        Assert.Equal(chunkA, await accelerated.ReadFrameAsync(readStream, keyA, chunkA.Length));
        Assert.Equal(chunkB, await accelerated.ReadFrameAsync(readStream, keyB, chunkB.Length));

        // Flip 1 byte in frame payload -> rejected by ReadFrameAsync & VerifyWithCrcAsync
        readStream.Position = 64;
        readStream.WriteByte((byte)(packBytes[64] ^ 0x01));
        await Assert.ThrowsAsync<InvalidDataException>(() => accelerated.ReadFrameAsync(readStream, keyA, chunkA.Length));
        await Assert.ThrowsAsync<InvalidDataException>(() => RawPackReader.VerifyWithCrcAsync(readStream, limits, acceleratedCrc: true));
    }
}
