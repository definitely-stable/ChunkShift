using System.Diagnostics;
using ChunkShift.Primitives;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository;

internal sealed record RangeResult(int OutputBytes, int UniqueFrames, int Packs, int Ranges,
    long TransferBytes, long AuthenticatedBytes, TimeSpan FirstVerified, Hash256[] RejectedPacks)
{
    internal int InputFrames { get; init; }
    internal int CandidateLocations { get; init; }
    internal int SelectedFrames { get; init; }
    internal long VerifiedRepositoryBytes { get; init; }
    internal long SegmentBytesOpened { get; init; }
    internal int ReorderBytes { get; init; }
    internal TimeSpan LongestWaitForKey { get; init; }
}

// The same event advances both the watchdog and the timing sample.
// Each elapsed value is relative to entry into this window. A retry or
// a second placement of the same key cannot hide a wait for a new key.
internal struct VerificationProgress
{
    private HashSet<ChunkObjectKey>? _seen;
    private TimeSpan _last;
    internal readonly int Count => _seen?.Count ?? 0;
    internal TimeSpan First { get; private set; }
    internal TimeSpan LongestWait { get; private set; }

    internal bool Add(ChunkObjectKey key, TimeSpan elapsed)
    {
        if (!(_seen ??= []).Add(key)) return false;
        if (_seen.Count == 1) First = elapsed;
        var wait = elapsed - _last;
        if (wait > LongestWait) LongestWait = wait;
        _last = elapsed;
        return true;
    }
}

/// <summary>
/// One pinned metadata snapshot. Sources are caller-owned, exact-read transports.
/// Partial reads never populate a whole-pack lease or bypass logical verification.
/// </summary>
internal sealed partial class VerifiedRangeReader : IDisposable
{
    private FileStream? _pin;
    private Func<long>? _indexBytes;
    internal Hash256 Generation { get; }
    public void Dispose()
    {
        if (Interlocked.Exchange(ref _busy, 2) == 0) _pin?.Dispose();
    }

    private delegate void Lookup(ChunkObjectKey[] keys, Action<Hash256, StoredFrame> add, CancellationToken ct);
    private delegate void Decode(StoredFrame frame, ReadOnlySpan<byte> stored, Span<byte> decoded);
    private readonly Dictionary<Hash256, RangeEndpoint> _sources;
    private readonly bool _perWindow;
    private readonly Hash256[] _order;
    private readonly Lookup _lookup;
    private readonly FetchPolicy _policy;
    private readonly Decode? _decode;
    private int _busy;

    private VerifiedRangeReader(Hash256 generation, RangeEndpoint[] endpoints, Lookup lookup,
        FetchPolicy? policy, Decode? decode = null, Dictionary<Hash256, RangeEndpoint>? bound = null)
    {
        _perWindow = bound != null;
        _sources = bound ?? [];
        Generation = generation;
        _policy = policy ?? new();
        _policy.Validate();
        _lookup = lookup;
        _order = Array.ConvertAll(endpoints, endpoint => endpoint.Pack.Id);
        _decode = decode;
        int proofBudget = VerifiedPackSession.WindowBytes;
        foreach (var endpoint in endpoints)
            Bind(_sources, endpoint, generation, _policy, ref proofBudget);
    }

    private static void Bind(Dictionary<Hash256, RangeEndpoint> active, RangeEndpoint endpoint, Hash256 generation,
        FetchPolicy policy, ref int proofBudget)
    {
        var pack = endpoint.Pack;
        if (pack.Generation != generation || pack.Bytes <= 0 || pack.Frames < 0 ||
            pack.Suite == null || endpoint.MaxReadBytes <= 0 || endpoint.Read == null || !active.TryAdd(pack.Id, endpoint))
            throw new InvalidDataException("Invalid, stale or duplicate range source.");
        if (endpoint.Proof is { } proof)
        {
            var anchor = proof.Anchor;
            proofBudget -= proof.ProofBytes;
            if (anchor.PackId != pack.Id || anchor.PackDigest != pack.Digest ||
                anchor.PhysicalBytes != pack.Bytes || proofBudget < 0)
                throw new InvalidDataException("Unbound or oversized range outboard.");
        }
        else if (policy.RequireProof)
            throw new InvalidDataException("Missing required range outboard.");
    }

