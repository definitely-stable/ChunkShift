using System.Buffers.Binary;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Chunking;
using ChunkShift.Primitives;

namespace ChunkShift.Benchmarks;

internal static partial class Scan007Lab
{
    internal const int Segment = 4 << 20;
    internal static readonly FastCdcProfile Stable = FastCdcProfile.CreateStable64K();

    internal static void Require(bool valid, string message)
    {
        if (!valid)
        {
            throw new InvalidDataException(message);
        }
    }

    private static void Emit(object row) => Console.WriteLine(JsonSerializer.Serialize(row));

    private static string Digest(ReadOnlySpan<ChunkKernelChunk> rows)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> bytes = stackalloc byte[44];
        foreach (var row in rows)
        {
            BinaryPrimitives.WriteInt64LittleEndian(bytes, row.Offset);
            BinaryPrimitives.WriteInt32LittleEndian(bytes[8..], row.Length);
            row.Id.Value.CopyTo(bytes[12..]);
            hash.AppendData(bytes);
        }
        return Convert.ToHexString(hash.GetHashAndReset());
    }

    private static async Task<int> Main(string[] args)
    {
#if SCAN007_DIAGNOSTICS
        if (args is ["verify"])
        {
            return await VerifyAsync().ConfigureAwait(false);
        }
#else
        await Task.CompletedTask.ConfigureAwait(false);
#endif
        throw new ArgumentException("Expected a diagnostics build and the verify command.", nameof(args));
    }
}
