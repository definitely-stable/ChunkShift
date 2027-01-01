using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

/// <summary>Trusted fixture transport. All pack parsing and encoding run in Repository.</summary>
internal static class V1Conformance
{
    private static readonly PackLimits Limits = new();

    internal static async Task<int> VerifyLinesAsync()
    {
        while (Console.ReadLine() is { } line)
        {
            using var request = JsonDocument.Parse(line);
            using var image = new MemoryStream(Hex(request.RootElement, "packHex"), writable: false);
            try
            {
                var verified = await PackReader.VerifyAsync(image, Limits).ConfigureAwait(false);
                var index = verified.Index;
                Console.WriteLine(JsonSerializer.Serialize(new
                {
                    fullVerify = "ACCEPT",
                    packId = index.PackId.Value.ToHexLower(),
                    packDigest = verified.Descriptor.PackDigest.Value.ToHexLower(),
                    suiteCode = PackLayout.SuiteCode(index.HashSuite),
                    physicalBytes = index.PhysicalBytes,
                    frames = Enumerable.Range(0, index.FrameCount).Select(i =>
                    {
                        var frame = index.At(i);
                        return new
                        {
                            ordinal = i,
                            chunkId = frame.Key.ChunkId.ToString(),
                            offset = frame.Offset,
                            rawLength = frame.RawLength,
                            storedLength = frame.StoredLength,
                            encoding = (int)frame.Encoding,
                            crc32c = frame.Crc32C.ToString("x8", CultureInfo.InvariantCulture)
                        };
                    })
                }));
            }
            catch (Exception ex) when (ex is InvalidDataException or NotSupportedException or PackLimitException)
            {
                Console.WriteLine("{\"fullVerify\":\"REJECT\"}");
            }
        }
        return 0;
    }

    internal static async Task<int> EmitAsync(string path)
    {
        var cases = new List<object>();
        foreach (var suite in new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 })
        {
            foreach (int level in new[] { 0, 1, 3 })
            {
                using var output = new MemoryStream();
                var id = new PackId(Hash256.FromBytes(SHA256.HashData([(byte)PackLayout.SuiteCode(suite), (byte)level])));
                using var writer = PackWriter.ForFixture(output, suite, Limits, Limits.MaxPhysicalBytes, id);
                using var encoder = new PackEncoder(Limits, level);
                byte[] random = new byte[1024];
                new Random(144).NextBytes(random);
                byte[][] content = [random, [], "abc"u8.ToArray(), new byte[4096], new byte[131073]];
                foreach (var raw in content)
                {
                    using var hash = new ChunkDigest(suite);
                    hash.Append(raw);
                    await writer.AppendAsync(encoder.Prepare(raw, new ChunkObjectKey(suite, hash.Finish())))
                        .ConfigureAwait(false);
                }
                var descriptor = await writer.CompleteAsync().ConfigureAwait(false);
                var verified = await PackReader.VerifyAsync(output, Limits, descriptor).ConfigureAwait(false);
                if (verified.Index.At(3).Encoding != (level == 0 ? PackEncoding.Raw : PackEncoding.ZstdSingleChunk))
                {
                    throw new InvalidDataException("Expected compressed lane was not exercised.");
                }
                cases.Add(Image($"{suite.Value}-level-{level}", output.ToArray()));
            }
        }
        return WriteCases(path, cases);
    }

    internal static async Task<int> ReproduceAsync(string input, string path)
    {
        var cases = new List<object>();
        using var document = JsonDocument.Parse(await File.ReadAllBytesAsync(input).ConfigureAwait(false));
        foreach (var fixture in document.RootElement.GetProperty("cases").EnumerateArray())
        {
            if (fixture.GetProperty("fullVerify").GetString() != "ACCEPT" ||
                fixture.GetProperty("optionalBits").GetUInt32() != 0)
            {
                continue;
            }

            var suite = fixture.GetProperty("suiteCode").GetInt32() switch
            {
                1 => HashSuiteIds.Blake3256V1,
                2 => HashSuiteIds.Sha256V1,
                _ => throw new InvalidDataException("Unknown fixture suite.")
            };
            var id = new PackId(Hash256.FromBytes(Hex(fixture, "packId")));
            using var output = new MemoryStream();
            using var writer = PackWriter.ForFixture(output, suite, Limits, Limits.MaxPhysicalBytes, id);
            foreach (var frame in fixture.GetProperty("frames").EnumerateArray())
            {
                var key = new ChunkObjectKey(suite, new ChunkId(Hash256.FromBytes(Hex(frame, "chunkId"))));
                var raw = Hex(frame, "rawHex");
                var inputFrame = frame.GetProperty("encoding").GetInt32() switch
                {
                    0 => PackInput.Raw(raw, key, Limits),
                    1 => PackInput.ImportZstd(key, raw.Length, Hex(frame, "storedHex"),
                        uint.Parse(frame.GetProperty("crc32c").GetString()!, NumberStyles.HexNumber,
                            CultureInfo.InvariantCulture), Limits),
                    _ => throw new InvalidDataException("Unknown fixture encoding.")
                };
                await writer.AppendAsync(inputFrame).ConfigureAwait(false);
            }
            var descriptor = await writer.CompleteAsync().ConfigureAwait(false);
            var name = fixture.GetProperty("name").GetString()!;
            var bytes = output.ToArray();
            if (!bytes.AsSpan().SequenceEqual(Hex(fixture, "packHex")) ||
                descriptor.PackDigest.Value.ToHexLower() != fixture.GetProperty("sha256OfSuppliedImage").GetString())
            {
                throw new InvalidDataException($"Physical mismatch for {name}.");
            }
            cases.Add(Image(name, bytes));
        }
        return WriteCases(path, cases);
    }

    private static byte[] Hex(JsonElement source, string name) =>
        Convert.FromHexString(source.GetProperty(name).GetString()!);

    private static object Image(string name, byte[] image) => new
    {
        name,
        fullVerify = "ACCEPT",
        packHex = Convert.ToHexStringLower(image),
        physicalBytes = image.Length,
        sha256OfSuppliedImage = Convert.ToHexStringLower(SHA256.HashData(image))
    };

    private static int WriteCases(string path, List<object> cases)
    {
        if (cases.Count == 0)
        {
            throw new InvalidDataException("No positive writer fixtures.");
        }
        using var output = new FileStream(path, FileMode.CreateNew);
        JsonSerializer.Serialize(output, new { cases });
        Console.WriteLine($"Wrote {cases.Count} candidate images.");
        return 0;
    }
}
