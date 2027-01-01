using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Indexes.IndexWire;

namespace ChunkShift.Repository.Catalogs;

internal readonly record struct RootId(Hash256 Value);
internal readonly record struct ManifestDescriptor(HashSuiteId Suite, ManifestId Id, Hash256 Digest, long Bytes);

internal sealed record RepositoryLimits
{
    internal IndexLimits Index { get; init; } = new();
    internal int MaxRootBytes { get; init; } = 32 << 20;
    internal int MaxAdmissionMapBytes { get; init; } = 16 << 20;
    internal int MaxManifests { get; init; } = 65_536;
    internal long MaxManifestBytes { get; init; } = 1L << 30;
    internal long MaxTotalManifestBytes { get; init; } = 256L << 30;
    // Lifetime charge of one opt-in writer, including superseded attempts.
    internal long MaxManagedIngestBytes { get; init; } = 32L << 30;
    internal int MaxHistory { get; init; } = 4096;

    internal void Validate()
    {
        ArgumentNullException.ThrowIfNull(Index);
        Index.Validate();
        if (MaxRootBytes < Header + Footer || MaxRootBytes > Array.MaxLength || MaxAdmissionMapBytes < 0 || MaxManifests < 0 ||
            MaxManifestBytes < 0 || MaxTotalManifestBytes < 0 || MaxManagedIngestBytes < 0 || MaxHistory < 1)
            throw new ArgumentException("Invalid repository resource limits.");
    }

    internal void CheckTotals(long physical, long locations, PackDescriptor next)
    {
        if (next.PhysicalBytes > Index.MaxPhysicalBytes - physical ||
            next.FrameCount > Index.MaxLocations - locations)
            throw new IndexLimitException("Retained packs exceed the repository budget.");
    }

    internal int Size(int packs, int manifests)
    {
        long bytes = Header + Footer + 80L * packs + 76L * manifests;
        if (packs < 0 || packs > Index.MaxPacks || manifests < 0 || manifests > MaxManifests ||
            bytes > MaxRootBytes)
            throw new IndexLimitException("Repository membership exceeds its budget.");
        return (int)bytes;
    }
}

/// <summary>Retained objects, independent of all derived index bytes. Canonical and immutable.</summary>
internal sealed class RepositoryRoot
{
    private static ReadOnlySpan<byte> Magic => "CSROOT01"u8;
    private readonly byte[] _image;
    internal RootId Id { get; }
    internal IReadOnlyList<PackDescriptor> Packs { get; }
    internal IReadOnlyList<ManifestDescriptor> Manifests { get; }
    internal long Locations { get; }
    internal long PhysicalBytes { get; }

    private RepositoryRoot(byte[] image, RepositoryLimits limits, CancellationToken ct)
    {
        _image = image;
        Id = new(Hash(image.AsSpan(^Footer)));
        var packs = new PackDescriptor[Count(image.AsSpan(16))];
        var manifests = new ManifestDescriptor[Count(image.AsSpan(20))];
        int offset = Header;
        long metadata = 0;
        for (int i = 0; i < packs.Length; ++i, offset += 80)
        {
            ct.ThrowIfCancellationRequested();
            var row = image.AsSpan(offset, 80);
            var pack = Pack(row[4..], ReadSuite(row));
            limits.Index.CheckPack(pack);
            if (i != 0 && IndexOrder.Compare(packs[i - 1].PackId.Value, pack.PackId.Value) >= 0)
                throw new InvalidDataException("Repeated or unordered PackId in root.");
            limits.CheckTotals(PhysicalBytes, Locations, pack);
            PhysicalBytes += pack.PhysicalBytes;
            Locations += pack.FrameCount;
            packs[i] = pack;
        }
        for (int i = 0; i < manifests.Length; ++i, offset += 76)
        {
            ct.ThrowIfCancellationRequested();
            var row = image.AsSpan(offset, 76);
            var entry = new ManifestDescriptor(ReadSuite(row), new(Hash(row[4..])), Hash(row[36..]), Position(row[68..]));
            if (entry.Bytes == 0 || i != 0 && Compare(manifests[i - 1], entry) >= 0)
                throw new InvalidDataException("Invalid or unordered manifest in root.");
            if (entry.Bytes > limits.MaxManifestBytes || entry.Bytes > limits.MaxTotalManifestBytes - metadata)
                throw new IndexLimitException("Manifest bytes exceed the repository budget.");
            metadata += entry.Bytes;
            manifests[i] = entry;
        }
        Packs = Array.AsReadOnly(packs);
        Manifests = Array.AsReadOnly(manifests);
    }

