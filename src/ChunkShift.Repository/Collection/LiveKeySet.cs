using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Collection;

/// <summary>
/// Private, disposable GC scratch. Runs contain strictly increasing (suite, ChunkId) pairs.
/// Only this process holds their counts and SHA-256 pins. Restart with fresh marks after
/// a crash, never discover a live set by listing or reopening an old scratch directory.
/// </summary>
internal sealed class LiveKeySet : IDisposable
{
    private const int Stride = 34;
    private const int Block = 1024 * Stride;
    private const int FanIn = 16;
    private static readonly IComparer<ChunkObjectKey> Order = Comparer<ChunkObjectKey>.Create(IndexOrder.Compare);
    private sealed record Run(string Path, long Count, Hash256 Digest);

    private readonly string _directory;
    private readonly Run _final;
    private bool _disposed;

    private LiveKeySet(string directory, Run final, long written, long peak)
    {
        _directory = directory;
        _final = final;
        BytesWritten = written;
        PeakTempBytes = peak;
    }

    internal long Count => _final.Count;
    internal long Length => checked(Count * Stride);
    internal long BytesWritten { get; }
    internal long PeakTempBytes { get; }

    internal static LiveKeySet Create(IEnumerable<ChunkObjectKey> keys, string scratch, int runKeys,
        CancellationToken token, Action<string>? checkpoint = null)
    {
        ArgumentNullException.ThrowIfNull(keys);
        using var builder = new Builder(scratch, runKeys, checkpoint, long.MaxValue, token);
        foreach (var key in keys) builder.Add(key);
        return builder.Finish();
    }

    internal static async Task<LiveKeySet> CreateAsync(IAsyncEnumerable<ChunkObjectKey> keys, string scratch,
        int runKeys, CancellationToken token, Action<string>? checkpoint = null, long maxTemporaryBytes = long.MaxValue)
    {
        ArgumentNullException.ThrowIfNull(keys);
        using var builder = new Builder(scratch, runKeys, checkpoint, maxTemporaryBytes, token);
        await foreach (var key in keys.WithCancellation(token).ConfigureAwait(false)) builder.Add(key);
        return builder.Finish();
    }

