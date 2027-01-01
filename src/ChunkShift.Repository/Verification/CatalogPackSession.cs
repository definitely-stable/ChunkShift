using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository;

// The adapter builds with #645. Keep the existing uncached reader and scrub independent.
internal sealed partial class VerifiedPackSession
{
    // Resolve the accepted head once for a multi-pack operation. Re-reading a mutable
    // ref for every handle could mix snapshots across an intervening publication.
    internal static async Task<VerifiedPackSession> OpenCatalogAsync(string directory, RepositoryHead head, PackId id,
        RepositoryLimits limits, VerificationBudget budget, CancellationToken ct = default)
    {
        budget.Validate();
        ct.ThrowIfCancellationRequested();
        var files = new PublicationFiles(directory, limits, null);
        using var opening = files.Pin();
        var view = new RepositoryReadView(files, files.Generation(head), ct);
        var pack = view.Root.Find(id) ?? throw new KeyNotFoundException("Pack outside this generation.");
        var policy = limits.Index.Pack;
        var file = OpenFile(files.PackPath(id));
        try
        {
            Task<PackVerification> Verify(CancellationToken token) =>
                PackVerification.VerifyAsync(file, policy, pack, false, token, batchReads: true);
            var (index, bindings) = await OpenBoundIndexAsync(file, policy, pack, ct).ConfigureAwait(false);
            StoredFrame Bind(IndexHit hit)
            {
                if (!index.TryLocate(hit.Frame.Key, out var item) || item != hit.Frame)
                    throw new InvalidDataException("Active location differs from the verified pack.");
                PackLimits.CheckLength(item.RawLength, policy.MaxMaterializedBytes);
                return new(item.Key, item.Ordinal, item.Offset, item.RawLength, item.StoredLength, item.Crc32C,
                    (ushort)item.Encoding);
            }

            StoredFrame Locate(ChunkObjectKey key, CancellationToken token)
            {
                foreach (var hit in view.Locate(key, token))
                    if (hit.Pack == pack) return Bind(hit);
                throw new KeyNotFoundException("No active copy in this pack.");
            }

            StoredFrame[] LocateBatch(RestoreRequest[] items, CancellationToken token)
            {
                var keys = items.Select(item => item.Key).Distinct().ToArray();
                Array.Sort(keys, IndexOrder.Compare);
                var resolved = new Dictionary<ChunkObjectKey, StoredFrame>(keys.Length);
                view.BatchLocate(keys, (i, hit) =>
                {
                    if (hit.Pack != pack) return;
                    if (keys[i] != hit.Frame.Key || !resolved.TryAdd(keys[i], Bind(hit)))
                        throw new InvalidDataException("Inconsistent batch location in this pack.");
                }, token);
                return Array.ConvertAll(items, item => resolved[item.Key]);
            }

            ct.ThrowIfCancellationRequested();
            var decoder = bindings == null ? null : new BoundDecoder(id, policy, bindings);
            return new(new(file, Locate, Verify, budget, policy.AcceleratedCrc, decoder, locateBatch: LocateBatch),
                head.Id.Value, id.Value, pack.PackDigest.Value, pack.PhysicalBytes);
        }
        catch
        {
            file.Dispose();
            throw;
        }
    }

    private sealed class BoundDecoder(PackId id, PackLimits policy, Hash256[] bindings) : IFrameDecoder
    {
        private readonly PackDecoder _decoder = new(policy);

        public void Verify(StoredFrame frame, ReadOnlySpan<byte> stored, Span<byte> decoded)
        {
            var location = new PackLocation(frame.Key, frame.Ordinal, frame.Offset, frame.RawLength,
                frame.StoredLength, frame.Crc32C, (PackEncoding)frame.Encoding);
            if (!bindings[frame.Ordinal].FixedTimeEquals(PackVerification.Fingerprint(stored)))
                throw new InvalidDataException($"Changed encoded frame {frame.Ordinal} in pack {id.Value.ToHexLower()}.");
            // PackDecoder resets its per-frame state. A failed operation closes the session.
            _decoder.Verify(location, stored, decoded);
        }

        public void Dispose() => _decoder.Dispose();
    }

    // Reuse the pack verifier's single-pass CRC, decode, logical and physical checks.
    // The repack API would retain its copy scratch for the entire lease. Read-only
    // sessions need only the index and, for packs containing Zstd, representation hashes.
    private static async Task<(PackIndex Index, Hash256[]? Bindings)> OpenBoundIndexAsync(FileStream file,
        PackLimits policy, PackDescriptor pack, CancellationToken ct)
    {
        // OpenAsync validates PackId, suite, frame count and physical length against pack.
        var index = await PackReader.OpenAsync(file, policy, pack, prepareCopy: false, ct).ConfigureAwait(false);
        Hash256[]? bindings = null;
        for (int i = 0; i < index.FrameCount; ++i)
        {
            ct.ThrowIfCancellationRequested();
            if (index.At(i).Encoding == PackEncoding.Raw) continue;
            if (32L * index.FrameCount > policy.MaxMetadataBytes - index.MetadataBytes)
                throw new PackLimitException("Representation bindings exceed metadata budget.");
            bindings = new Hash256[index.FrameCount];
            break;
        }

        int batch = (int)Math.Min(index.DirectoryOffset - PackLayout.HeaderBytes,
            Math.Min(PackLayout.BatchBytes, policy.MaxStoredBytes));
        var digest = await index.HashPayloadAsync(new byte[Math.Max(index.MaximumStoredLength, batch)],
            batch, bindings, ct).ConfigureAwait(false);
        if (!digest.Value.FixedTimeEquals(pack.PackDigest.Value)) throw new PackDescriptorMismatchException();
        return (index, bindings);
    }
}