    private static HashSuiteId ReadSuite(ReadOnlySpan<byte> row)
    {
        if (ReadUInt16LittleEndian(row[2..]) != 0)
            throw new InvalidDataException("Nonzero reserved membership field.");
        return Suite(ReadUInt16LittleEndian(row));
    }

    internal static int Compare(ManifestDescriptor x, ManifestDescriptor y)
    {
        int suite = PackLayout.SuiteCode(x.Suite).CompareTo(PackLayout.SuiteCode(y.Suite));
        return suite != 0 ? suite : IndexOrder.Compare(x.Id.Value, y.Id.Value);
    }

    internal PackDescriptor? Find(PackId id)
    {
        int low = 0, high = Packs.Count;
        while (low < high)
        {
            int middle = low + (high - low) / 2;
            var pack = Packs[middle];
            int order = IndexOrder.Compare(pack.PackId.Value, id.Value);
            if (order == 0) return pack;
            if (order < 0) low = middle + 1;
            else high = middle;
        }
        return null;
    }

    internal static RepositoryRoot Create(IReadOnlyCollection<PackDescriptor> packs,
        IReadOnlyCollection<ManifestDescriptor> manifests, RepositoryLimits limits, CancellationToken ct,
        IReadOnlyList<PackDescriptor>? retained = null)
    {
        ct.ThrowIfCancellationRequested();
        retained ??= [];
        int total = checked(retained.Count + packs.Count);
        byte[] image = new byte[limits.Size(total, manifests.Count)];
        Prefix(image, Magic);
        WriteInt32LittleEndian(image.AsSpan(16), total);
        WriteInt32LittleEndian(image.AsSpan(20), manifests.Count);
        // Merge already ordered inputs directly into the canonical image.
        // Construction rechecks the combined strict ordering and budgets.
        int next = Header, old = 0;
        foreach (var pack in packs)
        {
            while (old < retained.Count && IndexOrder.Compare(retained[old].PackId.Value, pack.PackId.Value) < 0)
                WritePack(retained[old++]);
            WritePack(pack);
        }
        while (old < retained.Count) WritePack(retained[old++]);

        void WritePack(PackDescriptor pack)
        {
            ct.ThrowIfCancellationRequested();
            var row = image.AsSpan(next, 80);
            WriteUInt16LittleEndian(row, PackLayout.SuiteCode(pack.HashSuite));
            PackRow(row[4..], pack);
            next += 80;
        }
        foreach (var entry in manifests)
        {
            ct.ThrowIfCancellationRequested();
            var row = image.AsSpan(next, 76);
            WriteUInt16LittleEndian(row, PackLayout.SuiteCode(entry.Suite));
            entry.Id.Value.CopyTo(row[4..]);
            entry.Digest.CopyTo(row[36..]);
            WriteUInt64LittleEndian(row[68..], checked((ulong)entry.Bytes));
            next += 76;
        }
        Seal(image);
        return new(image, limits, ct);
    }

    internal static RepositoryRoot Open(Stream file, RootId id, RepositoryLimits limits, CancellationToken ct)
    {
        Span<byte> header = stackalloc byte[Header];
        ReadHeader(file, header, limits.MaxRootBytes, ct);
        CheckHeader(header, Magic);
        if (ReadUInt32LittleEndian(header[12..]) != 0 || header[24..].ContainsAnyExcept((byte)0))
            throw new InvalidDataException("Nonzero reserved root fields.");
        int length = limits.Size(Count(header[16..]), Count(header[20..]));
        var image = ReadBody(file, header, length, id.Value, null, ct);
        return new(image, limits, ct);
    }

    internal void WriteTo(Stream output) => output.Write(_image);
}
