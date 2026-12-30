using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.LocalityLab;

internal sealed record SealedPackMetadata(
    int PackOrdinal,
    string FilePath,
    RawPackDescriptor Descriptor,
    bool IsActive,
    string Role);

internal sealed record RestoreTimingSample(
    int SampleIndex,
    double ElapsedMs,
    double ThroughputMBps,
    long PhysicalBytesRead,
    int CoalescedRangesRead,
    string FileDigestHex);

internal sealed record RestoreBenchmarkResult(
    PlannerStrategyKind Strategy,
    double P50ElapsedMs,
    double P95ElapsedMs,
    double P50ThroughputMBps,
    double P95ThroughputMBps,
    long PhysicalBytesRead,
    int CoalescedRangesRead,
    bool ExactDigestMatch,
    RestoreTimingSample[] Samples);

/// <summary>
/// Physical provisional P0 pack store backed by real <see cref="PrivateRawPackWriter"/>,
/// <see cref="RawPackPolicy"/>, <see cref="RawPackReader"/>, and <see cref="RawPackRebuilder"/>
/// from <c>ChunkShift.Repository</c>.
/// </summary>
internal sealed class PhysicalPackStore : IDisposable
{
    private const long MaxPhysicalPackBytes = 128L * 1024 * 1024;
    private const int MaxFramesPerPack = 65_536;
    private const int MaxIndexBytesPerPack = MaxFramesPerPack * RawPackLayout.IndexBytesPerFrame;
    private const long MaxSingleFrameBytes = 16L * 1024 * 1024;

    private readonly string _rootDirectory;
    private readonly HashSuiteId _hashSuite;
    private readonly RawPackPolicy _packPolicy;
    private readonly RawPackReadLimits _readLimits;
    private readonly List<SealedPackMetadata> _packs = new();
    private readonly Dictionary<int, VerifiedRawPack> _verifiedPacks = new();

    private FileStream? _openStream;
    private PrivateRawPackWriter? _openWriter;
    private string? _openPath;
    private int _openPackOrdinal = -1;
    private readonly HashSet<ChunkId> _openPackSeenChunks = new();
    private long _openPackPayloadBytes;
    private int _openPackFrameCount;
    private string _openPackRole = "ingest";
    private bool _disposed;

    internal PhysicalPackStore(string rootDirectory, HashSuiteId hashSuite, long packTargetBytes)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(rootDirectory);
        ArgumentNullException.ThrowIfNull(hashSuite);
        ArgumentOutOfRangeException.ThrowIfLessThan(packTargetBytes, (long)RawPackLayout.MinimumPackBytes);

