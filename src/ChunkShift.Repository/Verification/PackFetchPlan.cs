using ChunkShift.Primitives;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository;

/// <summary>One occurrence in a bounded logical output window. All offsets are zero-based.</summary>
internal readonly record struct ChunkSlice(ChunkObjectKey Key, int RawLength, int Offset, int Length, int Target)
{
    // Adapter for an already resolved manifest run. No pack coordinates or HTTP
    // values enter this step. Larger manifests can use #134's seekable planner.
    internal static ChunkSlice[] FromRun(ReadOnlySpan<RestoreRequest> run, long start, int length)
    {
        if (start < 0 || (uint)length > VerifiedPackSession.WindowBytes)
            throw new ArgumentOutOfRangeException(nameof(start));
        List<ChunkSlice> slices = [];
        int target = 0;
        foreach (var item in run)
        {
            if (item.RawLength < 0) throw new InvalidDataException("Negative logical length.");
            if (start >= item.RawLength)
            {
                start -= item.RawLength;
                continue;
            }

            if (target == length) return slices.ToArray();
            if (slices.Count == VerifiedPackSession.WindowRequests)
                throw new InvalidDataException("Split the request into smaller windows.");
            int take = Math.Min(item.RawLength - (int)start, length - target);
            slices.Add(new(item.Key, item.RawLength, (int)start, take, target));
            start = 0;
            target += take;
            if (target == length) break;
        }
        if (start != 0 || target != length) throw new InvalidDataException("Range outside the manifest.");
        return slices.ToArray();
    }
}

internal readonly record struct RangePack(Hash256 Generation, Hash256 Id, Hash256 Digest,
    HashSuiteId Suite, long Bytes, int Frames)
{
    internal static RangePack FromRaw(Hash256 generation, RawPackDescriptor pack) =>
        new(generation, pack.PackId.Value, pack.PackDigest.Value, pack.HashSuite, pack.PhysicalBytes, pack.FrameCount);
}

internal sealed record RangeEndpoint(RangePack Pack, RangeRead Read, RangeOutboard? Proof = null)
{
    internal RangeBatchRead? Batch { get; init; }
    internal bool Remote { get; init; }
    internal int MaxReadBytes { get; init; } = FetchPolicy.MaximumRequest;

    internal static RangeEndpoint FromFile(RangePack pack, SafeFileHandle handle, RangeOutboard? proof = null)
    {
        async ValueTask ReadAt(long offset, long total, Memory<byte> output, CancellationToken ct)
        {
            if (offset < 0 || total != pack.Bytes || output.Length > total - offset ||
                RandomAccess.GetLength(handle) != total) throw new InvalidDataException("Stale local range.");
            while (output.Length > 0)
            {
                ct.ThrowIfCancellationRequested();
                int n = await RandomAccess.ReadAsync(handle, output, offset, ct).ConfigureAwait(false);
                if (n == 0) throw new InvalidDataException("Truncated local range.");
                offset += n;
                output = output[n..];
            }
            if (RandomAccess.GetLength(handle) != total) throw new InvalidDataException("Changed local extent.");
        }
        return new(pack, ReadAt, proof);
    }
}

internal sealed class FetchLimitException(string message) : InvalidOperationException(message);

internal sealed record FetchPolicy(int Parallelism = 2, int GapBytes = 0, int RequestBytes = 4 << 20,
    bool PrimaryOnly = false, bool RequireProof = false, int Alternates = 0, TimeSpan? NoProgress = null,
    bool PreferLocal = false, int ExtraBytes = FetchPolicy.MaximumFetch)
{
    internal const int MaximumSources = 64;
    internal const int MaximumCandidates = 4096;
    internal const int MaximumFetch = 16 << 20;
    internal const int MaximumRequest = 4 << 20;
    internal const int MaximumParts = 8;
    internal TimeSpan Watchdog => NoProgress ?? TimeSpan.FromMinutes(1);

    internal void Validate()
    {
        if (PrimaryOnly && PreferLocal || Parallelism is < 1 or > 8 || GapBytes is < 0 or > 1 << 20 ||
            ExtraBytes is < 0 or > MaximumFetch ||
            RequestBytes is < 16 << 10 or > MaximumRequest || Alternates is < 0 or > 2 ||
            Watchdog.TotalMilliseconds is < 1 or > uint.MaxValue - 1)
            throw new ArgumentOutOfRangeException(nameof(FetchPolicy));
    }
}

// Only validated metadata enters the execution plan. There are no URLs, file
// handles or HTTP fields here. Byte ranges are disjoint within each pack.
internal sealed record FetchRange(long Offset, int Length, StoredFrame[] Frames);
internal sealed record PackFetchPlan(RangePack Pack, FetchRange[] Ranges);
internal sealed record FetchCandidate(RangePack Pack, RangeOutboard? Proof, List<StoredFrame> Frames,
    bool Remote = false, int MaxReadBytes = FetchPolicy.MaximumRequest);

