using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository;

// Compiled only with the generation stack. Metadata is local and pinned. Pack
// payloads can be remote. Eligibility is resolved anew for every restore.
internal sealed partial class VerifiedRangeReader
{
    // Use identical per-pack work accounting for prospective and active plans.
    internal static void ChargeRangeFrame(PackLimits packLimits, Dictionary<PackId, long> decoded,
        PackId id, PackLocation item)
    {
        packLimits.CheckRaw(item.Key, item.RawLength);
        long total = decoded.GetValueOrDefault(id);
        if (item.RawLength > packLimits.MaxDecodedBytes - total)
            throw new PackLimitException("Requested frames exceed decoded pack work limit.");
        decoded[id] = total + item.RawLength;
        PackLimits.CheckLength(item.RawLength, packLimits.MaxMaterializedBytes);
        PackLimits.CheckLength(item.StoredLength, packLimits.MaxStoredBytes);
    }

    internal static VerifiedRangeReader FromCatalog(string directory, RepositoryHead pinned, RepositoryLimits limits,
        ReadOnlySpan<RangeEndpoint> inputs, FetchPolicy? policy = null, CancellationToken ct = default)
        => OpenCatalogRanges(directory, pinned, limits, inputs, null, policy ?? new(), ct);

    // Bind only packs observed by the current BatchLocate. The callback
    // returns borrowed transports and never performs a per-key HEAD.
    internal static VerifiedRangeReader BindCatalog(string directory, RepositoryHead pinned, RepositoryLimits limits,
        Func<RangePack, RangeEndpoint?> bind, FetchPolicy? policy = null, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(bind);
        return OpenCatalogRanges(directory, pinned, limits, [], bind, policy ?? new(), ct);
    }

    private static VerifiedRangeReader OpenCatalogRanges(string directory, RepositoryHead pinned, RepositoryLimits limits,
        ReadOnlySpan<RangeEndpoint> inputs, Func<RangePack, RangeEndpoint?>? bind, FetchPolicy policy, CancellationToken ct)
    {
        if (inputs.Length > FetchPolicy.MaximumSources) throw new ArgumentOutOfRangeException(nameof(inputs));
        var files = new PublicationFiles(directory, limits, null);
        using var opening = files.Pin();
        var view = new RepositoryReadView(files, files.Generation(pinned), ct);
        var packLimits = limits.Index.Pack;
        var endpoints = inputs.ToArray();
        Dictionary<Hash256, RangeEndpoint>? bound = bind == null ? null : [];
        var eligible = new HashSet<PackId>();
        foreach (var endpoint in endpoints)
        {
            var pack = view.Root.Find(new PackId(endpoint.Pack.Id))
                ?? throw new KeyNotFoundException("Range source outside this generation.");
            if (endpoint.Pack != new RangePack(pinned.Id.Value, pack.PackId.Value, pack.PackDigest.Value,
                    pack.HashSuite, pack.PhysicalBytes, pack.FrameCount))
                throw new InvalidDataException("Stale range source descriptor.");
            if (pack.PhysicalBytes > packLimits.MaxPhysicalBytes || pack.FrameCount > packLimits.MaxFrames)
                throw new PackLimitException("Range source exceeds the pack limits.");
            eligible.Add(pack.PackId);
        }

        void Locate(ChunkObjectKey[] keys, Action<Hash256, StoredFrame> add, CancellationToken token)
        {
            int proofBudget = VerifiedPackSession.WindowBytes;
            var decoded = new Dictionary<PackId, long>();
            var absent = new HashSet<PackId>();
            Array.Sort(keys, IndexOrder.Compare);
            view.BatchLocate(keys, (i, hit) =>
            {
                var item = hit.Frame;
                if (keys[i] != item.Key) throw new InvalidDataException("Unexpected range key.");
                var pack = hit.Pack;
                if (bind == null)
                {
                    if (!eligible.Contains(pack.PackId)) return;
                }
                else if (!bound!.ContainsKey(pack.PackId.Value))
                {
                    if (absent.Contains(pack.PackId)) return;
                    if (absent.Count + bound.Count >= FetchPolicy.MaximumCandidates)
                        throw new InvalidDataException("Excessive pack fanout in one restore window.");
                    if (pack.PhysicalBytes > packLimits.MaxPhysicalBytes || pack.FrameCount > packLimits.MaxFrames)
                        throw new PackLimitException("Range source exceeds the pack limits.");
                    var expected = new RangePack(pinned.Id.Value, pack.PackId.Value,
                        pack.PackDigest.Value, pack.HashSuite, pack.PhysicalBytes, pack.FrameCount);
                    var endpoint = bind(expected);
                    if (endpoint == null)
                    {
                        absent.Add(pack.PackId);
                        return;
                    }
                    if (endpoint.Pack != expected) throw new InvalidDataException("Stale bound range source.");
                    Bind(bound, endpoint, pinned.Id.Value, policy, ref proofBudget);
                }
                ChargeRangeFrame(packLimits, decoded, hit.Pack.PackId, item);
                add(hit.Pack.PackId.Value, new(item.Key, item.Ordinal, item.Offset, item.RawLength,
                    item.StoredLength, item.Crc32C, (ushort)item.Encoding));
            }, token);
        }

        void Verify(StoredFrame frame, ReadOnlySpan<byte> stored, Span<byte> decoded)
        {
            using var decoder = new PackDecoder(packLimits);
            decoder.Verify(new(frame.Key, frame.Ordinal, frame.Offset, frame.RawLength,
                frame.StoredLength, frame.Crc32C, (PackEncoding)frame.Encoding), stored, decoded);
        }
        return new(pinned.Id.Value, endpoints, Locate, policy, Verify, bound)
        {
            _pin = files.Pin(),
            _indexBytes = () => view.IndexBytesOpened
        };
    }
}
