using System;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using Blake3;
using ChunkShift.Primitives;

namespace ChunkShift.Hashing;

/// <summary>
/// One-shot hash-suite dispatch for contiguous chunk bytes.
/// </summary>
internal static class HashSuiteHasher
{
    public static Hash256 Hash(HashSuiteId hashSuite, ReadOnlySpan<byte> data)
    {
        if (hashSuite == HashSuiteIds.Blake3256V1)
        {
#if NET8_0
            return HashBlake3(data);
#else
            var digest = Hasher.Hash(data);
            return Hash256.FromBytes(digest.AsSpan());
#endif
        }

        if (hashSuite == HashSuiteIds.Sha256V1)
        {
            Span<byte> digest = stackalloc byte[32];
            _ = SHA256.HashData(data, digest);
            return Hash256.FromBytes(digest);
        }

        throw new NotSupportedException($"Unsupported HashSuiteId '{hashSuite}'.");
    }

#if NET8_0
    // On .NET 8 the initial JIT tier allocates 64 bytes per one-shot call
    // until tier-up. Let the optimizing JIT inline Blake3 3.1's span overload
    // immediately, including its constant initialization vector.
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static Hash256 HashBlake3(ReadOnlySpan<byte> data)
    {
        Span<byte> digest = stackalloc byte[Blake3.Hash.Size];
        Hasher.Hash(data, digest);
        return Hash256.FromBytes(digest);
    }
#endif
}
