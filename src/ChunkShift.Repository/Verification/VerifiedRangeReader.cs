using System.Diagnostics;
using ChunkShift.Primitives;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository;

internal sealed record RangeResult(int OutputBytes, int UniqueFrames, int Packs, int Ranges,
    long TransferBytes, long AuthenticatedBytes, TimeSpan FirstVerified, Hash256[] RejectedPacks);

/// <summary>
/// One pinned metadata snapshot. Sources are caller-owned, exact-read transports.
/// Partial reads never populate a whole-pack lease or bypass logical verification.
/// </summary>
internal sealed partial class VerifiedRangeReader : IDisposable
{
    private FileStream? _pin;
    public void Dispose()
    {
        if (Interlocked.Exchange(ref _busy, 2) == 0) _pin?.Dispose();
    }

    private delegate void Lookup(ChunkObjectKey[] keys, Action<Hash256, StoredFrame> add, CancellationToken ct);
    private delegate void Decode(StoredFrame frame, ReadOnlySpan<byte> stored, Span<byte> decoded);
    private readonly Dictionary<Hash256, RangeEndpoint> _sources = [];
    private readonly Hash256[] _order;
    private readonly Lookup _lookup;
    private readonly FetchPolicy _policy;
    private readonly Decode? _decode;
    private int _busy;