    /// <summary>
    /// Drain through EOF before accepting liveness. A partial read is never a proof.
    /// </summary>
    internal IEnumerable<ChunkObjectKey> Read(CancellationToken token)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        return ReadRun(_final, token);
    }

    private static IEnumerable<ChunkObjectKey> ReadRun(Run run, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        using var file = new FileStream(run.Path, FileMode.Open, FileAccess.Read, FileShare.Read, 1,
            FileOptions.SequentialScan);
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        long bytes = checked(run.Count * Stride);
        if (file.Length != bytes) throw new InvalidDataException("Invalid mark run extent.");
        byte[] buffer = new byte[Block];
        for (long remaining = bytes; remaining > 0;)
        {
            int length = (int)Math.Min(Block, remaining);
            file.ReadExactly(buffer.AsSpan(0, length));
            hash.AppendData(buffer.AsSpan(0, length));
            for (int i = 0; i < length; i += Stride)
            {
                token.ThrowIfCancellationRequested();
                var suite = IndexWire.Suite(BinaryPrimitives.ReadUInt16LittleEndian(buffer.AsSpan(i)));
                yield return new(suite, new(IndexWire.Hash(buffer.AsSpan(i + 2))));
            }
            remaining -= length;
        }
        token.ThrowIfCancellationRequested();
        if (file.Length != bytes || !Hash256.FromBytes(hash.GetHashAndReset()).FixedTimeEquals(run.Digest))
            throw new InvalidDataException("Mark run changed during collection.");
    }

    private sealed class Builder : IDisposable
    {
        // Carry full levels immediately. FanIn^16 exceeds Int64 even with one row per
        // spill, so neither the inventory nor the open reader count grows with the input.
        private readonly List<Run>[] _levels = new List<Run>[16];
        private readonly byte[] _block = new byte[Block];
        private readonly ChunkObjectKey[] _rows;
        private readonly string _directory;
        private readonly CancellationToken _token;
        private readonly long _limit;
        private readonly Action<string>? _checkpoint;
        private long _temporary, _written, _peak;
        private int _used;
        private bool _sorted = true;
        private bool _transferred;

        internal Builder(string scratch, int runKeys, Action<string>? checkpoint, long limit, CancellationToken token)
        {
            ArgumentException.ThrowIfNullOrWhiteSpace(scratch);
            ArgumentOutOfRangeException.ThrowIfLessThan(runKeys, 1);
            ArgumentOutOfRangeException.ThrowIfGreaterThan(runKeys, 1 << 20);
            token.ThrowIfCancellationRequested();

            _limit = limit;
            _token = token;
            _checkpoint = checkpoint;
            _rows = new ChunkObjectKey[runKeys];
            _directory = Path.Combine(Path.GetFullPath(scratch), $"mark-{Guid.NewGuid():N}");
            if (OperatingSystem.IsWindows()) Directory.CreateDirectory(_directory);
            else Directory.CreateDirectory(_directory, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        }

        public void Dispose()
        {
            if (!_transferred) Directory.Delete(_directory, recursive: true);
        }

        internal void Add(ChunkObjectKey key)
        {
            _token.ThrowIfCancellationRequested();
            if (_sorted && _used > 0 && IndexOrder.Compare(_rows[_used - 1], key) > 0) _sorted = false;
            _rows[_used++] = key;
            if (_used == _rows.Length) Spill();
        }

        internal LiveKeySet Finish()
        {
            _token.ThrowIfCancellationRequested();
            if (_used > 0) Spill();
            Run? carry = null;
            foreach (var level in _levels)
            {
                if (level is not { Count: > 0 }) continue;
                if (carry != null) level.Add(carry);
                carry = level.Count == 1 ? level[0] : Combine(level);
            }
            Run final = carry ?? Write([], "run");
            _checkpoint?.Invoke("complete");
            _token.ThrowIfCancellationRequested();
            var result = new LiveKeySet(_directory, final, _written, _peak);
            _transferred = true;
            return result;
        }

        private void Spill()
        {
            if (!_sorted) Array.Sort(_rows, 0, _used, Order);
            Run run = Write(_rows.Take(_used), "run");
            _sorted = true;
            _used = 0;
            for (int i = 0; i < _levels.Length; ++i)
            {
                var level = _levels[i] ??= new List<Run>(FanIn);
                level.Add(run);
                if (level.Count < FanIn) return;
                run = Combine(level);
                level.Clear();
            }
            throw new OverflowException("Too many mark runs.");
        }

        private Run Write(IEnumerable<ChunkObjectKey> sorted, string phase)
        {
            _token.ThrowIfCancellationRequested();
            string path = Path.Combine(_directory, $"{Guid.NewGuid():N}.run");
            using var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None, 1);
            using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            int used = 0;
            long count = 0;
            ChunkObjectKey last = default;
            foreach (var key in sorted)
            {
                if (count != 0 && key == last) continue;
                BinaryPrimitives.WriteUInt16LittleEndian(_block.AsSpan(used), PackLayout.SuiteCode(key.HashSuite));
                key.ChunkId.Value.CopyTo(_block.AsSpan(used + 2));
                last = key;
                ++count;
                used += Stride;
                if (used == Block) Flush();
            }
            if (used > 0) Flush();
            _token.ThrowIfCancellationRequested();
            return new(path, count, Hash256.FromBytes(hash.GetHashAndReset()));

            void Flush()
            {
                _token.ThrowIfCancellationRequested();
                if (used > _limit - _temporary)
                    throw new IndexLimitException("Live marks exceed the temporary byte limit.");
                hash.AppendData(_block.AsSpan(0, used));
                file.Write(_block, 0, used);
                _written = checked(_written + used);
                _temporary = checked(_temporary + used);
                _peak = Math.Max(_peak, _temporary);
                used = 0;
                _checkpoint?.Invoke(phase);
            }
        }

        private Run Combine(List<Run> sources)
        {
            Run output = Write(Merge(sources), "merge");
            foreach (var run in sources)
            {
                File.Delete(run.Path);
                _temporary -= run.Count * Stride;
            }
            return output;
        }

        private IEnumerable<ChunkObjectKey> Merge(List<Run> sources)
        {
            var readers = new List<IEnumerator<ChunkObjectKey>>(sources.Count);
            var heap = new PriorityQueue<IEnumerator<ChunkObjectKey>, ChunkObjectKey>(sources.Count, Order);
            try
            {
                foreach (var source in sources)
                {
                    var reader = ReadRun(source, _token).GetEnumerator();
                    readers.Add(reader);
                    if (reader.MoveNext()) heap.Enqueue(reader, reader.Current);
                }
                while (heap.TryDequeue(out var reader, out var key))
                {
                    yield return key;
                    while (reader.MoveNext())
                    {
                        if (heap.TryPeek(out _, out var next) && IndexOrder.Compare(reader.Current, next) > 0)
                        {
                            heap.Enqueue(reader, reader.Current);
                            break;
                        }
                        yield return reader.Current;
                    }
                }
            }
            finally
            {
                foreach (var reader in readers) reader.Dispose();
            }
        }
    }

    public void Dispose()
    {
        if (_disposed) return;
        Directory.Delete(_directory, recursive: true);
        _disposed = true;
    }
}