    internal static VerifiedRangeReader FromRaw(Hash256 generation,
        ReadOnlySpan<(VerifiedRawPack Index, RangeEndpoint Endpoint)> inputs, FetchPolicy? policy = null)
    {
        if (inputs.Length > FetchPolicy.MaximumSources) throw new ArgumentOutOfRangeException(nameof(inputs));
        var sources = inputs.ToArray();
        foreach (var (index, endpoint) in sources)
            if (RangePack.FromRaw(generation, index.Descriptor) != endpoint.Pack)
                throw new InvalidDataException("Source differs from pinned index.");

        void Locate(ChunkObjectKey[] keys, Action<Hash256, StoredFrame> add, CancellationToken ct)
        {
            foreach (var (index, endpoint) in sources)
                foreach (var key in keys)
                {
                    ct.ThrowIfCancellationRequested();
                    if (!index.TryLocate(key, out var item)) continue;
                    if (item.Length > int.MaxValue) throw new InvalidDataException("Frame exceeds the window.");
                    add(endpoint.Pack.Id, new(item.Key, item.Ordinal, item.Offset, (int)item.Length,
                        (int)item.Length, item.Crc32C, 0));
                }
        }
        return new(generation, Array.ConvertAll(sources, item => item.Endpoint), Locate, policy);
    }

    private FetchCandidate[] Resolve(FetchWindow window, Dictionary<ChunkObjectKey, InputStatus>? deferred,
        CancellationToken ct)
    {
        var candidates = new Dictionary<Hash256, FetchCandidate>();
        var seen = new HashSet<(Hash256, ChunkObjectKey)>();
        void Add(Hash256 id, StoredFrame frame)
        {
            if (!_sources.TryGetValue(id, out var source)) return;
            var pack = source.Pack;
            if (!window.Occurrences.TryGetValue(frame.Key, out var uses) ||
                frame.Key.HashSuite != pack.Suite || frame.RawLength != uses[0].RawLength ||
                (uint)frame.Ordinal >= (uint)pack.Frames || frame.Offset < 0 ||
                frame.StoredLength is <= 0 or > VerifiedPackSession.WindowBytes ||
                frame.StoredLength > pack.Bytes - frame.Offset ||
                !seen.Add((id, frame.Key)))
                throw new InvalidDataException("Inconsistent range lookup.");
            if (seen.Count > FetchPolicy.MaximumCandidates)
                throw new FetchLimitException("Too many candidate locations in one restore window.");
            deferred?.Remove(frame.Key);
            if (!candidates.TryGetValue(id, out var candidate))
                candidates.Add(id, candidate = new(pack, source.Proof, [], source.Remote, source.MaxReadBytes));
            if (_policy.PrimaryOnly && _perWindow) window.RememberHit(frame.Key, id);
            candidate.Frames.Add(frame);
        }
        if (window.Occurrences.Count != 0) _lookup(window.Occurrences.Keys.ToArray(), Add, ct);
        foreach (var item in candidates.Values)
        {
            item.Frames.Sort(static (a, b) => a.Offset.CompareTo(b.Offset));
            long end = 0;
            int ordinal = -1;
            foreach (var frame in item.Frames)
            {
                if (frame.Offset < end || frame.Ordinal <= ordinal)
                    throw new InvalidDataException("Inconsistent physical frame order.");
                end = frame.Offset + frame.StoredLength;
                ordinal = frame.Ordinal;
            }
        }
        // Preserve the most specific outcome only for keys that still
        // have no eligible source. A replica for A cannot repair B.
        ct.ThrowIfCancellationRequested();
        if (deferred is { Count: > 0 })
        {
            if (deferred.ContainsValue(InputStatus.Corrupt))
                throw new InvalidDataException("Corrupt reconstruction input without an eligible alternative.");
            throw new TimeoutException("Reconstruction input unavailable without an eligible alternative.");
        }
        if (_policy.PrimaryOnly && _perWindow) return candidates.Values.ToArray();
        if (_policy.PrimaryOnly)
            return _order.Where(candidates.ContainsKey).Select(id => candidates[id]).ToArray();
        return candidates.Values.OrderBy(x => x.Pack.Id.ToHexLower(), StringComparer.Ordinal).ToArray();
    }

    internal Task<RangeResult> RestoreAsync(ReadOnlyMemory<ChunkSlice> slices, Stream destination,
        CancellationToken ct = default) =>
        RestoreAsync(slices, destination, null, ct);

    internal Task<RangeResult> RestoreAsync(ReadOnlyMemory<ChunkSlice> slices, Stream destination,
        RestoreInputs? inputs, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(destination);
        if (!destination.CanWrite) throw new ArgumentException("Expected writable output.", nameof(destination));
        return RestoreCoreAsync(slices, destination, null, 0, inputs, ct);
    }

    // Only a private, unpublished staging file. Discard on failure. Different
    // ranges may be verified and written concurrently to disjoint offsets.
    internal Task<RangeResult> RestoreAtAsync(ReadOnlyMemory<ChunkSlice> slices, SafeFileHandle staging,
        long targetStart, CancellationToken ct = default) =>
        RestoreAtAsync(slices, staging, targetStart, null, ct);