    private VerifiedRangeReader(Hash256 generation, RangeEndpoint[] endpoints, Lookup lookup,
        FetchPolicy? policy, Decode? decode = null)
    {
        _policy = policy ?? new();
        _policy.Validate();
        _lookup = lookup;
        _order = Array.ConvertAll(endpoints, endpoint => endpoint.Pack.Id);
        _decode = decode;
        int proofBudget = VerifiedPackSession.WindowBytes;
        foreach (var endpoint in endpoints)
        {
            var pack = endpoint.Pack;
            if (pack.Generation != generation || pack.Bytes <= 0 || pack.Frames < 0 ||
                pack.Suite == null || endpoint.Read == null || !_sources.TryAdd(pack.Id, endpoint))
                throw new InvalidDataException("Invalid, stale or duplicate range source.");
            if (endpoint.Proof is { } proof)
            {
                var anchor = proof.Anchor;
                proofBudget -= proof.ProofBytes;
                if (anchor.PackId != pack.Id || anchor.PackDigest != pack.Digest ||
                    anchor.PhysicalBytes != pack.Bytes || proofBudget < 0)
                    throw new InvalidDataException("Unbound or oversized range outboard.");
            }
            else if (_policy.RequireProof)
                throw new InvalidDataException("Missing required range outboard.");
        }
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

    private FetchCandidate[] Resolve(FetchWindow window, CancellationToken ct)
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
                !seen.Add((id, frame.Key)) || seen.Count > FetchPolicy.MaximumCandidates)
                throw new InvalidDataException("Inconsistent range lookup or candidate limit exceeded.");
            if (!candidates.TryGetValue(id, out var candidate))
                candidates.Add(id, candidate = new(pack, source.Proof, []));
            candidate.Frames.Add(frame);
        }
        if (window.OutputBytes > 0) _lookup(window.Occurrences.Keys.ToArray(), Add, ct);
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
        if (_policy.PrimaryOnly)
            return _order.Where(candidates.ContainsKey).Select(id => candidates[id]).ToArray();
        return candidates.Values.OrderBy(x => x.Pack.Id.ToHexLower(), StringComparer.Ordinal).ToArray();
    }

    internal Task<RangeResult> RestoreAsync(ReadOnlyMemory<ChunkSlice> slices, Stream destination,
        CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(destination);
        if (!destination.CanWrite) throw new ArgumentException("Expected writable output.", nameof(destination));
        return RestoreCoreAsync(slices, destination, null, 0, ct);
    }

    // Only a private, unpublished staging file. Discard on failure. Different
    // ranges may be verified and written concurrently to disjoint offsets.
    internal Task<RangeResult> RestoreAtAsync(ReadOnlyMemory<ChunkSlice> slices, SafeFileHandle staging,
        long targetStart, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(staging);
        ArgumentOutOfRangeException.ThrowIfNegative(targetStart);
        return RestoreCoreAsync(slices, null, staging, targetStart, ct);
    }

    private async Task<RangeResult> RestoreCoreAsync(ReadOnlyMemory<ChunkSlice> slices, Stream? stream,
        SafeFileHandle? staging, long targetStart, CancellationToken ct)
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
            var candidates = Resolve(window, ct);
            var buffer = stream == null ? null : new byte[window.OutputBytes];
            var rejected = new HashSet<Hash256>();
            var progress = new HashSet<ChunkObjectKey>();
            var gate = new Lock();
            TimeSpan first = default;
            int packs = 0, ranges = 0;
            long transfers = 0, authenticated = 0;
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(_policy.Watchdog);
            var options = new ParallelOptions
            {
                MaxDegreeOfParallelism = _policy.Parallelism, CancellationToken = timeout.Token
            };
            InvalidDataException? fault = null;
            async ValueTask Execute((Hash256 Id, FetchRange Range) job, CancellationToken token)
            {
                var (id, range) = job;
                var source = _sources[id];
                byte[] data;
                try
                {
                    // A transport may retain its destination. Verify and decode
                    // from a private snapshot never handed to the transport.
                    var received = new byte[range.Length];
                    for (int i = 0; i < received.Length;)
                    {
                        token.ThrowIfCancellationRequested();
                        int take = Math.Min(received.Length - i, _policy.RequestBytes);
                        await source.Read(range.Offset + i, source.Pack.Bytes, received.AsMemory(i, take), token)
                            .ConfigureAwait(false);
                        Interlocked.Add(ref transfers, take);
                        i += take;
                    }
                    token.ThrowIfCancellationRequested();
                    data = (byte[])received.Clone();
                    if (source.Proof != null)
                    {
                        source.Proof.Verify(range.Offset, data, token);
                        Interlocked.Add(ref authenticated, data.Length);
                    }
                }
                catch (InvalidDataException error) when (_policy.Alternates != 0)
                {
                    Reject(id, error);
                    return;
                }

                foreach (var frame in range.Frames)
                {
                    token.ThrowIfCancellationRequested();
                    ReadOnlyMemory<byte> raw;
                    try
                    {
                        var stored = data.AsMemory((int)(frame.Offset - range.Offset), frame.StoredLength);
                        frame.VerifyStored(id, stored.Span, accelerated: true);
                        raw = stored;
                        if (frame.Encoding != 0)
                        {
                            if (_decode == null) throw new InvalidDataException("Unsupported frame encoding.");
                            var decoded = new byte[frame.RawLength];
                            _decode(frame, stored.Span, decoded);
                            raw = decoded;
                        }
                    }
                    catch (InvalidDataException error) when (_policy.Alternates != 0)
                    {
                        Reject(id, error);
                        return;
                    }

                    token.ThrowIfCancellationRequested();
                    lock (gate)
                    {
                        if (progress.Add(frame.Key))
                        {
                            if (progress.Count == 1) first = Stopwatch.GetElapsedTime(start);
                            timeout.CancelAfter(_policy.Watchdog);
                        }
                    }
                    foreach (var use in window.Occurrences[frame.Key])
                    {
                        token.ThrowIfCancellationRequested();
                        var part = raw.Slice(use.Offset, use.Length);
                        if (buffer != null) part.CopyTo(buffer.AsMemory(use.Target));
                        else await RandomAccess.WriteAsync(staging!, part, targetStart + use.Target, token)
                            .ConfigureAwait(false);
                    }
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
                for (int pass = 0; ; ++pass)
                {
                    var plan = window.Select(candidates, _policy, rejected, timeout.Token);
                    int prior = rejected.Count;
                    packs += plan.Length;
                    ranges += plan.Sum(pack => pack.Ranges.Length);
                    // Complete a fresh plan after excluding a corrupt pack. A
                    // successful pass overwrites every target byte independently.
                    var jobs = plan.SelectMany(pack => pack.Ranges.Select(range => (pack.Pack.Id, range)));
                    await Parallel.ForEachAsync(jobs, options, Execute).ConfigureAwait(false);
                    if (rejected.Count == prior) break;
                    if (pass == _policy.Alternates)
                        throw new InvalidDataException("Alternate location budget exhausted.", fault);
                }
                timeout.Token.ThrowIfCancellationRequested();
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
                error is KeyNotFoundException or IOException or HttpRequestException or TimeoutException or InvalidDataException)
            {
                throw new InvalidDataException("Could not recover from an invalid range.",
                    new AggregateException(fault, error));
            }

            ct.ThrowIfCancellationRequested();
            if (progress.Count != window.Occurrences.Count) throw new InvalidDataException("Incomplete restoration.");
            if (buffer is { Length: > 0 }) await stream!.WriteAsync(buffer, ct).ConfigureAwait(false);
            return new(window.OutputBytes, progress.Count, packs, ranges, transfers, authenticated, first, rejected.OrderBy(id => id.ToHexLower(), StringComparer.Ordinal).ToArray());
        }
        finally
        {
            if (Interlocked.CompareExchange(ref _busy, 0, 1) == 2) _pin?.Dispose();
        }
    }
}
