using System.Security.Cryptography;
using ChunkShift.Primitives;
using Microsoft.Win32.SafeHandles;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Indexes.IndexWire;

namespace ChunkShift.Repository.Indexes.Experimental;

internal readonly record struct SectionId(Hash256 Value);

/// <summary>
/// #145 E2 experiment only. A pinned envelope over one canonical GIC directory
/// and its exact GIX images. Never an index head, pack or repository root.
/// </summary>
internal sealed partial class SectionFile : IDisposable
{
    private static ReadOnlySpan<byte> Magic => "CSGE2D01"u8;
    internal const int MaxSections = 4096;
    private const int MaxImageBytes = 64 << 20;
    private const long MaxBytes = 128L << 20;
    private readonly SafeFileHandle _file;
    private readonly IndexStore _store;
    private readonly long[] _starts;
    internal IndexCatalog Catalog { get; }
    internal long DirectoryBytes => Header + Catalog.Bytes;
    internal long Bytes { get; }

    private SectionFile(IndexStore store, SafeFileHandle file, IndexCatalog catalog, long total)
    {
        _store = store;
        _file = file;
        Catalog = catalog;
        Bytes = total;
        _starts = new long[catalog.Entries.Length];
        if (Layout(catalog, _starts) != total) throw new InvalidDataException("Incorrect E2 extent.");
    }

    internal static long Layout(IndexCatalog catalog, Span<long> starts)
    {
        var entries = catalog.Entries;
        if (entries.IsEmpty) throw new InvalidDataException("Empty E2 directory.");
        if (entries.Length > MaxSections) throw new IndexLimitException("Too many E2 sections.");
        long next = Header + catalog.Bytes;
        for (int i = 0; i < entries.Length; i++)
        {
            var entry = entries[i];
            if (entry.Level != 1 || entry.Segment.Suite != entries[0].Segment.Suite)
                throw new InvalidDataException("E2 requires a single hash suite at level 1.");
            if (entry.Segment.Bytes > MaxImageBytes || entry.Segment.Bytes > MaxBytes - next)
                throw new IndexLimitException("E2 size limit exceeded.");
            if (!starts.IsEmpty) starts[i] = next;
            next += entry.Segment.Bytes;
        }
        return next;
    }

    internal static string PathOf(string directory, SectionId id) =>
        Path.Combine(directory, id.Value.ToHexLower() + ".e2");

    internal static SectionId Create(IndexStore source, CatalogId id, string directory, CancellationToken ct = default)
        => Create(source.OpenCatalog(id, ct), source.Limits, source.OpenImage, directory, ct);

    private static SectionId Create(IndexCatalog catalog, IndexLimits limits, Func<SegmentId, Stream> open,
        string directory, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        long total = Layout(catalog, default);
        foreach (var slot in catalog.Entries)
            if (slot.Segment.Bytes > limits.MaxViewBytes)
                throw new IndexLimitException("E2 section exceeds the image budget.");
        Span<byte> h = stackalloc byte[Header];
        Prefix(h, Magic);
        WriteInt64LittleEndian(h[16..], catalog.Bytes);
        WriteInt64LittleEndian(h[24..], total);
        catalog.Id.Value.CopyTo(h[32..]);
        var pin = new SectionId(Hash(SHA256.HashData(h)));
        string root = Directory.CreateDirectory(directory).FullName;
        string temp = Path.Combine(root, $"{Guid.NewGuid():N}.tmp");
        bool staged = false;
        try
        {
            using (var file = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                staged = true;
                file.Write(h);
                catalog.WriteTo(file);
                foreach (var slot in catalog.Entries)
                {
                    ct.ThrowIfCancellationRequested();
                    using var input = open(slot.Segment.Id);
                    IndexSegment.OpenPinned(input, slot.Segment, limits, ct).WriteTo(file);
                }
                if (file.Position != total) throw new InvalidDataException("E2 write length mismatch.");
                file.Flush(flushToDisk: true);
            }
            ct.ThrowIfCancellationRequested();
            File.Move(temp, PathOf(root, pin), overwrite: false);
            staged = false;
            return pin;
        }
        finally
        {
            if (staged) File.Delete(temp);
        }
    }

