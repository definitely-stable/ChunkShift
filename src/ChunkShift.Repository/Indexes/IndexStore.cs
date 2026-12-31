using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Indexes;

internal enum IndexInstallPoint { Staged, Installed }

internal readonly record struct IndexCoverage(int Packs, long Locations, long SegmentsOpened,
    long BytesOpened, int Runs, long SpillBytesWritten, long PeakTemporaryBytes);

/// <summary>
/// Private local store for derived artifacts. Paths come only from typed digests.
/// The optional local head selects a tested index generation, never a repository root.
/// </summary>
internal sealed class IndexStore
{
    private static readonly Lock HeadGate = new();
    private const string Head = "index.head";
    private readonly Action<string, IndexInstallPoint>? _checkpoint;
    internal string DirectoryPath { get; }
    internal IndexLimits Limits { get; }

    internal IndexStore(string directory, IndexLimits? limits = null,
        Action<string, IndexInstallPoint>? checkpoint = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(directory);
        Limits = limits ?? new IndexLimits();
        Limits.Validate();
        _checkpoint = checkpoint;
        DirectoryPath = Directory.CreateDirectory(directory).FullName;
    }

    internal string PathOf(SegmentId id) => Path.Combine(DirectoryPath, id.Value.ToHexLower() + ".gix");
    internal string PathOf(CatalogId id) => Path.Combine(DirectoryPath, id.Value.ToHexLower() + ".gic");

    internal FileStream OpenImage(SegmentId id) => Read(PathOf(id));

    internal IndexSegment OpenSegment(SegmentDescriptor expected, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        using var file = OpenImage(expected.Id);
        return IndexSegment.OpenPinned(file, expected, Limits, ct);
    }

    internal void LoadSegment(IndexSegment.Window window, SegmentDescriptor expected, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        using var file = OpenImage(expected.Id);
        window.Load(file, expected, Limits, ct);
    }

    internal IndexCatalog OpenCatalog(CatalogId id, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        using var file = Read(PathOf(id));
        return IndexCatalog.Open(file, id, Limits, ct);
    }

    private static FileStream Read(string path) => new(path, FileMode.Open, FileAccess.Read,
        FileShare.Read | FileShare.Delete, 1, FileOptions.SequentialScan);

    internal bool Put(IndexSegment segment, CancellationToken ct = default)
    {
        var d = segment.Descriptor;
        Limits.CheckSegment(d.Keys, d.Extras, d.Packs);
        string path = PathOf(d.Id);
        if (!File.Exists(path) && Install(path, segment.WriteTo, false, ct)) return true;
        _ = OpenSegment(d, ct);
        return false;
    }

    internal void Put(IndexCatalog catalog, CancellationToken ct = default)
    {
        if (catalog.Entries.Length > Limits.MaxSegments)
            throw new IndexLimitException("Catalog exceeds store segment limit.");
        if (!Install(PathOf(catalog.Id), catalog.WriteTo, false, ct)) _ = OpenCatalog(catalog.Id, ct);
    }

