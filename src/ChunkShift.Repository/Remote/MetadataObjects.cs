using System.Buffers;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;

namespace ChunkShift.Repository.Remote;

// One private cache directory, one exclusive owner and one admission lane.
// Readers can release pins concurrently. Only the admission lane evicts files.
internal sealed class MetadataObjects : IDisposable
{
    internal sealed class Entry(string path, long bytes)
    {
        internal readonly string Path = path;
        internal readonly long Bytes = bytes;
        internal int Pins;
    }

    private const string Guard = ".chunkshift-metadata-v1";
    private const string Pending = "download.tmp";
    internal const string LocalRef = "pinned";
    private const string TemporaryRef = "ref-" + LocalRef + ".head";
    private readonly Dictionary<string, LinkedListNode<Entry>> _objects = new(StringComparer.Ordinal);
    private readonly LinkedList<Entry> _recent = [];
    private readonly FileStream _owner;
    private readonly long _limit;
    private readonly int _files;
    private long _bytes;
    internal string DirectoryPath { get; }
    internal string RefPath => Path.Combine(DirectoryPath, TemporaryRef);
    private string Stage => Path.Combine(DirectoryPath, Pending);

    internal MetadataObjects(string directory, long maxBytes, int maxFiles)
    {
        ArgumentOutOfRangeException.ThrowIfLessThanOrEqual(maxBytes, MetadataHttpSource.RefBytes);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(maxBytes, 1L << 30);
        ArgumentOutOfRangeException.ThrowIfLessThan(maxFiles, 1);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(maxFiles, 16_384);
        _limit = maxBytes - MetadataHttpSource.RefBytes;
        _files = maxFiles;
        DirectoryPath = NativeDirectoryBarrier.ValidatePath(directory);
        RequireOrdinaryDirectoryAncestry(DirectoryPath);

        string marker = Path.Combine(DirectoryPath, Guard);
        bool initialize = !Directory.EnumerateFileSystemEntries(DirectoryPath).Any();
        if (!initialize) RequireKind(marker, false);
        _owner = new FileStream(marker, initialize ? FileMode.CreateNew : FileMode.Open,
            FileAccess.ReadWrite, FileShare.None);
        try
        {
            if (_owner.Length != 0) throw new InvalidDataException("Unexpected cache owner file.");
            Inventory();
            // The former owner died before cleanup. Neither file grants a pin.
            File.Delete(Stage);
            File.Delete(RefPath);
            EvictTo(_files, _limit);
        }
        catch
        {
            _owner.Dispose();
            throw;
        }
    }

    public void Dispose() => _owner.Dispose();

    // Stable, ordinary directories only. A link in an ancestor can alias
    // the cache even when the final directory itself is not a reparse point.
    internal static void RequireOrdinaryDirectoryAncestry(string directory)
    {
        for (string? path = directory; path != null; path = Path.GetDirectoryName(path))
            RequireKind(path, true);
    }

    private static void RequireKind(string path, bool directory)
    {
        var attributes = File.GetAttributes(path);
        if ((attributes & (FileAttributes.ReparsePoint | FileAttributes.Device)) != 0 ||
            attributes.HasFlag(FileAttributes.Directory) != directory)
            throw new InvalidDataException("Expected private, ordinary metadata paths.");
    }

    private static readonly SearchValues<char> Digits = SearchValues.Create("0123456789abcdef");
    private static bool IsHash(ReadOnlySpan<char> name) => name.Length == 64 && !name.ContainsAnyExcept(Digits);

    private void Inventory()
    {
        var spaces = new List<string>();
        foreach (var path in Directory.EnumerateFileSystemEntries(DirectoryPath))
        {
            string name = Path.GetFileName(path);
            if (name is Guard or Pending or TemporaryRef)
            {
                RequireKind(path, false);
                continue;
            }
            if (name.StartsWith("idx-", StringComparison.Ordinal) && IsHash(name.AsSpan(4)))
            {
                if (spaces.Count == 16_385) throw new IndexLimitException("Excessive metadata directories.");
                RequireKind(path, true);
                foreach (var child in Directory.EnumerateFileSystemEntries(path))
                    Discover(child, true);
                spaces.Add(path);
            }
            else Discover(path, false);
        }

        foreach (var space in spaces) PruneEmpty(space);

        void Discover(string path, bool index)
        {
            if (_objects.Count >= 16_384) throw new IndexLimitException("Excessive metadata files.");
            string suffix = Path.GetExtension(path);
            if (!IsHash(Path.GetFileNameWithoutExtension(path)) ||
                (index ? suffix is not (".gic" or ".gix") : suffix is not (".gen" or ".root" or ".csm")))
                throw new InvalidDataException("Unexpected file in private metadata cache.");
            RequireKind(path, false);
            Register(path, new FileInfo(path).Length);
        }
    }

