namespace ChunkShift.Repository.Packs;

/// <summary>Whole operation limits, additional to each pack's local limits.</summary>
internal sealed record PackSetLimits
{
    internal int MaxPacks { get; init; } = 1024;
    internal int MaxLocations { get; init; } = 1_000_000;
    internal long MaxPhysicalBytes { get; init; } = 16L << 30;
    internal long MaxIndexBytes { get; init; } = 128L << 20;
    internal long MaxDecodedBytes { get; init; } = 32L << 30;

    internal void Validate()
    {
        if (MaxPacks < 0 || MaxPacks > Array.MaxLength || MaxLocations < 0 || MaxLocations > Array.MaxLength ||
            MaxPhysicalBytes < 0 || MaxIndexBytes < 0 || MaxDecodedBytes < 0)
        {
            throw new ArgumentException("Invalid aggregate pack limits.");
        }
    }
}

internal readonly record struct RebuiltLocation(PackId PackId, PackLocation Frame);

internal sealed record PackRebuild(IReadOnlyList<PackDescriptor> Packs, IReadOnlyList<RebuiltLocation> Locations,
    long PhysicalBytes, long IndexBytes, long DecodedBytes);

/// <summary>Verify an explicit candidate set. Never infer active membership from a listing.</summary>
internal static class PackRebuilder
{
    internal static async Task<PackRebuild> RebuildAsync(IEnumerable<string> paths, PackLimits limits,
        PackSetLimits budget, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(paths);
        limits.Validate();
        budget.Validate();
        ct.ThrowIfCancellationRequested();
        var framesByPack = new Dictionary<PackId, PackLocation[]>();
        var lengths = new Dictionary<ChunkObjectKey, int>();
        var packs = new List<PackDescriptor>();
        int locationCount = 0;
        long physical = 0, index = 0, decoded = 0;
        foreach (string path in paths)
        {
            ct.ThrowIfCancellationRequested();
            if (packs.Count >= budget.MaxPacks)
            {
                throw new PackLimitException("Too many candidate packs.");
            }
            if (!string.Equals(Path.GetExtension(path), ".pack", StringComparison.Ordinal))
            {
                throw new ArgumentException("Select only finalized .pack candidates.", nameof(paths));
            }
            var remaining = limits with
            {
                MaxFrames = Math.Min(limits.MaxFrames, budget.MaxLocations - locationCount),
                MaxPhysicalBytes = Math.Min(limits.MaxPhysicalBytes, budget.MaxPhysicalBytes - physical),
                MaxIndexBytes = (int)Math.Min(limits.MaxIndexBytes, budget.MaxIndexBytes - index),
                MaxDecodedBytes = Math.Min(limits.MaxDecodedBytes, budget.MaxDecodedBytes - decoded)
            };
            using var source = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read,
                bufferSize: 1, FileOptions.Asynchronous | FileOptions.RandomAccess);
            var verified = await PackVerification.VerifyForRebuildAsync(source, remaining, ct).ConfigureAwait(false);
            var descriptor = verified.Descriptor;
            var frames = new PackLocation[descriptor.FrameCount];
            if (!framesByPack.TryAdd(descriptor.PackId, frames))
            {
                throw new InvalidDataException("PackId is repeated in the candidate set.");
            }
            packs.Add(descriptor);
            locationCount += descriptor.FrameCount;
            physical += descriptor.PhysicalBytes;
            index += (long)descriptor.FrameCount * PackLayout.IndexStride;
            decoded += verified.Index.DecodedBytes;
            // Keys are unique within each verified pack. This many slots
            // are needed even if every key also occurs in other packs.
            lengths.EnsureCapacity(descriptor.FrameCount);
            for (int i = 0; i < frames.Length; ++i)
            {
                ct.ThrowIfCancellationRequested();
                var frame = verified.Index.At(i);
                if (!lengths.TryAdd(frame.Key, frame.RawLength) && lengths[frame.Key] != frame.RawLength)
                {
                    throw new InvalidDataException("Logical key has conflicting raw lengths.");
                }
                frames[i] = frame;
            }
        }

        // Each group is already in ordinal order. Sort only the descriptors,
        // then emit every copy once, without selecting a preferred location.
        ct.ThrowIfCancellationRequested();
        packs.Sort(static (a, b) => CompareIds(a.PackId, b.PackId));
        ct.ThrowIfCancellationRequested();
        var locations = new RebuiltLocation[locationCount];
        int next = 0;
        foreach (var pack in packs)
        {
            foreach (var frame in framesByPack[pack.PackId])
            {
                ct.ThrowIfCancellationRequested();
                locations[next++] = new(pack.PackId, frame);
            }
        }
        ct.ThrowIfCancellationRequested();
        return new(packs.AsReadOnly(), Array.AsReadOnly(locations), physical, index, decoded);
    }

    private static int CompareIds(PackId a, PackId b)
    {
        Span<byte> left = stackalloc byte[32];
        Span<byte> right = stackalloc byte[32];
        a.Value.CopyTo(left);
        b.Value.CopyTo(right);
        return left.SequenceCompareTo(right);
    }
}
