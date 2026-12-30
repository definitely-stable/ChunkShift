using System.Security.Cryptography;
using Blake3;
using ChunkShift.Primitives;

namespace ChunkShift.Repository;

/// <summary>
/// Repository-local hash dispatch. Uses the same stable hash suite meanings as Core.
/// Do not change providers or package versions without existing Core conformance evidence.
/// </summary>
internal sealed class ChunkDigest : IDisposable
{
    private readonly Hasher? _blake3;
    private readonly IncrementalHash? _sha256;
    private bool _finalized;

    internal static ChunkId Hash(HashSuiteId hashSuite, ReadOnlySpan<byte> bytes)
    {
        ArgumentNullException.ThrowIfNull(hashSuite);

        if (hashSuite == HashSuiteIds.Blake3256V1)
        {
            Blake3.Hash result = Hasher.Hash(bytes);
            return new ChunkId(Hash256.FromBytes(result.AsSpan()));
        }

        if (hashSuite == HashSuiteIds.Sha256V1)
        {
            Span<byte> digest = stackalloc byte[SHA256.HashSizeInBytes];
            _ = SHA256.HashData(bytes, digest);
            return new ChunkId(Hash256.FromBytes(digest));
        }

        throw new NotSupportedException($"Unsupported HashSuiteId '{hashSuite}'.");
    }

    internal ChunkDigest(HashSuiteId hashSuite)
    {
        ArgumentNullException.ThrowIfNull(hashSuite);

        if (hashSuite == HashSuiteIds.Blake3256V1)
        {
            _blake3 = Hasher.New();
        }
        else if (hashSuite == HashSuiteIds.Sha256V1)
        {
            _sha256 = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        }
        else
        {
            throw new NotSupportedException($"Unsupported HashSuiteId '{hashSuite}'.");
        }
    }

    internal void Append(ReadOnlySpan<byte> bytes)
    {
        if (_finalized)
        {
            throw new InvalidOperationException("Chunk digest has already been finalized.");
        }

        if (_blake3 is not null)
        {
            _blake3.Update(bytes);
        }
        else
        {
            _sha256!.AppendData(bytes);
        }
    }

    internal ChunkId Finish()
    {
        if (_finalized)
        {
            throw new InvalidOperationException("Chunk digest has already been finalized.");
        }

        _finalized = true;
        if (_blake3 is not null)
        {
            Blake3.Hash result = _blake3.Finalize();
            return new ChunkId(Hash256.FromBytes(result.AsSpan()));
        }

        Span<byte> digest = stackalloc byte[32];
        if (!_sha256!.TryGetHashAndReset(digest, out int written) ||
            written != digest.Length)
        {
            throw new CryptographicException("SHA-256 incremental hash finalization failed.");
        }

        return new ChunkId(Hash256.FromBytes(digest));
    }

    /// <summary>Starts the next independent frame on a single-owner pack.</summary>
    internal ChunkId FinishAndReset()
    {
        ChunkId id = Finish();
        // SHA-256 already reset in TryGetHashAndReset. BLAKE3 Finalize keeps
        // the accumulated input until the caller explicitly resets it.
        _blake3?.Reset();
        _finalized = false;
        return id;
    }

    public void Dispose()
    {
        _blake3?.Dispose();
        _sha256?.Dispose();
    }
}
