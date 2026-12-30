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
        var ids = new HashSet<PackId>();
        var lengths = new Dictionary<ChunkObjectKey, int>();
        var packs = new List<PackDescriptor>();
        var locations = new List<RebuiltLocation>();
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
                MaxFrames = Math.Min(limits.MaxFrames, budget.MaxLocations - locations.Count),
                MaxPhysicalBytes = Math.Min(limits.MaxPhysicalBytes, budget.MaxPhysicalBytes - physical),
                MaxIndexBytes = (int)Math.Min(limits.MaxIndexBytes, budget.MaxIndexBytes - index),
                MaxDecodedBytes = Math.Min(limits.MaxDecodedBytes, budget.MaxDecodedBytes - decoded)
            };
            using var source = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read,
                bufferSize: 1, FileOptions.Asynchronous | FileOptions.RandomAccess);
            var verified = await PackReader.VerifyAsync(source, remaining, ct: ct).ConfigureAwait(false);
            var descriptor = verified.Descriptor;
            if (!ids.Add(descriptor.PackId))
            {
                throw new InvalidDataException("PackId is repeated in the candidate set.");
            }
            packs.Add(descriptor);
            physical += descriptor.PhysicalBytes;
            index += (long)descriptor.FrameCount * PackLayout.IndexStride;
            decoded += verified.Index.DecodedBytes;
            for (int i = 0; i < descriptor.FrameCount; ++i)
            {
                ct.ThrowIfCancellationRequested();
                var frame = verified.Index.At(i);
                if (!lengths.TryAdd(frame.Key, frame.RawLength) && lengths[frame.Key] != frame.RawLength)
                {
                    throw new InvalidDataException("Logical key has conflicting raw lengths.");
                }
                locations.Add(new(descriptor.PackId, frame));
            }
        }

        // Stable enumeration only. No preferred location, no implicit adoption.
        packs.Sort(static (a, b) => CompareIds(a.PackId, b.PackId));
        locations.Sort(static (a, b) => a.PackId == b.PackId
            ? a.Frame.Ordinal.CompareTo(b.Frame.Ordinal) : CompareIds(a.PackId, b.PackId));
        ct.ThrowIfCancellationRequested();
        return new(packs.AsReadOnly(), locations.AsReadOnly(), physical, index, decoded);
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
