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

internal sealed record FetchPolicy(int Parallelism = 2, int GapBytes = 0, int RequestBytes = 4 << 20,
    bool PrimaryOnly = false, bool RequireProof = false, int Alternates = 0, TimeSpan? NoProgress = null)
{
    internal const int MaximumSources = 64;
    internal const int MaximumCandidates = 4096;
    internal const int MaximumFetch = 16 << 20;
    internal TimeSpan Watchdog => NoProgress ?? TimeSpan.FromMinutes(1);

    internal void Validate()
    {
        if (Parallelism is < 1 or > 8 || GapBytes is < 0 or > 1 << 20 ||
            RequestBytes is < 16 << 10 or > 4 << 20 || Alternates is < 0 or > 2 ||
            Watchdog.TotalMilliseconds is < 1 or > uint.MaxValue - 1)
            throw new ArgumentOutOfRangeException(nameof(FetchPolicy));
    }
}

// Only validated metadata enters the execution plan. There are no URLs, file
// handles or HTTP fields here. Byte ranges are disjoint within each pack.
internal sealed record FetchRange(long Offset, int Length, StoredFrame[] Frames);
internal sealed record PackFetchPlan(RangePack Pack, FetchRange[] Ranges);
internal sealed record FetchCandidate(RangePack Pack, RangeOutboard? Proof, List<StoredFrame> Frames);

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

    private static FetchRange[]? Merge(FetchCandidate source, HashSet<ChunkObjectKey> pending, int gap)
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
            if (current.Count != 0 && left - end > gap)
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

    // Deterministic greedy cover. Ties use aligned transfer and extra-request
    // cost, then pack ID. Primary-only uses the caller's explicit source order.
    internal PackFetchPlan[] Select(FetchCandidate[] candidates, FetchPolicy policy, HashSet<Hash256> excluded,
        CancellationToken ct)
    {
        var pending = Occurrences.Keys.ToHashSet();
        List<PackFetchPlan> plans = [];
        long remaining = FetchPolicy.MaximumFetch;
        while (pending.Count != 0)
        {
            ct.ThrowIfCancellationRequested();
            PackFetchPlan? best = null;
            bool overBudget = false;
            int most = 0;
            long cheapest = long.MaxValue, chosenBytes = 0;
            foreach (var candidate in candidates)
            {
                if (excluded.Contains(candidate.Pack.Id)) continue;
                int count = 0;
                foreach (var frame in candidate.Frames)
                    if (pending.Contains(frame.Key)) ++count;
                if (count == 0 || count < most) continue;
                var ranges = Merge(candidate, pending, policy.GapBytes);
                if (ranges == null)
                {
                    overBudget = true;
                    continue;
                }
                long bytes = 0, cost = 0;
                foreach (var range in ranges)
                {
                    bytes += range.Length;
                    cost += range.Length + (long)policy.GapBytes * (1 + (range.Length - 1) / policy.RequestBytes);
                }
                if (bytes > remaining)
                {
                    overBudget = true;
                    continue;
                }
                if (count == most && cost >= cheapest) continue;
                (most, cheapest, chosenBytes) = (count, cost, bytes);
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
        }
        return plans.ToArray();
    }
}
