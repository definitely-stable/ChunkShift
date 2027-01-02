using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository.LocalRanges;

internal enum Input { Contiguous, Individual, Vector }
internal enum Output { Ordered, Offset, Gather, Assemble }
internal readonly record struct Mode(string Name, bool Async, int Depth)
{
    internal FileOptions Options => FileOptions.RandomAccess | (Async ? FileOptions.Asynchronous : FileOptions.None);

    // Independent offsets only. Await every started task before touching its buffers or closing the handle.
    internal async ValueTask Dispatch(int count, Func<int, ValueTask> submit)
    {
        if (Depth == 1 || count == 1)
        {
            for (int i = 0; i < count; i++) await submit(i);
            return;
        }
        for (int i = 0; i < count; i += Depth)
        {
            var batch = new Task[Math.Min(Depth, count - i)];
            for (int j = 0; j < batch.Length; j++) batch[j] = submit(i + j).AsTask();
            await Task.WhenAll(batch);
        }
    }
}

// Measures outstanding application calls, never kernel/device queue depth.
internal sealed class Counters
{
    private int _active, _calls, _peak;
    internal int Calls => _calls;
    internal int Peak => _peak;
    internal int CopyBytes { get; private set; }
    internal int Copies { get; private set; }

    internal void Start()
    {
        Interlocked.Increment(ref _calls);
        int active = Interlocked.Increment(ref _active);
        int prev;
        while ((prev = Volatile.Read(ref _peak)) < active)
            if (Interlocked.CompareExchange(ref _peak, active, prev) == prev) break;
    }

    internal void Finish() => Interlocked.Decrement(ref _active);

    internal void Copy(ReadOnlySpan<byte> source, Span<byte> target)
    {
        source.CopyTo(target);
        CopyBytes += source.Length;
        Copies++;
    }
}

internal readonly record struct WriteSlice(int Offset, ReadOnlyMemory<byte> Bytes);
internal sealed record VerifiedWindow(byte[][] Images, WriteSlice[] Physical, WriteSlice[] Ordered);

internal static class Transfer
{
    internal readonly record struct Job(long Offset, Memory<byte> Single, Memory<byte>[]? Vector);

    // A positive short read can consume several whole buffers plus part of the next one.
    internal static Memory<byte>[] Advance(Memory<byte>[] segments, long n)
    {
        int i = 0;
        while (i < segments.Length && n >= segments[i].Length) n -= segments[i++].Length;
        if (i == segments.Length && n != 0 || n < 0) throw new InvalidDataException("Invalid read count.");
        Memory<byte>[] suffix = segments[i..];
        if (n != 0) suffix[0] = suffix[0][(int)n..];
        return suffix;
    }

    internal static async ValueTask Fill(SafeFileHandle file, Job job, Mode mode, Counters stats, CancellationToken ct)
    {
        var (offset, single, vector) = job;
        int left = vector?.Sum(x => x.Length) ?? single.Length;
        while (left > 0)
        {
            ct.ThrowIfCancellationRequested();
            long count;
            stats.Start();
            try
            {
                if (vector != null)
                    count = mode.Async ? await RandomAccess.ReadAsync(file, vector, offset, ct)
                        : RandomAccess.Read(file, vector, offset);
                else
                    count = mode.Async ? await RandomAccess.ReadAsync(file, single, offset, ct)
                        : RandomAccess.Read(file, single.Span, offset);
            }
            finally { stats.Finish(); }
            if (count < 1 || count > left) throw new InvalidDataException("Short local input.");
            left -= (int)count;
            offset += count;
            if (left == 0) return;
            if (vector != null) vector = Advance(vector, count);
            else single = single[(int)count..];
        }
    }