// An execution group contains only references to ranges from the original
// plan. Single-range readers keep per-range parallelism. Cap batch fanout
// and aggregate size independently of any HTTP representation.
internal readonly record struct FetchJob(RangeEndpoint Endpoint, FetchRange[] Ranges, int Start, int Count)
{
    internal static IEnumerable<FetchJob> Group(PackFetchPlan[] plan,
        IReadOnlyDictionary<Hash256, RangeEndpoint> endpoints, int limit)
    {
        foreach (var item in plan)
        {
            var endpoint = endpoints[item.Pack.Id];
            int budget = Math.Min(limit, endpoint.MaxReadBytes);
            for (int i = 0; i < item.Ranges.Length;)
            {
                int count = 1, bytes = item.Ranges[i].Length;
                if (endpoint.Batch != null)
                {
                    while (count < FetchPolicy.MaximumParts && i + count < item.Ranges.Length &&
                        item.Ranges[i + count].Length <= budget - bytes)
                    {
                        bytes += item.Ranges[i + count].Length;
                        count++;
                    }
                }
                yield return new(endpoint, item.Ranges, i, count);
                i += count;
            }
        }
    }
}

internal sealed class FetchWindow
{
    internal readonly Dictionary<ChunkObjectKey, List<ChunkSlice>> Occurrences = [];
    internal int OutputBytes { get; }

    internal FetchWindow(ReadOnlySpan<ChunkSlice> slices)
    {
        if (slices.Length > VerifiedPackSession.WindowRequests)
            throw new ArgumentOutOfRangeException(nameof(slices));
        int decoded = 0;
        foreach (var item in slices)
        {
            if (item.Key.HashSuite == null || item.Offset < 0 || item.Length <= 0 ||
                item.RawLength < item.Offset || item.Length > item.RawLength - item.Offset ||
                item.Target != OutputBytes || item.Length > VerifiedPackSession.WindowBytes - OutputBytes)
                throw new InvalidDataException("Invalid logical slice or output coverage.");
            if (!Occurrences.TryGetValue(item.Key, out var uses))
            {
                if (item.RawLength > VerifiedPackSession.WindowBytes - decoded)
                    throw new InvalidDataException("Complete frames exceed the decode window.");
                decoded += item.RawLength;
                Occurrences.Add(item.Key, uses = []);
            }
            else if (item.RawLength != uses[0].RawLength)
                throw new InvalidDataException("Inconsistent lengths for a repeated key.");
            uses.Add(item);
            OutputBytes += item.Length;
        }
    }

    private static long Requests(long length, int cap) => 1 + (length - 1) / cap;

    private static FetchRange[]? Cover(FetchCandidate source, HashSet<ChunkObjectKey> pending)
    {
        List<FetchRange> ranges = [];
        List<StoredFrame> current = [];
        long start = 0, end = 0;
        // Directory offsets and lengths were checked before selection. Expand
        // for authentication before merging so shared blocks are fetched once.
        foreach (var frame in source.Frames)
        {
            if (!pending.Contains(frame.Key)) continue;
            long left = frame.Offset, right = left + frame.StoredLength;
            if (source.Proof != null) (left, right) = source.Proof.Cover(left, right);
            // This pass reserves only required bytes. Charge positive
            // gaps after choosing coverage for every key in the window.
            if (current.Count != 0 && left > end)
            {
                ranges.Add(new(start, (int)(end - start), current.ToArray()));
                current.Clear();
            }
            if (current.Count == 0) start = left;
            end = Math.Max(end, right);
            if (end - start > FetchPolicy.MaximumFetch) return null;
            current.Add(frame);
        }
        if (current.Count != 0) ranges.Add(new(start, (int)(end - start), current.ToArray()));
        return ranges.ToArray();
    }

    // Price a possible join while scoring a candidate. Only the final
    // pass materializes joins, using the spare budget across all packs.
    private static long PriceRanges(FetchRange[] ranges, int price, int cap, ref int spare,
        List<FetchRange>? emit = null)
    {
        long cost = 0;
        for (int first = 0; first < ranges.Length;)
        {
            var start = ranges[first];
            int length = start.Length, frames = start.Frames.Length;
            int next = first + 1;
            while (next < ranges.Length)
            {
                var part = ranges[next];
                long gap = part.Offset - start.Offset - length;
                if (gap > price || gap > spare) break;
                int joined = length + (int)gap + part.Length;
                if (Requests(joined, cap) >= Requests(length, cap) + Requests(part.Length, cap)) break;
                spare -= (int)gap;
                length = joined;
                frames += part.Frames.Length;
                next++;
            }
            cost += length + (long)price * Requests(length, cap);
            if (emit != null)
            {
                if (next == first + 1) emit.Add(start);
                else
                {
                    var all = new StoredFrame[frames];
                    int index = 0;
                    for (int i = first; i < next; ++i)
                    {
                        ranges[i].Frames.CopyTo(all, index);
                        index += ranges[i].Frames.Length;
                    }
                    emit.Add(new(start.Offset, length, all));
                }
            }
            first = next;
        }
        return cost;
    }

