using System.Security.Cryptography;
using Blake3;
using ChunkShift.Primitives;

namespace ChunkShift.Hashing;

// Probe-only copy of src/ChunkShift/Hashing/HashSuiteIncrementalHasher.cs adapted
// because Blake3.Native defines Blake3.Hasher as a struct rather than a class
// (so `private readonly Hasher? _blake3;` fails with CS1061/CS1540).
internal sealed class HashSuiteIncrementalHasher : IDisposable
{
    private readonly bool _isBlake3;
    private Hasher _blake3;
    private readonly IncrementalHash? _sha256;
    private bool _finalized;
    private bool _disposed;

    private HashSuiteIncrementalHasher(HashSuiteId hashSuite)
    {
        if (hashSuite == HashSuiteIds.Blake3256V1)
        {
            _isBlake3 = true;
            _blake3 = Hasher.New();
            return;
        }

        if (hashSuite == HashSuiteIds.Sha256V1)
        {
            _sha256 = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            return;
        }

        throw new NotSupportedException($"Unsupported HashSuiteId '{hashSuite}'.");
    }

    internal static HashSuiteIncrementalHasher Create(HashSuiteId hashSuite) =>
        new(hashSuite);

    internal void Append(ReadOnlySpan<byte> data)
    {
        ThrowIfUnavailable();

        if (_isBlake3)
        {
            _blake3.Update(data);
            return;
        }

        _sha256!.AppendData(data);
    }

    internal Hash256 FinalizeHash()
    {
        ThrowIfUnavailable();
        _finalized = true;

        if (_isBlake3)
        {
            Blake3.Hash digest = _blake3.Finalize();
            return Hash256.FromBytes(digest.AsSpan());
        }

        Span<byte> digestBytes = stackalloc byte[32];
        if (!_sha256!.TryGetHashAndReset(digestBytes, out int written) ||
            written != digestBytes.Length)
        {
            throw new CryptographicException("SHA-256 incremental finalization failed.");
        }

        return Hash256.FromBytes(digestBytes);
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        if (_isBlake3)
        {
            _blake3.Dispose();
        }

        _sha256?.Dispose();
    }

    private void ThrowIfUnavailable()
    {
        ObjectDisposedException.ThrowIf(_disposed, this);

        if (_finalized)
        {
            throw new InvalidOperationException("Hash state has already been finalized.");
        }
    }
}
