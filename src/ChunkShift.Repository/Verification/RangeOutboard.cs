using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository;

// The caller supplies a trusted anchor from a publisher that checked the
// complete pack. A root supplied by the same untrusted GET proves nothing.
internal readonly record struct TrustedBlockRoot(Hash256 PackId, Hash256 PackDigest, long PhysicalBytes,
    int BlockBytes, Hash256 Root);

internal delegate ValueTask RangeRead(long offset, long totalLength, Memory<byte> privateDestination, CancellationToken ct);

/// <summary>
/// Optional, rebuildable two-level Merkle index. A client verifies and caches
/// the entire bounded leaf list once and authenticates each fetched block.
/// The index is external to the pack. No wire field or logical ID changes.
/// </summary>
internal sealed class RangeOutboard
{
    private const int HashBytes = 32;
    internal const int MaximumProofBytes = 2 << 20;
    private readonly byte[] _leaves;
    internal TrustedBlockRoot Anchor { get; }
    internal int ProofBytes => _leaves.Length;
    internal byte[] Export() => (byte[])_leaves.Clone();

    private RangeOutboard(TrustedBlockRoot anchor, byte[] leaves) => (Anchor, _leaves) = (anchor, leaves);

    private static int Size(long length, int block)
    {
        if (length <= 0 || block is not (16_384 or 65_536 or 262_144 or 1_048_576))
            throw new InvalidDataException("Unsupported range proof geometry.");
        long blocks = 1 + (length - 1) / block;
        if (blocks > MaximumProofBytes / HashBytes) throw new InvalidDataException("Range proof exceeds policy.");
        return (int)blocks * HashBytes;
    }

    private static Hash256 Root(TrustedBlockRoot anchor, ReadOnlySpan<byte> leaves)
    {
        // Fixed-width fields and ordered 32-byte leaves bind positions,
        // grouping, exact last-block length and both physical identities.
        using var root = new ChunkDigest(HashSuiteIds.Blake3256V1);
        root.Append("ChunkShift/experimental/range-index/1\0"u8);
        Span<byte> header = stackalloc byte[76];
        anchor.PackId.CopyTo(header[..32]);
        anchor.PackDigest.CopyTo(header[32..64]);
        BinaryPrimitives.WriteInt64LittleEndian(header[64..], anchor.PhysicalBytes);
        BinaryPrimitives.WriteInt32LittleEndian(header[72..], anchor.BlockBytes);
        root.Append(header);
        root.Append(leaves);
        return root.Finish().Value;
    }

    // Leaves are the standard BLAKE3 hashes of complete blocks. The domain
    // of the parent is separate from all repository and manifest identities.
    private static Hash256 Leaf(ReadOnlySpan<byte> block) => ChunkDigest.Hash(HashSuiteIds.Blake3256V1, block).Value;

    internal static async Task<RangeOutboard> BuildAsync(Stream pack, Hash256 id, Hash256 digest,
        long physicalBytes, int blockBytes, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        RawPackReader.EnsureReadable(pack);
        int size = Size(physicalBytes, blockBytes);
        if (pack.Length != physicalBytes) throw new InvalidDataException("Pack size differs from descriptor.");
        pack.Position = 0;
        var leaves = new byte[size];
        var block = new byte[(int)Math.Min(blockBytes, physicalBytes)];
        var received = new byte[block.Length];
        using var whole = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        long remaining = physicalBytes;
        for (int i = 0; i < size; i += HashBytes)
        {
            ct.ThrowIfCancellationRequested();
            int take = (int)Math.Min(block.Length, remaining);
            await pack.ReadExactlyAsync(received.AsMemory(0, take), ct).ConfigureAwait(false);
            // Neither leaf hashes nor the complete digest may race a stream
            // that has kept a reference to its destination.
            received.AsSpan(0, take).CopyTo(block);
            whole.AppendData(block, 0, take);
            Leaf(block.AsSpan(0, take)).CopyTo(leaves.AsSpan(i, HashBytes));
            remaining -= take;
        }
        if (pack.Length != physicalBytes || remaining != 0 ||
            !digest.FixedTimeEquals(Hash256.FromBytes(whole.GetHashAndReset())))
            throw new InvalidDataException("Cannot attest a different physical object.");
        var anchor = new TrustedBlockRoot(id, digest, physicalBytes, blockBytes, default);
        var result = new RangeOutboard(anchor with { Root = Root(anchor, leaves) }, leaves);
        ct.ThrowIfCancellationRequested();
        return result;
    }

    internal static RangeOutboard Import(TrustedBlockRoot anchor, ReadOnlySpan<byte> sidecar)
    {
        if (sidecar.Length != Size(anchor.PhysicalBytes, anchor.BlockBytes))
            throw new InvalidDataException("Wrong range proof length.");
        byte[] leaves = sidecar.ToArray();
        if (!Root(anchor, leaves).FixedTimeEquals(anchor.Root))
            throw new InvalidDataException("Untrusted range proof.");
        return new(anchor, leaves);
    }

    internal static async Task<RangeOutboard> FetchAsync(TrustedBlockRoot anchor, RangeRead read,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        byte[] body = new byte[Size(anchor.PhysicalBytes, anchor.BlockBytes)];
        await read(0, body.Length, body, ct).ConfigureAwait(false);
        var result = Import(anchor, body);
        ct.ThrowIfCancellationRequested();
        return result;
    }

    internal (long Start, long End) Cover(long start, long end)
    {
        if (start < 0 || end <= start || end > Anchor.PhysicalBytes)
            throw new InvalidDataException("Invalid range proof extent.");
        int block = Anchor.BlockBytes;
        // Size() bounds physical length even for untrusted anchors.
        return (start / block * block, Math.Min(((end - 1) / block + 1) * block, Anchor.PhysicalBytes));
    }

    internal void Verify(long start, ReadOnlySpan<byte> body, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (start < 0 || body.Length > Anchor.PhysicalBytes - start ||
            Cover(start, start + body.Length) != (start, start + body.Length))
            throw new InvalidDataException("An authenticated read requires complete physical blocks.");
        int block = Anchor.BlockBytes;
        int offset = (int)(start / block) * HashBytes;
        while (!body.IsEmpty)
        {
            ct.ThrowIfCancellationRequested();
            int take = Math.Min(block, body.Length);
            if (!Leaf(body[..take]).FixedTimeEquals(Hash256.FromBytes(_leaves.AsSpan(offset, HashBytes))))
                throw new InvalidDataException($"Changed physical block at offset {start}.");
            body = body[take..];
            start += take;
            offset += HashBytes;
        }
    }
}