        _rootDirectory = rootDirectory;
        Directory.CreateDirectory(_rootDirectory);
        _hashSuite = hashSuite;
        _packPolicy = new RawPackPolicy(
            targetPhysicalBytes: packTargetBytes,
            maximumPhysicalBytes: Math.Max(packTargetBytes * 2, MaxPhysicalPackBytes),
            maximumFrames: MaxFramesPerPack,
            maximumIndexBytes: MaxIndexBytesPerPack);
        _readLimits = new RawPackReadLimits(
            maximumPhysicalBytes: Math.Max(packTargetBytes * 2, MaxPhysicalPackBytes),
            maximumFrames: MaxFramesPerPack,
            maximumIndexBytes: MaxIndexBytesPerPack,
            maximumFrameBytes: MaxSingleFrameBytes);
    }

    internal IReadOnlyList<SealedPackMetadata> Packs => _packs;
    internal int CurrentOpenPackOrdinal => _openPackOrdinal;
    internal int CurrentOpenPackFrameCount => _openPackFrameCount;
    internal bool CurrentOpenPackContains(ChunkId id) => _openPackSeenChunks.Contains(id);

    internal long TotalActivePhysicalPackBytes
    {
        get
        {
            long sum = 0;
            foreach (SealedPackMetadata p in _packs)
            {
                if (p.IsActive)
                {
                    sum += p.Descriptor.PhysicalBytes;
                }
            }

            return sum;
        }
    }

    internal int ActivePackCount
    {
        get
        {
            int count = 0;
            foreach (SealedPackMetadata p in _packs)
            {
                if (p.IsActive)
                {
                    count++;
                }
            }

            return count;
        }
    }

    /// <summary>
    /// Appends a verified chunk to the current building P0 pack, rotating to a fresh
    /// pack automatically when the pack target or in-pack uniqueness requires it.
    /// Returns the exact physical location of the written frame.
    /// </summary>
    internal async Task<PhysicalLocation> AppendChunkAsync(
        ChunkObjectKey key,
        ReadOnlyMemory<byte> payload,
        string role = "ingest",
        CancellationToken cancellationToken = default)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        if (key.HashSuite != _hashSuite)
        {
            throw new InvalidOperationException("Pack store suite mismatch.");
        }

        // Rotate if role changed, chunk already in current open pack (P0 pack requires unique keys per pack),
        // or policy requires rotation.
        bool mustRotate = _openWriter is not null &&
                          (_openPackRole != role || _openPackSeenChunks.Contains(key.ChunkId));

        if (!mustRotate && _openWriter is not null)
        {
            RawPackPlacement preview = _packPolicy.Evaluate(
                _openPackFrameCount == 0 ? null : _hashSuite,
                _openPackPayloadBytes,
                _openPackFrameCount,
                key.HashSuite,
                payload.Length);
            if (preview is not (RawPackPlacement.Append or RawPackPlacement.AppendDedicated))
            {
                mustRotate = true;
            }
        }

        if (mustRotate)
        {
            await SealOpenPackAsync(cancellationToken).ConfigureAwait(false);
        }

        if (_openWriter is null)
        {
            OpenNewPack(role);
        }

        long frameOffset = RawPackLayout.HeaderBytes + _openPackPayloadBytes;
        int frameOrdinal = _openPackFrameCount;
        RawPackPlacement placement = await _openWriter!.AppendMemoryAsync(payload, key, cancellationToken)
            .ConfigureAwait(false);

        if (placement is not (RawPackPlacement.Append or RawPackPlacement.AppendDedicated))
        {
            throw new InvalidOperationException($"Unexpected pack placement refusal after preflight: {placement}");
        }

        uint crc = ~RawPackCrc32C.Append(uint.MaxValue, payload.Span);
        _openPackSeenChunks.Add(key.ChunkId);
        _openPackPayloadBytes = checked(_openPackPayloadBytes + payload.Length);
        _openPackFrameCount++;

        var location = new PhysicalLocation(
            PackOrdinal: _openPackOrdinal,
            FrameOrdinal: frameOrdinal,
            PhysicalOffset: frameOffset,
            RawLength: payload.Length,
            StoredLength: payload.Length,
            Encoding: PhysicalEncodingKind.Raw,
            GroupId: -1,
            GroupStoredLength: payload.Length,
            GroupDecodedLength: payload.Length,
            DictionaryId: -1,
            DictionaryStoredLength: 0,
            PhysicalChecksum: crc);

        if (placement == RawPackPlacement.AppendDedicated)
        {
            await SealOpenPackAsync(cancellationToken).ConfigureAwait(false);
        }

        return location;
    }

    internal async Task<SealedPackMetadata?> SealOpenPackAsync(CancellationToken cancellationToken = default)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        if (_openWriter is null)
        {
            return null;
        }

        if (_openPackFrameCount == 0)
        {
            _openWriter.Dispose();
            _openStream!.Dispose();
            if (_openPath is not null && File.Exists(_openPath))
            {
                File.Delete(_openPath);
            }

            ResetOpenState();
            return null;
        }

        RawPackDescriptor descriptor = await _openWriter.CompleteAsync(cancellationToken).ConfigureAwait(false);
        _openWriter.Dispose();
        await _openStream!.DisposeAsync().ConfigureAwait(false);

        string path = _openPath!;
        int ordinal = _openPackOrdinal;
        string role = _openPackRole;
        ResetOpenState();

        // Immediately verify the sealed P0 pack using the independent RawPackReader.
        using (var verifyStream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 64 * 1024, FileOptions.SequentialScan))
        {
            VerifiedRawPack verified = await RawPackReader.VerifyAsync(verifyStream, _readLimits, descriptor, cancellationToken)
                .ConfigureAwait(false);
            _verifiedPacks[ordinal] = verified;
        }

        var meta = new SealedPackMetadata(ordinal, path, descriptor, IsActive: true, role);
        _packs.Add(meta);
        return meta;
    }

    internal void MarkPackRetired(int packOrdinal)
    {
        for (int i = 0; i < _packs.Count; i++)
        {
            if (_packs[i].PackOrdinal == packOrdinal)
            {
                _packs[i] = _packs[i] with { IsActive = false };
                return;
            }
        }
    }

    /// <summary>
    /// Proves destructive derived-index rebuild from active P0 packs alone using
    /// <see cref="RawPackRebuilder.RebuildAsync"/>.
    /// </summary>
    internal async Task<(RebuiltPhysicalIndex Rebuilt, SparseLocationIndex RebuiltIndex)> RebuildActiveIndexFromPacksAsync(
        CancellationToken cancellationToken = default)
    {
        await SealOpenPackAsync(cancellationToken).ConfigureAwait(false);

        var activePaths = new List<string>();
        var packIdToOrdinal = new Dictionary<RawPackId, int>();
        long totalBytes = 0;
        int totalFrames = 0;

        foreach (SealedPackMetadata p in _packs)
        {
            if (!p.IsActive)
            {
                continue;
            }

            activePaths.Add(p.FilePath);
            packIdToOrdinal.Add(p.Descriptor.PackId, p.PackOrdinal);
            totalBytes = checked(totalBytes + p.Descriptor.PhysicalBytes);
            totalFrames = checked(totalFrames + p.Descriptor.FrameCount);
        }

        var rebuildLimits = new RawPackRebuildLimits(
            _readLimits,
            maximumPacks: Math.Max(1, activePaths.Count),
            maximumTotalPhysicalBytes: Math.Max(RawPackLayout.MinimumPackBytes, totalBytes),
            maximumTotalLocations: Math.Max(1, totalFrames));

        RebuiltPhysicalIndex rebuilt = await RawPackRebuilder.RebuildAsync(activePaths, rebuildLimits, cancellationToken)
            .ConfigureAwait(false);
        SparseLocationIndex rebuiltIndex = SparseLocationIndex.BuildFromRebuiltIndex(rebuilt, packIdToOrdinal);
        return (rebuilt, rebuiltIndex);
    }

    /// <summary>
    /// Executes real disk reads of coalesced physical ranges for <paramref name="plan"/>,
    /// verifies every frame CRC32C and logical ChunkId digest, reconstructs the full
    /// target file in manifest order, verifies whole-file FileDigest, and measures
    /// repeated multi-sample local restore throughput.
    /// </summary>
    internal async Task<RestoreBenchmarkResult> ExecuteAndBenchmarkRestoreAsync(
        LogicalVersionManifest manifest,
        ReconstructionPlan plan,
        int warmupRuns,
        int measuredSamples,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(manifest);
        ArgumentNullException.ThrowIfNull(plan);
        await SealOpenPackAsync(cancellationToken).ConfigureAwait(false);

        var pathByOrdinal = new Dictionary<int, string>(_packs.Count);
        foreach (SealedPackMetadata p in _packs)
        {
            pathByOrdinal[p.PackOrdinal] = p.FilePath;
        }

        // Pre-index ranges per pack for fast extraction of each planned chunk from the fetched range buffer.
        var samples = new RestoreTimingSample[measuredSamples];
        bool allExact = true;

        int totalIterations = warmupRuns + measuredSamples;
        for (int iter = 0; iter < totalIterations; iter++)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var sw = Stopwatch.StartNew();
            (long bytesRead, string digestHex) = await ExecuteSingleDiskRestoreAsync(manifest, plan, pathByOrdinal, cancellationToken)
                .ConfigureAwait(false);
            sw.Stop();

            bool exact = string.Equals(digestHex, manifest.FileDigest.ToHexLower(), StringComparison.Ordinal);
            allExact &= exact;
            if (!exact)
            {
                throw new InvalidDataException(
                    $"Reconstructed FileDigest mismatch for {manifest.WorkloadId} v{manifest.VersionIndex} ({plan.Strategy}): " +
                    $"expected {manifest.FileDigest.ToHexLower()}, observed {digestHex}.");
            }

            if (iter >= warmupRuns)
            {
                double elapsedMs = sw.Elapsed.TotalMilliseconds;
                double throughputMBps = elapsedMs > 0
                    ? (manifest.LogicalBytes / (1024.0 * 1024.0)) / (elapsedMs / 1000.0)
                    : 0.0;
                samples[iter - warmupRuns] = new RestoreTimingSample(
                    SampleIndex: iter - warmupRuns + 1,
                    ElapsedMs: elapsedMs,
                    ThroughputMBps: throughputMBps,
                    PhysicalBytesRead: bytesRead,
                    CoalescedRangesRead: plan.CoalescedRanges.Length,
                    FileDigestHex: digestHex);
            }
        }

        double[] elapsedSorted = samples.Select(s => s.ElapsedMs).OrderBy(x => x).ToArray();
        double[] throughputSorted = samples.Select(s => s.ThroughputMBps).OrderBy(x => x).ToArray();
        double p50Ms = Percentile(elapsedSorted, 0.50);
        double p95Ms = Percentile(elapsedSorted, 0.95);
        double p50MBps = Percentile(throughputSorted, 0.50);
        double p95MBps = Percentile(throughputSorted, 0.05); // 5th percentile throughput corresponds to p95 latency

        return new RestoreBenchmarkResult(
            plan.Strategy,
            P50ElapsedMs: p50Ms,
            P95ElapsedMs: p95Ms,
            P50ThroughputMBps: p50MBps,
            P95ThroughputMBps: p95MBps,
            PhysicalBytesRead: samples[0].PhysicalBytesRead,
            CoalescedRangesRead: plan.CoalescedRanges.Length,
            ExactDigestMatch: allExact,
            Samples: samples);
    }

    private static async Task<(long BytesRead, string FileDigestHex)> ExecuteSingleDiskRestoreAsync(
        LogicalVersionManifest manifest,
        ReconstructionPlan plan,
        Dictionary<int, string> pathByOrdinal,
        CancellationToken cancellationToken)
    {
        // Map (PackOrdinal, PhysicalOffset) -> verified chunk payload bytes.
        var fetchedChunks = new Dictionary<ChunkObjectKey, byte[]>(plan.UniqueLogicalChunksInTarget);

        // Group ranges by pack so each pack file is opened once per reconstruction.
        var rangesByPack = new Dictionary<int, List<PhysicalFetchRange>>();
        foreach (PhysicalFetchRange range in plan.CoalescedRanges)
        {
            if (!rangesByPack.TryGetValue(range.PackOrdinal, out List<PhysicalFetchRange>? list))
            {
                list = new List<PhysicalFetchRange>();
                rangesByPack.Add(range.PackOrdinal, list);
            }

            list.Add(range);
        }

        // Index planned unique chunks by pack to slice out of each coalesced range buffer.
        var chunksByPack = new Dictionary<int, List<(ChunkObjectKey Key, PhysicalLocation Loc)>>();
        var seenKeys = new HashSet<ChunkObjectKey>();
        foreach (PlannedChunkFetch fetch in plan.Assignments)
        {
            if (!seenKeys.Add(fetch.Key))
            {
                continue;
            }

            if (!chunksByPack.TryGetValue(fetch.Location.PackOrdinal, out List<(ChunkObjectKey, PhysicalLocation)>? list))
            {
                list = new List<(ChunkObjectKey, PhysicalLocation)>();
                chunksByPack.Add(fetch.Location.PackOrdinal, list);
            }

            list.Add((fetch.Key, fetch.Location));
        }

        long totalPhysicalBytesRead = 0;

        foreach (KeyValuePair<int, List<PhysicalFetchRange>> kvp in rangesByPack)
        {
            int packOrdinal = kvp.Key;
            List<PhysicalFetchRange> ranges = kvp.Value;
            List<(ChunkObjectKey Key, PhysicalLocation Loc)> packChunks = chunksByPack[packOrdinal];
            packChunks.Sort(static (a, b) => a.Loc.PhysicalOffset.CompareTo(b.Loc.PhysicalOffset));

            using Microsoft.Win32.SafeHandles.SafeFileHandle handle = File.OpenHandle(
                pathByOrdinal[packOrdinal],
                FileMode.Open,
                FileAccess.Read,
                FileShare.Read,
                FileOptions.RandomAccess);

            int chunkCursor = 0;
            foreach (PhysicalFetchRange range in ranges)
            {
                cancellationToken.ThrowIfCancellationRequested();
                int len = checked((int)range.Length);
                byte[] rangeBuffer = new byte[len];
                int readTotal = 0;
                while (readTotal < len)
                {
                    int read = await RandomAccess.ReadAsync(
                        handle,
                        rangeBuffer.AsMemory(readTotal),
                        range.StartOffset + readTotal,
                        cancellationToken).ConfigureAwait(false);
                    if (read <= 0)
                    {
                        throw new EndOfStreamException("Truncated pack read during coalesced restore.");
                    }

                    readTotal += read;
                }

                totalPhysicalBytesRead += readTotal;

                // Extract and cryptographically verify every planned chunk inside this range.
                while (chunkCursor < packChunks.Count &&
                       packChunks[chunkCursor].Loc.PhysicalOffset < range.EndOffset)
                {
                    (ChunkObjectKey key, PhysicalLocation loc) = packChunks[chunkCursor];
                    int relStart = checked((int)(loc.PhysicalOffset - range.StartOffset));
                    int rawLen = checked((int)loc.RawLength);
                    ReadOnlySpan<byte> span = rangeBuffer.AsSpan(relStart, rawLen);

                    uint observedCrc = ~RawPackCrc32C.Append(uint.MaxValue, span);
                    if (observedCrc != loc.PhysicalChecksum)
                    {
                        throw new InvalidDataException($"CRC32C mismatch for chunk {key.ChunkId} in pack {packOrdinal}.");
                    }

                    using var digest = new ChunkDigest(key.HashSuite);
                    digest.Append(span);
                    if (!digest.Finish().Value.FixedTimeEquals(key.ChunkId.Value))
                    {
                        throw new InvalidDataException($"Logical ChunkId digest mismatch for chunk {key.ChunkId}.");
                    }

                    fetchedChunks.Add(key, span.ToArray());
                    chunkCursor++;
                }
            }
        }

        // Assemble full logical stream in manifest order and compute whole-file SHA-256 FileDigest.
        using var fileHasher = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        long logicalPos = 0;
        foreach (ManifestEntry entry in manifest.Entries)
        {
            byte[] payload = fetchedChunks[entry.Key];
            if (payload.Length != entry.Length)
            {
                throw new InvalidDataException("Chunk payload length mismatch during assembly.");
            }

            fileHasher.AppendData(payload);
            logicalPos += payload.Length;
        }

        if (logicalPos != manifest.LogicalBytes)
        {
            throw new InvalidDataException("Reconstructed logical length mismatch.");
        }

        string hex = Convert.ToHexStringLower(fileHasher.GetHashAndReset());
        return (totalPhysicalBytesRead, hex);
    }

    private void OpenNewPack(string role)
    {
        int ordinal = _packs.Count;
        string fileName = $"pack-{ordinal:D4}-{role}.cspack0";
        string path = Path.Combine(_rootDirectory, fileName);
        _openStream = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None, 64 * 1024, FileOptions.Asynchronous);
        _openWriter = new PrivateRawPackWriter(_openStream, _packPolicy, _hashSuite);
        _openPath = path;
        _openPackOrdinal = ordinal;
        _openPackRole = role;
        _openPackPayloadBytes = 0;
        _openPackFrameCount = 0;
        _openPackSeenChunks.Clear();
    }

    private void ResetOpenState()
    {
        _openWriter = null;
        _openStream = null;
        _openPath = null;
        _openPackOrdinal = -1;
        _openPackPayloadBytes = 0;
        _openPackFrameCount = 0;
        _openPackSeenChunks.Clear();
    }

    private static double Percentile(double[] sorted, double p)
    {
        if (sorted.Length == 0)
        {
            return 0.0;
        }

        if (sorted.Length == 1)
        {
            return sorted[0];
        }

        double idx = p * (sorted.Length - 1);
        int lo = (int)Math.Floor(idx);
        int hi = (int)Math.Ceiling(idx);
        double frac = idx - lo;
        return sorted[lo] * (1.0 - frac) + sorted[hi] * frac;
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        _openWriter?.Dispose();
        _openStream?.Dispose();
    }
}