    // A dynamic binding has no caller-supplied pack order. Each key's
    // first eligible hit can come from a different index layer. Visiting
    // one pack first does not grant it priority for the other keys.
    private List<(ChunkObjectKey Key, Hash256 Id)>? _hitOrder;

    internal void RememberHit(ChunkObjectKey key, Hash256 id) => (_hitOrder ??= []).Add((key, id));

    private FetchCandidate[] FirstHits(FetchCandidate[] candidates, HashSet<Hash256> excluded)
    {
        if (_hitOrder == null) return candidates;
        Dictionary<ChunkObjectKey, Hash256> selected = [];
        foreach (var hit in _hitOrder)
            if (!excluded.Contains(hit.Id)) selected.TryAdd(hit.Key, hit.Id);
        List<FetchCandidate> result = [];
        foreach (var candidate in candidates)
        {
            if (excluded.Contains(candidate.Pack.Id)) continue;
            var frames = candidate.Frames.FindAll(f => selected[f.Key] == candidate.Pack.Id);
            if (frames.Count != 0) result.Add(candidate with { Frames = frames });
        }
        return result.ToArray();
    }

    // Deterministic greedy cover. Ties use aligned transfer and extra-request
    // cost, then pack ID. Static primary order is supplied by the caller.
    internal PackFetchPlan[] Select(FetchCandidate[] candidates, FetchPolicy policy, HashSet<Hash256> excluded,
        CancellationToken ct)
    {
        if (policy.PrimaryOnly) candidates = FirstHits(candidates, excluded);
        var pending = Occurrences.Keys.ToHashSet();
        List<PackFetchPlan> plans = [];
        List<int>? caps = policy.GapBytes == 0 ? null : [];
        int remaining = FetchPolicy.MaximumFetch;
        while (pending.Count != 0)
        {
            ct.ThrowIfCancellationRequested();
            PackFetchPlan? best = null;
            bool overBudget = false;
            int most = 0, priority = -1;
            int chosenBytes = 0, chosenCap = 0;
            long cheapest = long.MaxValue;
            foreach (var candidate in candidates)
            {
                if (excluded.Contains(candidate.Pack.Id)) continue;
                int rank = policy.PreferLocal && !candidate.Remote ? 1 : 0;
                if (rank < priority) continue;
                int count = 0;
                foreach (var frame in candidate.Frames)
                    if (pending.Contains(frame.Key)) ++count;
                if (count == 0 || rank == priority && count < most) continue;
                int cap = Math.Min(policy.RequestBytes, candidate.MaxReadBytes);
                var ranges = Cover(candidate, pending);
                if (ranges == null)
                {
                    overBudget = true;
                    continue;
                }
                long bytes = 0;
                foreach (var range in ranges) bytes += range.Length;
                if (bytes > remaining)
                {
                    overBudget = true;
                    continue;
                }
                int spare = Math.Min(remaining - (int)bytes, policy.ExtraBytes);
                long cost = caps == null ? bytes : PriceRanges(ranges, policy.GapBytes, cap, ref spare);
                if (rank == priority && count == most && cost >= cheapest) continue;
                priority = rank;
                (most, cheapest, chosenBytes, chosenCap) = (count, cost, (int)bytes, cap);
                best = new(candidate.Pack, ranges);
                if (policy.PrimaryOnly) break;
            }
            if (best == null && overBudget) throw new InvalidDataException("Transfers exceed the window.");
            if (best == null) throw new KeyNotFoundException("No eligible location for a required chunk.");
            remaining -= chosenBytes;
            foreach (var range in best.Ranges)
                foreach (var frame in range.Frames)
                    pending.Remove(frame.Key);
            plans.Add(best);
            caps?.Add(chosenCap);
        }

        // A transport policy may spend spare bytes to save requests. It
        // cannot consume capacity needed by a later pack, proof or frame.
        remaining = Math.Min(remaining, policy.ExtraBytes);
        if (caps != null && remaining != 0)
        {
            for (int i = 0; i < plans.Count && remaining != 0; i++)
            {
                var ranges = plans[i].Ranges;
                if (ranges.Length < 2) continue;
                List<FetchRange> joined = [];
                PriceRanges(ranges, policy.GapBytes, caps[i], ref remaining, joined);
                if (joined.Count != ranges.Length) plans[i] = new(plans[i].Pack, joined.ToArray());
            }
        }
        return plans.ToArray();
    }
}
