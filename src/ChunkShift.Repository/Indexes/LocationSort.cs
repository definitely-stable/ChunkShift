using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.Indexes;

/// <summary>
/// Bounded external merge sort. Spill files are private scratch, never
/// recovery input. The count and SHA-256 of each closed run stay in memory.
/// </summary>
internal sealed class LocationSort(IndexLimits limits, CancellationToken ct,
    IComparer<RebuiltLocation>? comparer = null, long rowBound = long.MaxValue) : IDisposable
{
    internal const int Stride = 92;
    private const int Block = 512 * Stride;
    private readonly IComparer<RebuiltLocation> _order = comparer ?? Comparer<RebuiltLocation>.Create(IndexOrder.Compare);
    private sealed record Run(string Path, long Count, Hash256 Digest);
    // A verified root bounds small scrubs. Keep at least one slot and the
    // normal spill path even if a caller underestimates the input.
    private readonly RebuiltLocation[] _buffer = new RebuiltLocation[(int)Math.Clamp(rowBound, 1, limits.SortRows)];
    private int _count, _live;
    private long _temporary;
    private DirectoryInfo? _scratch;
    private List<Run> _runs = [];

    internal int RunsWritten { get; private set; }
    internal long BytesWritten { get; private set; }
    internal long LiveBytes => _temporary;
    internal long PeakBytes { get; private set; }
    internal int PeakReaders { get; private set; }

    internal void Add(RebuiltLocation row)
    {
        if (_count == _buffer.Length) Spill();
        _buffer[_count++] = row;
    }

    private void Spill()
    {
        ct.ThrowIfCancellationRequested();
        Array.Sort(_buffer, 0, _count, _order);
        _runs.Add(WriteRun(_count, write =>
        {
            for (int i = 0; i < _count; ++i) write(_buffer[i]);
        }));
        _count = 0;
    }

    private Run WriteRun(long count, Action<Action<RebuiltLocation>> produce)
    {
        ct.ThrowIfCancellationRequested();
        if (_live >= limits.MaxRuns || count > (limits.MaxTemporaryBytes - _temporary) / Stride)
            throw new IndexLimitException("External sort file or byte limit exceeded.");
        _scratch ??= limits.SortDirectory is { } parent
            ? Directory.CreateDirectory(Path.Combine(parent, $"sort-{Guid.NewGuid():N}"))
            : Directory.CreateTempSubdirectory("chunkshift-index-");
        string path = Path.Combine(_scratch.FullName, $"{RunsWritten}.run");
        ++_live;
        _temporary += count * Stride;
        PeakBytes = Math.Max(PeakBytes, _temporary);
        using var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None, 1);
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        byte[] buffer = new byte[Block];
        int used = 0;
        long remaining = count;
        produce(row =>
        {
            if (remaining-- <= 0) throw new InvalidDataException("Excess external sort output.");
            Encode(row, buffer.AsSpan(used, Stride));
            used += Stride;
            if (used == Block) Flush();
        });
        if (used != 0) Flush();
        if (remaining != 0) throw new InvalidDataException("Incomplete external sort output.");
        BytesWritten = checked(BytesWritten + count * Stride);
        ++RunsWritten;
        return new(path, count, Hash256.FromBytes(hash.GetHashAndReset()));

        void Flush()
        {
            ct.ThrowIfCancellationRequested();
            hash.AppendData(buffer.AsSpan(0, used));
            output.Write(buffer, 0, used);
            used = 0;
        }
    }

    internal void Finish(Action<RebuiltLocation> emit)
    {
        ct.ThrowIfCancellationRequested();
        if (_runs.Count == 0)
        {
            Array.Sort(_buffer, 0, _count, _order);
            for (int i = 0; i < _count; ++i)
            {
                ct.ThrowIfCancellationRequested();
                emit(_buffer[i]);
            }
            return;
        }

        if (_count != 0) Spill();
        while (_runs.Count > limits.MergeFanIn)
        {
            var next = new List<Run>();
            for (int start = 0; start < _runs.Count; start += limits.MergeFanIn)
            {
                var group = _runs.GetRange(start, Math.Min(limits.MergeFanIn, _runs.Count - start));
                if (group.Count == 1)
                {
                    next.Add(group[0]);
                    continue;
                }
                // Charge the new file before releasing any input.
                next.Add(WriteRun(group.Sum(r => r.Count), write => Merge(group, write)));
                foreach (var run in group)
                {
                    File.Delete(run.Path);
                    --_live;
                    _temporary -= run.Count * Stride;
                }
            }
            _runs = next;
        }
        Merge(_runs, emit);
    }

    private void Merge(List<Run> group, Action<RebuiltLocation> emit)
    {
        var readers = new List<Cursor>(group.Count);
        var heap = new PriorityQueue<Cursor, RebuiltLocation>(group.Count, _order);
        try
        {
            foreach (var run in group)
            {
                ct.ThrowIfCancellationRequested();
                var cursor = new Cursor(run);
                readers.Add(cursor);
                if (cursor.Next(out var row)) heap.Enqueue(cursor, row);
            }
            PeakReaders = Math.Max(PeakReaders, readers.Count);
            while (heap.TryDequeue(out var cursor, out var item))
            {
                ct.ThrowIfCancellationRequested();
                emit(item);
                if (cursor.Next(out var row)) heap.Enqueue(cursor, row);
            }
        }
        finally
        {
            foreach (var reader in readers) reader.Dispose();
        }
    }

    private sealed class Cursor(Run run) : IDisposable
    {
        private readonly FileStream _file = new(run.Path, FileMode.Open, FileAccess.Read, FileShare.Read, 1,
            FileOptions.SequentialScan);
        private readonly IncrementalHash _hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        private readonly byte[] _buffer = new byte[Block];
        private long _remaining = run.Count;
        private int _offset, _end;

        internal bool Next(out RebuiltLocation item)
        {
            if (_remaining == 0)
            {
                if (_file.Length != run.Count * Stride || !Hash256.FromBytes(_hash.GetHashAndReset()).FixedTimeEquals(run.Digest))
                    throw new InvalidDataException("Changed external sort input.");
                item = default;
                return false;
            }
            if (_offset == _end)
            {
                _offset = 0;
                _end = (int)Math.Min(Block, _remaining * Stride);
                _file.ReadExactly(_buffer.AsSpan(0, _end));
                _hash.AppendData(_buffer.AsSpan(0, _end));
            }
            item = Decode(_buffer.AsSpan(_offset, Stride));
            _offset += Stride;
            --_remaining;
            return true;
        }

        public void Dispose()
        {
            _hash.Dispose();
            _file.Dispose();
        }
    }

    internal static void Encode(RebuiltLocation row, Span<byte> data)
    {
        var f = row.Frame;
        WriteUInt16LittleEndian(data, PackLayout.SuiteCode(f.Key.HashSuite));
        f.Key.ChunkId.Value.CopyTo(data[2..]);
        row.PackId.Value.CopyTo(data[34..]);
        WriteInt32LittleEndian(data[66..], f.Ordinal);
        WriteInt64LittleEndian(data[70..], f.Offset);
        WriteInt32LittleEndian(data[78..], f.RawLength);
        WriteInt32LittleEndian(data[82..], f.StoredLength);
        WriteUInt32LittleEndian(data[86..], f.Crc32C);
        WriteUInt16LittleEndian(data[90..], (ushort)f.Encoding);
    }

    private static RebuiltLocation Decode(ReadOnlySpan<byte> data) =>
        new(new(IndexWire.Hash(data[34..])), new(
            new(IndexWire.Suite(ReadUInt16LittleEndian(data)), new(IndexWire.Hash(data[2..]))),
            ReadInt32LittleEndian(data[66..]), ReadInt64LittleEndian(data[70..]), ReadInt32LittleEndian(data[78..]),
            ReadInt32LittleEndian(data[82..]), ReadUInt32LittleEndian(data[86..]),
            (PackEncoding)ReadUInt16LittleEndian(data[90..])));

    public void Dispose() => _scratch?.Delete(recursive: true);
}
