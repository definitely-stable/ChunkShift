using System.Buffers.Binary;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift;
using ChunkShift.Chunking;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

internal static partial class Program
{
    private const int Capacity = (int)CsmFormat.MaximumChunksPerBlock;
    private const int Period = 2 * Capacity + 1;
    private static readonly int[] Counts =
        [0, 1, 56, 57, 63, 64, 65, 3640, 3641, 4095, 4096, 4097, 4159, 4160, 4161, 8191, 8192, 8193];
    private static readonly ChunkScanConfiguration.ProfileRegistration Profile =
        ChunkScanConfiguration.ResolveProfileRegistration(null);
    private static readonly Pair[] Pairs = MakePairs();

    private static async Task Main(string[] args)
    {
        switch (args)
        {
            case ["check", var directory, var runId]:
                await EmitAsync(directory, runId, Counts);
                await CheckFailuresAsync(runId);
                break;
            case ["million", var directory, var runId]:
                await EmitAsync(directory, runId, [1_000_000]);
                break;
            case ["inspect", var runId]:
                await InspectArraysAsync(runId);
                break;
            case ["layout", var runId]:
                await CheckLayoutAsync(runId);
                break;
            case ["measure", var count, var suite, var bidx, var sessions, var runId]:
                await MeasureAsync(
                    int.Parse(count, CultureInfo.InvariantCulture), Suite(suite),
                    bidx switch { "0" => false, "1" => true, _ => throw new ArgumentException("BIDX=0/1") },
                    int.Parse(sessions, CultureInfo.InvariantCulture), runId);
                break;
            case ["matched", var path, var mode, var suite, var bidx, var sessions, var runId]:
                await MatchedAsync(
                    path, mode, Suite(suite),
                    bidx switch { "0" => false, "1" => true, _ => throw new ArgumentException("BIDX=0/1") },
                    int.Parse(sessions, CultureInfo.InvariantCulture), runId);
                break;
            default:
                throw new ArgumentException(
                    "check DIR RUN_ID | million DIR RUN_ID | inspect RUN_ID | layout RUN_ID | " +
                    "measure COUNT SUITE BIDX SESSIONS RUN_ID | matched PATH MODE SUITE BIDX SESSIONS RUN_ID");
        }
    }

    private static HashSuiteId Suite(string name) => name switch
    {
        "blake3" => HashSuiteIds.Blake3256V1,
        "sha256" => HashSuiteIds.Sha256V1,
        _ => throw new ArgumentException("Expected blake3 or sha256.", nameof(name)),
    };

    private static Pair[] MakePairs()
    {
        var pairs = new Pair[Period];
        Span<byte> id = stackalloc byte[32];
        for (int i = 0; i < pairs.Length; i++)
        {
            for (int j = 0; j < id.Length; j++)
            {
                id[j] = unchecked((byte)(37 * i + 71 * j + 17));
            }

            BinaryPrimitives.WriteUInt32LittleEndian(id, (uint)i + 1);
            pairs[i] = new Pair(new ChunkId(Hash256.FromBytes(id)), checked((uint)(0x01020304 + 7919 * i)));
        }
        return pairs;
    }

    private static Task<CsmEncoderSession> OpenAsync(Stream output, HashSuiteId suite, bool bidx) =>
        CsmEncoderSession.CreateAsync(
            output, suite, Profile.Id, Profile.Fingerprint, bidx, CancellationToken.None);

    private static async Task<CsmWriteResult> WriteAsync(Stream output, int count, HashSuiteId suite, bool bidx)
    {
        using var session = await OpenAsync(output, suite, bidx);
        await AppendAsync(session, count);
        return await session.CompleteAsync(CancellationToken.None);
    }

    private static async ValueTask AppendAsync(CsmEncoderSession session, int count)
    {
        int position = 0;
        for (int i = 0; i < count; i++)
        {
            Pair pair = Pairs[position];
            await session.AppendAsync(pair.Id, pair.Length, CancellationToken.None);
            if (++position == Pairs.Length)
            {
                position = 0;
            }
        }
    }

    private static async Task EmitAsync(string directory, string runId, int[] counts)
    {
        Directory.CreateDirectory(directory);
        foreach (string name in new[] { "blake3", "sha256" })
        {
            HashSuiteId suite = Suite(name);
            foreach (int count in counts)
            {
                CsmWriteResult previous = default;
                foreach (bool bidx in new[] { false, true })
                {
                    string file = string.Create(CultureInfo.InvariantCulture,
                        $"{name}-{count}-{(bidx ? 1 : 0)}.csm");
                    string path = Path.Combine(directory, file);
                    CsmWriteResult result;
                    using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    {
                        result = await WriteAsync(output, count, suite, bidx);
                        Require(output.CanWrite && (ulong)output.Position == result.PhysicalLength, "Output ownership");
                    }

                    if (bidx)
                    {
                        Require(previous.ManifestId == result.ManifestId && previous.FileDigest != result.FileDigest,
                            "Incorrect BIDX identity behavior");
                    }

                    using var input = File.OpenRead(path);
                    await VerifyAsync(input, result, count, Pairs);
                    input.Position = 0;
                    Console.WriteLine(JsonSerializer.Serialize(new
                    {
                        RunId = runId, Runtime = RuntimeInformation.FrameworkDescription,
                        File = file, Count = count, Suite = suite.Value, Bidx = bidx,
                        result.ContentLength, result.ChunkBlockCount, result.PhysicalLength,
                        ManifestId = result.ManifestId.ToString(), FileDigest = result.FileDigest.ToHexLower(),
                        Sha256 = Convert.ToHexString(await SHA256.HashDataAsync(input)),
                    }));
                    previous = result;
                }
            }
        }
    }

    private static async Task VerifyAsync(Stream input, CsmWriteResult result, int count, Pair[] pairs)
    {
        await using ManifestReader reader = await ManifestReader.OpenAsync(input);
        var batch = new ChunkInfo[256];
        int index = 0;
        long offset = 0;
        int n;
        while ((n = await reader.ReadAsync(batch)) != 0)
        {
            for (int i = 0; i < n; i++)
            {
                Pair expected = pairs[index % pairs.Length];
                ChunkInfo record = batch[i];
                Require(record.Index == index && record.Offset == offset &&
                    record.Length == expected.Length && record.Id == expected.Id, "Entry mismatch");
                offset = checked(offset + record.Length);
                index++;
            }
        }

        Require(index == count && result.ChunkCount == (ulong)count && (ulong)offset == result.ContentLength,
            "Incorrect totals");
        Require(reader.IsCompleted && reader.VerificationResult is { IsValid: true, ContentBoundariesVerified: false },
            "Manifest verification failed");
        ManifestInfo info = reader.VerificationResult!.Manifest;
        Require(info.ManifestId == result.ManifestId && info.FileDigest == result.FileDigest &&
            info.ContentLength == offset && info.PhysicalLength == input.Length && input.Position == input.Length &&
            info.ChunkBlockCount == (count + Capacity - 1) / Capacity && info.HasBlockIndex == result.HasBlockIndex,
            "Reader and writer disagree");
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }

    private readonly record struct Pair(ChunkId Id, uint Length);
}
