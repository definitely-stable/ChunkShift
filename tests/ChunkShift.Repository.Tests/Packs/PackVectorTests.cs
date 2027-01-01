using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackVectorTests
{
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task IndependentGoldenImagesAndFullPhysicalFrameMaps(bool accelerated)
    {
        var limits = Limits with { AcceleratedCrc = accelerated };
        using var resource = typeof(PackVectorTests).Assembly.GetManifestResourceStream("PackV1Vectors.json");
        using var vectors = JsonDocument.Parse(resource!);
        var names = new HashSet<string>();
        int positive = 0, negative = 0;
        foreach (var item in vectors.RootElement.GetProperty("cases").EnumerateArray())
        {
            string name = item.GetProperty("name").GetString()!;
            Assert.True(names.Add(name), name);
            byte[] image = Convert.FromHexString(item.GetProperty("packHex").GetString()!);
            string sha256 = Convert.ToHexStringLower(SHA256.HashData(image));
            Assert.Equal(item.GetProperty("sha256OfSuppliedImage").GetString(), sha256);
            using var stream = new MemoryStream(image);
            if (item.GetProperty("fullVerify").GetString() == "REJECT")
            {
                var error = await Record.ExceptionAsync(() => PackReader.VerifyAsync(stream, limits));
                Assert.True(error is InvalidDataException or NotSupportedException or PackLimitException,
                    $"{name} should be rejected, actual {error}");
                negative++;
                continue;
            }

            Assert.Equal("ACCEPT", item.GetProperty("fullVerify").GetString());
            positive++;
            var result = await PackReader.VerifyAsync(stream, limits);
            Assert.Equal(sha256, result.Descriptor.PackDigest.Value.ToHexLower());
            Assert.Equal(item.GetProperty("packId").GetString(), result.Descriptor.PackId.Value.ToHexLower());
            Assert.Equal(item.GetProperty("suiteCode").GetInt32() == 1 ? Blake : Sha, result.Descriptor.HashSuite);
            Assert.Equal(image.Length, result.Descriptor.PhysicalBytes);
            var expected = item.GetProperty("frames");
            Assert.Equal(expected.GetArrayLength(), result.Descriptor.FrameCount);
            foreach (var frame in expected.EnumerateArray())
            {
                byte[] raw = Convert.FromHexString(frame.GetProperty("rawHex").GetString()!);
                byte[] stored = Convert.FromHexString(frame.GetProperty("storedHex").GetString()!);
                var actual = result.Index.At(frame.GetProperty("ordinal").GetInt32());
                Assert.Equal(frame.GetProperty("offset").GetInt64(), actual.Offset);
                Assert.Equal(frame.GetProperty("chunkId").GetString(), actual.Key.ChunkId.Value.ToHexLower());
                Assert.Equal(frame.GetProperty("crc32c").GetString(), actual.Crc32C.ToString("x8", System.Globalization.CultureInfo.InvariantCulture));
                Assert.Equal(frame.GetProperty("encoding").GetInt32(), (int)actual.Encoding);
                Assert.Equal(stored.Length, actual.StoredLength);
                Assert.Equal(raw.Length, actual.RawLength);
                Assert.Equal(stored, image.AsSpan(checked((int)actual.Offset), actual.StoredLength).ToArray());
                Assert.True(result.Index.TryLocate(actual.Key, out var found));
                Assert.Equal(actual, found);
                Assert.Equal(raw, await result.Index.ReadVerifiedFrameAsync(actual.Key, raw.Length));
            }
        }
        Assert.Equal(11, positive);
        Assert.Equal(33, negative);
    }

    [Fact]
    public async Task HistoricalP0AndCandidateRequireDifferentReaders()
    {
        using var p0 = new MemoryStream();
        var limits = new RawPackReadLimits(4096, 10, 1024, 1024);
        byte[] raw = "large enough for both layouts"u8.ToArray();
        using (var writer = new PrivateRawPackWriter(p0, new RawPackPolicy(4096, 4096, 10, 1024), Sha))
        {
            await writer.AppendMemoryAsync(raw, Key(raw));
            var descriptor = await writer.CompleteAsync();
            await RawPackReader.VerifyAsync(p0, limits, descriptor);
        }

        var (bytes, _) = await BuildAsync(Sha, raw);
        using var v1 = new MemoryStream(bytes);
        Assert.Equal(v1.Length + 8, p0.Length);
        await Assert.ThrowsAsync<InvalidDataException>(() => RawPackReader.VerifyAsync(v1, limits));
        await Assert.ThrowsAsync<InvalidDataException>(() => PackReader.VerifyAsync(p0, Limits));
        // Even a v1 tail with a historical header cannot authorize an object.
        p0.ToArray().AsSpan(0, 8).CopyTo(bytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => PackReader.VerifyAsync(v1, Limits));
    }

    [Fact]
    public async Task AllTrustedFieldsMatterAndAnOldIndexCannotAttestANewImage()
    {
        var (bytes, descriptor) = await BuildAsync(Sha, "abc"u8.ToArray());
        using var stream = new MemoryStream(bytes);
        var stale = await PackReader.OpenIndexAsync(stream, Limits);
        foreach (var changed in new[]
        {
            descriptor with { PackId = default }, descriptor with { PackDigest = default },
            descriptor with { HashSuite = Blake }, descriptor with { PhysicalBytes = bytes.Length + 1 },
            descriptor with { FrameCount = 2 }
        })
        {
            await Assert.ThrowsAsync<PackDescriptorMismatchException>(() => PackReader.VerifyAsync(stream, Limits, changed));
        }
        // Replace the same-length image with a fully valid pack using a different id.
        using var replacement = new MemoryStream();
        using var writer = PackWriter.ForFixture(replacement, Sha, Limits, 4096, default);
        await writer.AppendAsync(PackInput.Raw("abc"u8.ToArray(), Key("abc"u8), Limits));
        var updated = await writer.CompleteAsync();
        replacement.ToArray().CopyTo(bytes, 0);
        Assert.Equal("abc"u8.ToArray(), await stale.ReadVerifiedFrameAsync(Key("abc"u8)));
        await Assert.ThrowsAsync<PackDescriptorMismatchException>(() => PackReader.VerifyAsync(stream, Limits, descriptor));
        Assert.Equal(updated, (await PackReader.VerifyAsync(stream, Limits)).Descriptor);
        bytes[64] ^= 0x80;
        await Assert.ThrowsAsync<InvalidDataException>(async () => await stale.ReadVerifiedFrameAsync(Key("abc"u8)));
    }
}