    // Identical pin and extent checks before requesting or allocating the GIC, on disk or over HTTP.
    internal static int DirectorySize(ReadOnlySpan<byte> h, long length, SectionId pin, CatalogId expected)
    {
        if (h.Length != Header || length < Header) throw new InvalidDataException("Invalid E2 header length.");
        if (length > MaxBytes) throw new IndexLimitException("E2 file exceeds byte limit.");
        if (!Hash(SHA256.HashData(h)).FixedTimeEquals(pin.Value) || !Hash(h[32..]).FixedTimeEquals(expected.Value))
            throw new InvalidDataException("E2 pin mismatch.");
        CheckHeader(h, Magic);
        if (ReadUInt32LittleEndian(h[12..]) != 0) throw new NotSupportedException("Unsupported E2 flags.");
        long bytes = IndexWire.Position(h[16..]);
        if (IndexWire.Position(h[24..]) != length || bytes > length - Header ||
            bytes < Header + Footer + SlotBytes || bytes > Header + Footer + MaxSections * SlotBytes ||
            (bytes - Header - Footer) % SlotBytes != 0)
            throw new InvalidDataException("Invalid E2 directory or file length.");
        return checked((int)bytes);
    }

    internal static SectionFile Open(IndexStore store, SectionId pin, CatalogId expected, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        var file = File.OpenHandle(PathOf(store.DirectoryPath, pin), FileMode.Open, FileAccess.Read,
            FileShare.Read | FileShare.Delete, FileOptions.RandomAccess);
        try
        {
            long length = RandomAccess.GetLength(file);
            if (length < Header) throw new InvalidDataException("Truncated E2 header.");
            if (length > MaxBytes) throw new IndexLimitException("E2 file exceeds byte limit.");
            Span<byte> h = stackalloc byte[Header];
            using var head = new Slice(file, length, 0, Header);
            head.ReadExactly(h);
            int bytes = DirectorySize(h, length, pin, expected);
            using var directory = new Slice(file, length, Header, bytes);
            var catalog = IndexCatalog.Open(directory, expected, store.Limits, ct);
            return new(store, file, catalog, length);
        }
        catch
        {
            file.Dispose();
            throw;
        }
    }

    private Stream OpenImage(int slot) => new Slice(_file, Bytes, _starts[slot], Catalog.Entries[slot].Segment.Bytes);

    internal GlobalIndex View(bool reuseImages = false, Action<SectionRange>? trace = null)
    {
        if (trace == null) return new(_store.Limits, Catalog, OpenImage, reuseImages);
        return new(_store.Limits, Catalog, slot =>
        {
            trace(new(slot, 1, _starts[slot], Catalog.Entries[slot].Segment.Bytes));
            return OpenImage(slot);
        }, reuseImages);
    }

    // All sections and global pack coverage, including pack frames split across ranges.
    internal IndexCoverage Validate(CancellationToken ct = default) => _store.ValidateSections(Catalog, OpenImage, ct);

    public void Dispose() => _file.Dispose();

    // Independent position per slice. The envelope owns the handle. No mutable
    // file-backed bytes survive verification or escape into the image cache.
    private sealed class Slice(SafeFileHandle file, long total, long start, long size) : ReadWindow(size)
    {
        internal long Start => start;

        protected override void CheckLength()
        {
            if (RandomAccess.GetLength(file) != total) throw new InvalidDataException("E2 file length changed.");
        }

        protected override int ReadAt(long position, Span<byte> buffer) =>
            RandomAccess.Read(file, buffer, start + position);
    }

    private abstract class ReadWindow(long size) : Stream
    {
        protected abstract void CheckLength();
        protected abstract int ReadAt(long position, Span<byte> buffer);

        private long _position;
        public override bool CanRead => true;
        public override bool CanSeek => true;
        public override bool CanWrite => false;
        public override long Length
        {
            get
            {
                CheckLength();
                return size;
            }
        }
        public override long Position
        {
            get => _position;
            set => _position = value >= 0 && value <= size ? value : throw new ArgumentOutOfRangeException(nameof(value));
        }

        public override long Seek(long offset, SeekOrigin origin)
        {
            long reference = origin switch
            {
                SeekOrigin.Begin => 0,
                SeekOrigin.Current => _position,
                SeekOrigin.End => size,
                _ => throw new ArgumentOutOfRangeException(nameof(origin))
            };
            return Position = checked(reference + offset);
        }

        public override int Read(byte[] buffer, int offset, int count) => Read(buffer.AsSpan(offset, count));

        public override int Read(Span<byte> buffer)
        {
            int length = (int)Math.Min(buffer.Length, size - _position);
            if (length == 0) return 0;
            int n = ReadAt(_position, buffer[..length]);
            _position += n;
            return n;
        }

        public override void Flush() { }
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