    // Insert at the tail on successful validation. A recovered entry has
    // storage cost but must pass the same parser as a fresh download.
    private LinkedListNode<Entry> Register(string path, long length)
    {
        long next = checked(_bytes + length);
        var node = _recent.AddLast(new Entry(path, length));
        _objects.Add(path, node);
        _bytes = next;
        return node;
    }

    private static void PruneEmpty(string path)
    {
        if (!Directory.EnumerateFileSystemEntries(path).Any()) Directory.Delete(path);
    }

    internal void Clear() => EvictTo(0, 0);

    private void EvictTo(int files, long bytes)
    {
        var candidate = _recent.First;
        while (_bytes > bytes || _objects.Count > files)
        {
            while (candidate != null && Volatile.Read(ref candidate.Value.Pins) != 0)
                candidate = candidate.Next;
            if (candidate == null)
                throw new IndexLimitException("Pinned metadata exceeds available cache space.");
            var item = candidate.Value;
            var next = candidate.Next;
            File.Delete(item.Path);
            _objects.Remove(item.Path);
            _recent.Remove(candidate);
            _bytes -= item.Bytes;
            string parent = Path.GetDirectoryName(item.Path)!;
            if (parent != DirectoryPath) PruneEmpty(parent);
            candidate = next;
        }
    }

    internal sealed class Admission(MetadataObjects disk, MetadataHttpSource source)
    {
        private readonly List<Entry> _pins = [];
        internal int Hits { get; private set; }
        internal int Downloads { get; private set; }
        internal long DownloadedBytes { get; private set; }

        internal void Release()
        {
            foreach (var item in _pins) Interlocked.Decrement(ref item.Pins);
            _pins.Clear();
        }

        internal async Task<T> GetAsync<T>(string path, long maximum, long? exact,
            Func<Stream, CancellationToken, ValueTask<T>> parse, CancellationToken ct)
        {
            ct.ThrowIfCancellationRequested();
            T result;
            if (disk._objects.TryGetValue(path, out var node))
            {
                if (!File.Exists(path)) throw new InvalidDataException("A cached metadata file disappeared.");
                RequireKind(path, false);
                using var input = PublicationFiles.Read(path);
                long length = node.Value.Bytes;
                if (input.Length != length || exact != null && exact != length)
                    throw new InvalidDataException("Cached metadata extent changed.");
                if (length > maximum) throw new IndexLimitException("Metadata object exceeds the read limit.");
                result = await parse(input, ct).ConfigureAwait(false);
                disk._recent.Remove(node);
                disk._recent.AddLast(node);
                ++Hits;
            }
            else
            {
                long reserved = 0;
                bool owned = false;
                string relative = Path.GetRelativePath(disk.DirectoryPath, path).Replace('\\', '/');
                try
                {
                    if (exact > disk._limit) throw new IndexLimitException("Metadata object exceeds cache quota.");
                    await source.GetAsync(relative, Math.Min(maximum, disk._limit), exact, null, false, length =>
                    {
                        disk.EvictTo(disk._files - 1, disk._limit - length);
                        reserved = length;
                        var output = PublicationFiles.Create(disk.Stage);
                        owned = true;
                        return output;
                    }, ct).ConfigureAwait(false);

                    using (var input = PublicationFiles.Read(disk.Stage))
                    {
                        if (input.Length != reserved) throw new InvalidDataException("Incomplete metadata.");
                        result = await parse(input, ct).ConfigureAwait(false);
                    }
                    ct.ThrowIfCancellationRequested();
                    Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                    File.Move(disk.Stage, path);
                    owned = false;
                    node = disk.Register(path, reserved);
                    ++Downloads;
                    DownloadedBytes += reserved;
                }
                finally
                {
                    if (owned) File.Delete(disk.Stage);
                }
            }

            _pins.Add(node.Value);
            Interlocked.Increment(ref node.Value.Pins);
            return result;
        }
    }
}