    internal Task<RangeResult> RestoreAtAsync(ReadOnlyMemory<ChunkSlice> slices, SafeFileHandle staging,
        long targetStart, RestoreInputs? inputs, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(staging);
        ArgumentOutOfRangeException.ThrowIfNegative(targetStart);
        return RestoreCoreAsync(slices, null, staging, targetStart, inputs, ct);
    }

    private async Task<RangeResult> RestoreCoreAsync(ReadOnlyMemory<ChunkSlice> slices, Stream? stream,
        SafeFileHandle? staging, long targetStart, RestoreInputs? inputs, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        int state = Interlocked.CompareExchange(ref _busy, 1, 0);
        ObjectDisposedException.ThrowIf(state == 2, this);
        if (state != 0)
            throw new InvalidOperationException("Use one consumer per pinned view.");
        try
        {
            long start = Stopwatch.GetTimestamp();
            var window = new FetchWindow(slices.Span);
            if (window.OutputBytes > long.MaxValue - targetStart) throw new ArgumentOutOfRangeException(nameof(targetStart));
            int required = window.Occurrences.Count;
            int supplied = 0;
            var buffer = stream == null ? null : new byte[window.OutputBytes];
            var rejected = new HashSet<Hash256>();
            VerificationProgress progress = default;
            var gate = new Lock();
            int packs = 0, ranges = 0, locations = 0, selected = 0;
            long opened = _indexBytes?.Invoke() ?? 0;
            long verified = 0;
            long transfers = 0, authenticated = 0;
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(_policy.Watchdog);
            var options = new ParallelOptions
            {
                MaxDegreeOfParallelism = _policy.Parallelism, CancellationToken = timeout.Token
            };
            InvalidDataException? fault = null;
            async ValueTask Execute(FetchJob job, CancellationToken token)
            {
                var source = job.Endpoint;
                try
                {
                    if (job.Count == 1)
                    {
                        var range = job.Ranges[job.Start];
                        var received = new byte[range.Length];
                        for (int i = 0; i < received.Length;)
                        {
                            token.ThrowIfCancellationRequested();
                            int take = Math.Min(received.Length - i, Math.Min(_policy.RequestBytes, source.MaxReadBytes));
                            await source.Read(range.Offset + i, source.Pack.Bytes, received.AsMemory(i, take), token)
                                .ConfigureAwait(false);
                            Interlocked.Add(ref transfers, take);
                            i += take;
                        }
                        await VerifyAsync(source, range, received, token).ConfigureAwait(false);
                        return;
                    }

                    var parts = new TransferPart[job.Count];
                    var buffers = new byte[job.Count][];
                    for (int i = 0; i < job.Count; ++i)
                    {
                        var range = job.Ranges[job.Start + i];
                        buffers[i] = new byte[range.Length];
                        parts[i] = new(range.Offset, buffers[i]);
                    }
                    await source.Batch!(source.Pack.Bytes, parts, token).ConfigureAwait(false);
                    foreach (var bytes in buffers) Interlocked.Add(ref transfers, bytes.Length);
                    for (int i = 0; i < job.Count; ++i)
                        await VerifyAsync(source, job.Ranges[job.Start + i], buffers[i], token).ConfigureAwait(false);
                }
                catch (InvalidDataException error) when (_policy.Alternates != 0)
                {
                    Reject(source.Pack.Id, error);
                }
            }

            async ValueTask VerifyAsync(RangeEndpoint source, FetchRange range, byte[] received, CancellationToken token)
            {
                // Both transports may retain their destinations. Verify and
                // decode only the snapshot that will be used for assembly.
                token.ThrowIfCancellationRequested();
                byte[] data = (byte[])received.Clone();
                if (source.Proof != null)
                {
                    source.Proof.Verify(range.Offset, data, token);
                    Interlocked.Add(ref authenticated, data.Length);
                }
                foreach (var frame in range.Frames)
                {
                    token.ThrowIfCancellationRequested();
                    var stored = data.AsMemory((int)(frame.Offset - range.Offset), frame.StoredLength);
                    frame.VerifyStored(source.Pack.Id, stored.Span, accelerated: true);
                    ReadOnlyMemory<byte> raw = stored;
                    if (frame.Encoding != 0)
                    {
                        if (_decode == null) throw new InvalidDataException("Unsupported frame encoding.");
                        var decoded = new byte[frame.RawLength];
                        _decode(frame, stored.Span, decoded);
                        raw = decoded;
                    }
                    Interlocked.Add(ref verified, raw.Length);
                    await PlaceAsync(frame.Key, raw, token).ConfigureAwait(false);
                }
            }

            // Sources and pack transports share the same verified assembly
            // path. The seekable handle must refer to unpublished staging.
            async ValueTask PlaceAsync(ChunkObjectKey key, ReadOnlyMemory<byte> raw, CancellationToken token)
            {
                token.ThrowIfCancellationRequested();
                lock (gate)
                {
                    if (progress.Add(key, Stopwatch.GetElapsedTime(start)))
                        timeout.CancelAfter(_policy.Watchdog);
                }
                foreach (var use in window.Occurrences[key])
                {
                    token.ThrowIfCancellationRequested();
                    var part = raw.Slice(use.Offset, use.Length);
                    if (buffer != null) part.CopyTo(buffer.AsMemory(use.Target));
                    else await RandomAccess.WriteAsync(staging!, part, targetStart + use.Target, token)
                        .ConfigureAwait(false);
                }
            }

            void Reject(Hash256 id, InvalidDataException error)
            {
                lock (gate)
                {
                    rejected.Add(id);
                    fault ??= new InvalidDataException($"Rejected range from pack {id.ToHexLower()}.", error);
                }
            }

            try
            {
                Dictionary<ChunkObjectKey, InputStatus>? deferred = null;
                if (inputs != null)
                {
                    // A candidate is read once per unique key in this window.
                    // Keep the original target offsets, even for sparse misses.
                    foreach (var key in window.Occurrences.Keys.ToArray())
                    {
                        int length = window.Occurrences[key][0].RawLength;
                        var (raw, status) = await inputs.ResolveAsync(new(key, length), timeout.Token).ConfigureAwait(false);
                        if (raw == null)
                        {
                            if (status != InputStatus.NotFound) (deferred ??= []).Add(key, status);
                            continue;
                        }
                        await PlaceAsync(key, raw, timeout.Token).ConfigureAwait(false);
                        window.Occurrences.Remove(key);
                        supplied++;
                    }
                }
                var candidates = Resolve(window, deferred, timeout.Token);
                locations = candidates.Sum(item => item.Frames.Count);
                for (int pass = 0; ; ++pass)
                {
                    var plan = window.Select(candidates, _policy, rejected, timeout.Token);
                    int prior = rejected.Count;
                    packs += plan.Length;
                    foreach (var pack in plan)
                    {
                        ranges += pack.Ranges.Length;
                        foreach (var range in pack.Ranges) selected += range.Frames.Length;
                    }
                    // Complete a fresh plan after excluding a corrupt pack. A
                    // successful pass overwrites every target byte independently.
                    var jobs = FetchJob.Group(plan, _sources, _policy.RequestBytes);
                    await Parallel.ForEachAsync(jobs, options, Execute).ConfigureAwait(false);
                    if (rejected.Count == prior) break;
                    if (pass == _policy.Alternates)
                        throw new InvalidDataException("Alternate location budget exhausted.", fault);
                }
                timeout.Token.ThrowIfCancellationRequested();
                if (progress.Count != required) throw new InvalidDataException("Incomplete restoration.");
                // All rejected packs have now been replaced. A subsequent
                // failure belongs to the output, not the original transfer.
                fault = null;
                if (buffer is { Length: > 0 })
                {
                    // The sink can stall too. It receives only verified bytes
                    // and must honor the same cooperative cancellation token.
                    await stream!.WriteAsync(buffer, timeout.Token).ConfigureAwait(false);
                    timeout.Token.ThrowIfCancellationRequested();
                }
                timeout.CancelAfter(Timeout.InfiniteTimeSpan);
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                throw new OperationCanceledException(ct);
            }
            catch (OperationCanceledException) when (timeout.IsCancellationRequested)
            {
                if (fault != null) throw new InvalidDataException("No progress after an invalid range.", fault);
                throw new TimeoutException("Range restore made no new verified progress.");
            }
            catch (Exception error) when (fault != null && error.InnerException != fault &&
                error is KeyNotFoundException or IOException or HttpRequestException or TimeoutException or
                    UnauthorizedAccessException or InvalidDataException or FetchLimitException)
            {
                throw new InvalidDataException("Could not recover from an invalid range.",
                    new AggregateException(fault, error));
            }

            ct.ThrowIfCancellationRequested();
            return new(window.OutputBytes, progress.Count, packs, ranges, transfers, authenticated, progress.First,
                rejected.OrderBy(id => id.ToHexLower(), StringComparer.Ordinal).ToArray())
            {
                LongestWaitForKey = progress.LongestWait,
                InputFrames = supplied,
                CandidateLocations = locations,
                SelectedFrames = selected,
                VerifiedRepositoryBytes = verified,
                SegmentBytesOpened = (_indexBytes?.Invoke() ?? 0) - opened,
                ReorderBytes = buffer?.Length ?? 0
            };
        }
        finally
        {
            if (_perWindow) _sources.Clear();
            if (Interlocked.CompareExchange(ref _busy, 0, 1) == 2) _pin?.Dispose();
        }
    }
}