    // Create exclusively in the destination directory. Never delete or
    // overwrite an immutable winner, even if its contents are corrupt.
    private bool Install(string path, Action<Stream> write, bool replace, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        string stage = Path.Combine(DirectoryPath, $"{Guid.NewGuid():N}.tmp");
        bool staged = false;
        try
        {
            using (var file = new FileStream(stage, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                staged = true;
                write(file);
                LocalObjectFile.Flush(file);
            }
            _checkpoint?.Invoke(path, IndexInstallPoint.Staged);
            ct.ThrowIfCancellationRequested();
            if (replace) LocalObjectFile.Replace(stage, path);
            else if (!LocalObjectFile.Install(stage, path)) return false;
            staged = false;
            _checkpoint?.Invoke(path, IndexInstallPoint.Installed);
            return true;
        }
        finally
        {
            if (staged) File.Delete(stage);
        }
    }

    internal CatalogId? HeadId()
    {
        FileStream file;
        try
        {
            file = Read(Path.Combine(DirectoryPath, Head));
        }
        catch (FileNotFoundException)
        {
            return null;
        }
        using (file)
        {
            Span<byte> data = stackalloc byte[72];
            if (file.Length != data.Length) throw new InvalidDataException("Invalid index head size.");
            file.ReadExactly(data);
            if (!data[..8].SequenceEqual("CSIHED01"u8)) throw new InvalidDataException("Invalid index head.");
            IndexWire.CheckDigest(data, IndexWire.Hash(data[40..]));
            return new(IndexWire.Hash(data[8..]));
        }
    }

    // This conditional ref is for cooperating local writers on a private
    // filesystem. False means busy or stale. Re-read before retrying.
    // It makes no power-loss, remote CAS or retention claim.
    internal bool TryAdvance(CatalogId candidate, CancellationToken ct = default)
    {
        var next = OpenCatalog(candidate, ct);
        if (HeadId() != next.Parent) return false;
        Validate(next, ct);
        byte[] head = new byte[72];
        "CSIHED01"u8.CopyTo(head);
        next.Id.Value.CopyTo(head.AsSpan(8));
        IndexWire.Seal(head);
        lock (HeadGate)
        {
            ct.ThrowIfCancellationRequested();
            using var guard = TryLockHead();
            if (guard is null || HeadId() != next.Parent) return false;
            return Install(Path.Combine(DirectoryPath, Head), s => s.Write(head), true, ct);
        }
    }

    private FileStream? TryLockHead()
    {
        try
        {
            return new FileStream(Path.Combine(DirectoryPath, "index.lock"),
                FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        }
        // Only sharing violations at lock acquisition are contention. Never
        // mask errors from writing, flushing or replacing the actual head.
        catch (IOException e) when (OperatingSystem.IsWindows() ? e.HResult == unchecked((int)0x80070020)
            : OperatingSystem.IsLinux() ? e.HResult == 11 : OperatingSystem.IsMacOS() && e.HResult == 35)
        {
            return null;
        }
    }

    internal static readonly IComparer<RebuiltLocation> PhysicalOrder = Comparer<RebuiltLocation>.Create(
        static (x, y) =>
        {
            int byPack = IndexOrder.Compare(x.PackId.Value, y.PackId.Value);
            return byPack != 0 ? byPack : x.Frame.Ordinal.CompareTo(y.Frame.Ordinal);
        });

    // A full pass at admission, never an implicit scan during a point lookup.
    // Key ranges can divide a pack at arbitrary ordinals. Check adjacency
    // across those ranges too. Defer only out-of-order frames to bounded sort.
    internal IndexCoverage Validate(IndexCatalog catalog, CancellationToken ct = default) =>
        Validate(catalog, null, ct);

    internal IndexCoverage Validate(IndexCatalog catalog, Action<PackDescriptor>? checkMembership, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        return ValidateView(new GlobalIndex(this, catalog), checkMembership, ct);
    }

    internal IndexCoverage ValidateSections(IndexCatalog catalog, Func<int, Stream> openImage,
        CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        return ValidateView(new GlobalIndex(Limits, catalog, openImage), null, ct);
    }

    private IndexCoverage ValidateView(GlobalIndex view, Action<PackDescriptor>? checkMembership, CancellationToken ct)
    {
        var catalog = view.Catalog;
        var coverage = new Dictionary<PackId, Coverage>();
        long physical = 0, decoded = 0, frames = 0, actual = 0;
        LocationSort? pending = null;
        try
        {
            view.VisitAll(item =>
            {
                var pack = item.Pack;
                if (!coverage.TryGetValue(pack.PackId, out var seen))
                {
                    if (coverage.Count >= Limits.MaxPacks || pack.PhysicalBytes > Limits.MaxPhysicalBytes - physical ||
                        pack.FrameCount > Limits.MaxLocations - frames)
                        throw new IndexLimitException("Pack coverage exceeds validation limits.");
                    checkMembership?.Invoke(pack);
                    physical += pack.PhysicalBytes;
                    frames += pack.FrameCount;
                    if (frames > catalog.Locations) throw new InvalidDataException("Incomplete pack coverage.");
                    coverage.Add(pack.PackId, seen = new Coverage(pack));
                }
                if (seen.Descriptor != pack)
                    throw new InvalidDataException("Conflicting pack identity across ranges.");
                if (item.Frame.RawLength > Limits.MaxDecodedBytes - decoded)
                    throw new IndexLimitException("Decoded length budget exceeded.");
                if (item.Frame.Ordinal > seen.Next)
                {
                    pending ??= new LocationSort(Limits, ct, PhysicalOrder);
                    pending.Add(new(pack.PackId, item.Frame));
                }
                else seen.Accept(item.Frame, Limits.Pack.MaxDecodedBytes);
                ++actual;
                decoded += item.Frame.RawLength;
            }, ct);
            if (actual != frames) throw new InvalidDataException("Catalog omits or repeats pack frames.");
            pending?.Finish(row => coverage[row.PackId].Accept(row.Frame, Limits.Pack.MaxDecodedBytes));
            foreach (var seen in coverage.Values)
            {
                ct.ThrowIfCancellationRequested();
                seen.CheckComplete();
            }
            return new(coverage.Count, actual, view.SegmentsOpened, view.BytesOpened, pending?.RunsWritten ?? 0,
                pending?.BytesWritten ?? 0, pending?.PeakBytes ?? 0);
        }
        finally
        {
            pending?.Dispose();
        }
    }

    private sealed class Coverage(PackDescriptor pack)
    {
        internal PackDescriptor Descriptor => pack;
        internal int Next { get; private set; }
        private long _position = PackLayout.HeaderBytes;
        private long _decoded;

        internal void Accept(PackLocation frame, long limit)
        {
            if (frame.Ordinal != Next || frame.Offset != _position)
                throw new InvalidDataException("Missing, repeated or non-contiguous frame across ranges.");
            if (frame.RawLength > limit - _decoded)
                throw new IndexLimitException("Decoded pack length exceeds the limit.");
            ++Next;
            _position = checked(_position + frame.StoredLength);
            _decoded += frame.RawLength;
        }

        internal void CheckComplete()
        {
            if (Next != pack.FrameCount ||
                _position != pack.PhysicalBytes - PackLayout.TailBytes - (long)PackLayout.IndexStride * pack.FrameCount)
                throw new InvalidDataException("Catalog coverage differs from descriptor.");
        }
    }
}