    internal static async Task<VerifiedWindow> Read(SafeFileHandle file, Work work, Input input,
        Mode mode, Counters stats, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (RandomAccess.GetLength(file) != work.Pack.Bytes) throw new InvalidDataException("Stale pack size.");
        var buffers = new Memory<byte>[work.Extents.Length][];
        List<Job> jobs = [];
        for (int i = 0; i < work.Extents.Length; i++)
        {
            var (range, pieces) = work.Extents[i];
            if (range.Offset < 0 || range.Length > work.Pack.Bytes - range.Offset)
                throw new InvalidDataException("Outside packed object.");
            if (input == Input.Contiguous)
            {
                buffers[i] = [new byte[range.Length]];
                jobs.Add(new(range.Offset, buffers[i][0], null));
                continue;
            }

            var parts = buffers[i] = new Memory<byte>[pieces.Length];
            long cursor = range.Offset;
            for (int j = 0; j < pieces.Length; j++)
            {
                parts[j] = new byte[pieces[j]];
                if (input == Input.Individual) jobs.Add(new(cursor, parts[j], null));
                cursor += parts[j].Length;
            }
            if (input == Input.Vector) jobs.Add(new(range.Offset, default, parts));
        }
        await mode.Dispatch(jobs.Count, i => Fill(file, jobs[i], mode, stats, ct));
        if (RandomAccess.GetLength(file) != work.Pack.Bytes) throw new InvalidDataException("Changed pack size.");

        // Match transport ownership separation. Never verify one buffer then output another.
        byte[][] images = new byte[buffers.Length][];
        List<WriteSlice> physical = [];
        for (int i = 0; i < images.Length; i++)
        {
            var range = work.Extents[i].Range;
            var image = images[i] = new byte[range.Length];
            int pos = 0;
            foreach (var piece in buffers[i])
            {
                stats.Copy(piece.Span, image.AsSpan(pos));
                pos += piece.Length;
            }
            if (pos != image.Length) throw new InvalidDataException("Incomplete range.");
            foreach (var frame in range.Frames)
            {
                ct.ThrowIfCancellationRequested();
                if (frame.Encoding != 0) throw new InvalidDataException("Expected Raw.");
                var bytes = image.AsMemory(checked((int)(frame.Offset - range.Offset)), frame.StoredLength);
                frame.VerifyStored(work.Pack.Id, bytes.Span, accelerated: true);
                foreach (var slice in work.Window.Occurrences[frame.Key])
                    physical.Add(new(slice.Target, bytes.Slice(slice.Offset, slice.Length)));
            }
        }
        var ordered = physical.OrderBy(s => s.Offset).ToArray();
        int end = 0;
        foreach (var slice in ordered)
        {
            if (slice.Offset != end) throw new InvalidDataException("Missing or overlapping output.");
            end = checked(end + slice.Bytes.Length);
        }
        if (end != work.Window.OutputBytes) throw new InvalidDataException("Incomplete output.");
        ct.ThrowIfCancellationRequested();
        return new(images, physical.ToArray(), ordered);
    }

    internal static async Task Write(FileStream file, VerifiedWindow window, Output output, Mode mode,
        Counters stats, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (output == Output.Offset)
        {
            var handle = file.SafeFileHandle;
            await mode.Dispatch(window.Physical.Length, async i =>
            {
                ct.ThrowIfCancellationRequested();
                var slice = window.Physical[i];
                stats.Start();
                try
                {
                    if (mode.Async) await RandomAccess.WriteAsync(handle, slice.Bytes, slice.Offset, ct);
                    else RandomAccess.Write(handle, slice.Bytes.Span, slice.Offset);
                }
                finally { stats.Finish(); }
            });
        }
        else if (output == Output.Gather)
        {
            ReadOnlyMemory<byte>[] views = window.Ordered.Select(s => s.Bytes).ToArray();
            stats.Start();
            try
            {
                if (mode.Async) await RandomAccess.WriteAsync(file.SafeFileHandle, views, 0, ct);
                else RandomAccess.Write(file.SafeFileHandle, views, 0);
            }
            finally { stats.Finish(); }
        }
        else if (output == Output.Assemble)
        {
            byte[] staging = new byte[window.Ordered.Sum(s => s.Bytes.Length)];
            foreach (var slice in window.Physical) stats.Copy(slice.Bytes.Span, staging.AsSpan(slice.Offset));
            await Ordered(staging);
        }
        else
        {
            foreach (var slice in window.Ordered) await Ordered(slice.Bytes);
        }
        ct.ThrowIfCancellationRequested();

        async ValueTask Ordered(ReadOnlyMemory<byte> bytes)
        {
            ct.ThrowIfCancellationRequested();
            stats.Start();
            try
            {
                if (mode.Async) await file.WriteAsync(bytes, ct);
                else file.Write(bytes.Span);
            }
            finally { stats.Finish(); }
        }
    }
}
