using System.Buffers;
using System.Diagnostics.CodeAnalysis;
using System.Runtime.ExceptionServices;
using System.Threading.Channels;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Primitives;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Manifest;

/// <summary>
/// Single-pass integrity-only CSM verifier that hashes content sliced at the
/// manifest's recorded chunk lengths instead of re-running FastCDC.
/// </summary>
internal static class CsmIntegrityVerifier
{
    private const int BatchSize = 256;
    private const int RangeBytes = 4 << 20;
    private const int RangeRecords = 4096;
    private const int PieceBytes = 1 << 20;
    private const int InitialBufferBytes = 64 * 1024;
    private const int MaxParallelWorkers = 4;

    internal static Task<ManifestVerificationResult> VerifyAsync(
        Stream content,
        Stream manifest,
        CancellationToken cancellationToken) =>
        VerifyAsync(content, manifest, ArrayPool<byte>.Shared, cancellationToken);

    internal static async Task<ManifestVerificationResult> VerifyAsync(
        Stream content,
        Stream manifest,
        ArrayPool<byte> buffers,
        CancellationToken cancellationToken)
    {
        using CsmStreamReaderCore reader = await CsmStreamReaderCore
            .OpenAsync(manifest, cancellationToken)
            .ConfigureAwait(false);

        if (!ChunkScanConfiguration.TryResolveProfileRegistration(
                reader.ProfileId,
                out ChunkScanConfiguration.ProfileRegistration registration))
        {
            _ = await DrainManifestAsync(reader, cancellationToken).ConfigureAwait(false);
            _ = ChunkScanConfiguration.ResolveProfileRegistration(reader.ProfileId);
        }

        if (registration.Fingerprint != reader.ProfileFingerprint)
        {
            CsmReadResult drained = await DrainManifestAsync(reader, cancellationToken)
                .ConfigureAwait(false);

            return new ManifestVerificationResult(
                ManifestResultMapper.FromReadResult(drained),
                ManifestResultMapper.MapFailures(drained.Failures)
                    | ManifestVerificationFailure.ProfileSemantics,
                contentBoundariesVerified: false);
        }

        bool canSeekContent = content.CanSeek;
        long startPosition = canSeekContent ? content.Position : 0;

        if (TryGetParallelFileState(
                content,
                canSeekContent,
                startPosition,
                out FileStream? fileStream,
                out SafeFileHandle? fileHandle,
                out long fileLength,
                out long remainingLength))
        {
            return await VerifyParallelAsync(
                fileStream!,
                fileHandle!,
                startPosition,
                fileLength,
                remainingLength,
                reader,
                registration,
                buffers,
                cancellationToken).ConfigureAwait(false);
        }

        return await VerifySequentialAsync(
            content,
            canSeekContent,
            startPosition,
            reader,
            registration,
            buffers,
            cancellationToken).ConfigureAwait(false);
    }

    private static bool TryGetParallelFileState(
        Stream content,
        bool canSeekContent,
        long startPosition,
        out FileStream? fileStream,
        out SafeFileHandle? fileHandle,
        out long fileLength,
        out long remainingLength)
    {
        fileStream = null;
        fileHandle = null;
        fileLength = 0;
        remainingLength = 0;

        if (content.GetType() != typeof(FileStream)
            || !canSeekContent
            || content.CanWrite
            || Environment.ProcessorCount <= 1)
        {
            return false;
        }

        var candidate = (FileStream)content;
        SafeFileHandle handle = candidate.SafeFileHandle;
        if (handle.IsInvalid || handle.IsClosed)
        {
            return false;
        }

        long length = RandomAccess.GetLength(handle);
        if (startPosition < 0 || startPosition >= length)
        {
            return false;
        }

        long remaining = length - startPosition;
        if (remaining <= RangeBytes)
        {
            return false;
        }

        fileStream = candidate;
        fileHandle = handle;
        fileLength = length;
        remainingLength = remaining;
        return true;
    }

    internal static long CountRanges(long remainingLength)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(remainingLength);
        return remainingLength == 0 ? 0 : 1 + (remainingLength - 1) / RangeBytes;
    }

    private static async Task<ManifestVerificationResult> VerifyParallelAsync(
        FileStream fileStream,
        SafeFileHandle handle,
        long startPosition,
        long fileLength,
        long remainingLength,
        CsmStreamReaderCore reader,
        ChunkScanConfiguration.ProfileRegistration registration,
        ArrayPool<byte> buffers,
        CancellationToken cancellationToken)
    {
        int maxWorkers = Math.Clamp(Environment.ProcessorCount, 1, MaxParallelWorkers);
        int workers = checked((int)Math.Min(maxWorkers, CountRanges(remainingLength)));
        int workerBufferBytes = (int)Math.Min(RangeBytes, remainingLength);

        var batch = new CsmChunkEntry[BatchSize];
        using var slices = new ParallelSlices(
            handle,
            startPosition,
            reader.HashSuite,
            workers,
            workerBufferBytes,
            buffers,
            cancellationToken);

        CsmReadResult manifestResult = default;
        Exception? producerFailure = null;
        Exception? workerFailure;

        try
        {
            while (true)
            {
                int count = await reader
                    .ReadAsync(batch, slices.Token)
                    .ConfigureAwait(false);

                if (count == 0)
                {
                    break;
                }

                for (int i = 0; i < count; i++)
                {
                    if (batch[i].Offset >= (ulong)remainingLength)
                    {
                        slices.MarkMismatch();
                        break;
                    }

                    await slices.OnEntryAsync(batch[i]).ConfigureAwait(false);
                }
            }

            await slices.FlushAsync().ConfigureAwait(false);
            manifestResult = reader.Result;
        }
        catch (Exception exception)
        {
            producerFailure = exception;
            try
            {
                slices.Abort();
            }
            catch (AggregateException)
            {
                // A registration on the linked token can throw during abort.
                // Keep the original faults for the priority check after Join.
            }
        }
        finally
        {
            // Join even if cancellation invokes a throwing callback.
            workerFailure = await slices.JoinAsync().ConfigureAwait(false);
        }

        // Preserve the original fault over cancellation of the other side.
        // A canceled worker may have left queued ranges unread, even after
        // the producer reached EOF. Never turn its cancellation into success.
        if (workerFailure is not null and not OperationCanceledException)
        {
            ExceptionDispatchInfo.Throw(workerFailure);
        }

        if (producerFailure is not null and not OperationCanceledException)
        {
            ExceptionDispatchInfo.Throw(producerFailure);
        }

        cancellationToken.ThrowIfCancellationRequested();
        if ((producerFailure ?? workerFailure) is { } canceled)
        {
            ExceptionDispatchInfo.Throw(canceled);
        }

        if (!manifestResult.IsValid)
        {
            fileStream.Position = startPosition;
            return await FallbackToCdcAsync(
                fileStream,
                manifestResult,
                registration,
                cancellationToken).ConfigureAwait(false);
        }

        bool contentMismatch =
            slices.HasMismatch
            || (ulong)remainingLength > manifestResult.ContentLength;

        long targetPosition = (ulong)remainingLength < manifestResult.ContentLength
            ? fileLength
            : checked(startPosition + (long)manifestResult.ContentLength);
        fileStream.Position = targetPosition;

        return new ManifestVerificationResult(
            ManifestResultMapper.FromReadResult(manifestResult),
            contentMismatch
                ? ManifestVerificationFailure.Content
                : ManifestVerificationFailure.None,
            contentBoundariesVerified: false);
    }

    private static async Task<ManifestVerificationResult> VerifySequentialAsync(
        Stream content,
        bool canSeekContent,
        long startPosition,
        CsmStreamReaderCore reader,
        ChunkScanConfiguration.ProfileRegistration registration,
        ArrayPool<byte> buffers,
        CancellationToken cancellationToken)
    {
        var batch = new CsmChunkEntry[BatchSize];
        var ranges = new RangeBuilder();
        byte[]? buffer = null;
        bool readAnyContent = false;
        bool hasMismatch = false;
        HashSuiteId hashSuite = reader.HashSuite;

        try
        {
            while (true)
            {
                int count = await reader
                    .ReadAsync(batch, cancellationToken)
                    .ConfigureAwait(false);

                if (count == 0)
                {
                    break;
                }

                if (hasMismatch)
                {
                    continue;
                }

                for (int i = 0; i < count; i++)
                {
                    SliceRange? completed = ranges.Add(batch[i]);
                    if (completed is null)
                    {
                        continue;
                    }

                    readAnyContent = true;
                    EnsureBuffer(ref buffer, completed, buffers);
                    hasMismatch = await VerifySequentialRangeAsync(
                        content,
                        completed,
                        hashSuite,
                        buffer,
                        cancellationToken).ConfigureAwait(false);

                    if (hasMismatch)
                    {
                        break;
                    }

                    ranges.Recycle(completed);
                }
            }

            CsmReadResult manifestResult = reader.Result;

            if (!hasMismatch)
            {
                SliceRange? last = ranges.Flush();
                if (last is not null)
                {
                    readAnyContent = true;
                    EnsureBuffer(ref buffer, last, buffers);
                    hasMismatch = await VerifySequentialRangeAsync(
                        content,
                        last,
                        hashSuite,
                        buffer,
                        cancellationToken).ConfigureAwait(false);
                }
            }

            if (!manifestResult.IsValid)
            {
                if (canSeekContent || !readAnyContent)
                {
                    if (canSeekContent)
                    {
                        content.Position = startPosition;
                    }

                    return await FallbackToCdcAsync(
                        content,
                        manifestResult,
                        registration,
                        cancellationToken).ConfigureAwait(false);
                }

                ManifestVerificationFailure failures =
                    ManifestResultMapper.MapFailures(manifestResult.Failures);

                if ((manifestResult.Failures
                    & (CsmVerificationFailure.BlockCrc | CsmVerificationFailure.LogicalTotals)) == 0)
                {
                    if (!hasMismatch)
                    {
                        hasMismatch = await HasTrailingByteAsync(
                            content,
                            buffers,
                            cancellationToken).ConfigureAwait(false);
                    }

                    if (hasMismatch)
                    {
                        failures |= ManifestVerificationFailure.Content;
                    }
                }

                return new ManifestVerificationResult(
                    ManifestResultMapper.FromReadResult(manifestResult),
                    failures,
                    contentBoundariesVerified: false);
            }

            if (!hasMismatch)
            {
                hasMismatch = await HasTrailingByteAsync(
                    content,
                    buffers,
                    cancellationToken).ConfigureAwait(false);
            }

            return new ManifestVerificationResult(
                ManifestResultMapper.FromReadResult(manifestResult),
                hasMismatch
                    ? ManifestVerificationFailure.Content
                    : ManifestVerificationFailure.None,
                contentBoundariesVerified: false);
        }
        finally
        {
            if (buffer is not null)
            {
                buffers.Return(buffer);
            }
        }
    }

    private static async Task<ManifestVerificationResult> FallbackToCdcAsync(
        Stream content,
        CsmReadResult manifestResult,
        ChunkScanConfiguration.ProfileRegistration registration,
        CancellationToken cancellationToken)
    {
        CsmContentVerificationResult cdc = await CsmContentVerifier
            .VerifyContentWithCdcAsync(content, manifestResult, registration, cancellationToken)
            .ConfigureAwait(false);

        ManifestVerificationFailure failures =
            ManifestResultMapper.MapFailures(cdc.Manifest.Failures);

        if (!cdc.ContentMatches)
        {
            failures |= ManifestVerificationFailure.Content;
        }

        return new ManifestVerificationResult(
            ManifestResultMapper.FromReadResult(cdc.Manifest),
            failures,
            contentBoundariesVerified: true);
    }

    private static async Task<CsmReadResult> DrainManifestAsync(
        CsmStreamReaderCore reader,
        CancellationToken cancellationToken)
    {
        var batch = new CsmChunkEntry[BatchSize];
        while (await reader.ReadAsync(batch, cancellationToken).ConfigureAwait(false) != 0)
        {
        }

        return reader.Result;
    }

    // The outer finally must own the current lease before any read can fail.
    private static void EnsureBuffer(
        [NotNull] ref byte[]? current,
        SliceRange range,
        ArrayPool<byte> buffers)
    {
        int needed = range.Bytes > RangeBytes
            ? PieceBytes
            : Math.Max(InitialBufferBytes, checked((int)range.Bytes));

        if (current is not null)
        {
            if (current.Length >= needed)
            {
                return;
            }

            // A failed replacement rent must not leave the old lease in the finally.
            byte[] previous = current;
            current = null;
            buffers.Return(previous);
        }

        current = buffers.Rent(needed);
    }

    private static async ValueTask<bool> VerifySequentialRangeAsync(
        Stream content,
        SliceRange range,
        HashSuiteId hashSuite,
        byte[] buffer,
        CancellationToken cancellationToken)
    {
        if (range.Bytes > RangeBytes)
        {
            CsmChunkEntry record = range.Records[0];
            using HashSuiteIncrementalHasher hasher = HashSuiteIncrementalHasher.Create(hashSuite);
            long done = 0;

            while (done < record.Length)
            {
                int want = (int)Math.Min(PieceBytes, record.Length - done);
                int got = await ReadExactOrEofAsync(
                    content,
                    buffer.AsMemory(0, want),
                    cancellationToken).ConfigureAwait(false);

                if (got < want)
                {
                    return true;
                }

                hasher.Append(buffer.AsSpan(0, got));
                done += got;
            }

            return hasher.FinalizeHash() != record.Id.Value;
        }

        int rangeLength = checked((int)range.Bytes);
        int available = await ReadExactOrEofAsync(
            content,
            buffer.AsMemory(0, rangeLength),
            cancellationToken).ConfigureAwait(false);

        return HasRangeMismatch(range, hashSuite, buffer, available);
    }

    private static bool HasRangeMismatch(
        SliceRange range,
        HashSuiteId hashSuite,
        byte[] buffer,
        int available)
    {
        foreach (CsmChunkEntry record in range.Records)
        {
            long start = checked((long)(record.Offset - range.Offset));
            if (start + record.Length > available
                || HashSuiteHasher.Hash(hashSuite, buffer.AsSpan((int)start, (int)record.Length))
                    != record.Id.Value)
            {
                return true;
            }
        }

        return false;
    }

    private static async ValueTask<int> ReadExactOrEofAsync(
        Stream content,
        Memory<byte> destination,
        CancellationToken cancellationToken)
    {
        int filled = 0;

        while (filled < destination.Length)
        {
            // A caller-owned stream can ignore the token, even on a short read.
            cancellationToken.ThrowIfCancellationRequested();
            int want = Math.Min(PieceBytes, destination.Length - filled);
            int read = await content
                .ReadAsync(destination.Slice(filled, want), cancellationToken)
                .ConfigureAwait(false);

            if ((uint)read > (uint)want)
            {
                throw new InvalidOperationException(
                    $"Stream returned {read} bytes for a {want}-byte read; "
                    + "Stream.ReadAsync must return a count from 0 to the buffer length.");
            }

            cancellationToken.ThrowIfCancellationRequested();
            if (read == 0)
            {
                break;
            }

            filled += read;
        }

        return filled;
    }

    private static async ValueTask<bool> HasTrailingByteAsync(
        Stream content,
        ArrayPool<byte> buffers,
        CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        byte[] probe = buffers.Rent(1);
        try
        {
            int read = await content
                .ReadAsync(probe.AsMemory(0, 1), cancellationToken)
                .ConfigureAwait(false);

            if ((uint)read > 1u)
            {
                throw new InvalidOperationException(
                    $"Stream returned {read} bytes for a 1-byte read; "
                    + "Stream.ReadAsync must return a count from 0 to the buffer length.");
            }

            cancellationToken.ThrowIfCancellationRequested();
            return read > 0;
        }
        finally
        {
            buffers.Return(probe);
        }
    }

    private sealed class SliceRange
    {
        internal ulong Offset => Records[0].Offset;

        internal List<CsmChunkEntry> Records { get; } = [];

        internal long Bytes { get; private set; }

        internal bool CanTake(uint length) =>
            Records.Count < RangeRecords && Bytes + length <= RangeBytes;

        internal void Add(CsmChunkEntry entry)
        {
            Records.Add(entry);
            Bytes += entry.Length;
        }

        internal void Clear()
        {
            Records.Clear();
            Bytes = 0;
        }
    }

    private sealed class RangeBuilder
    {
        // One producer owns _current. Workers return a range only after its
        // last read and hash. Storage stays local to this verification and is
        // bounded by the workers, channel capacity and two producer ranges.
        private readonly Stack<SliceRange> _available = new();
        private SliceRange? _current;

        internal SliceRange? Add(CsmChunkEntry entry)
        {
            SliceRange? completed = null;

            if (_current is null || !_current.CanTake(entry.Length))
            {
                completed = _current;
                lock (_available)
                {
                    _current = _available.TryPop(out SliceRange? next) ? next : new SliceRange();
                }
            }

            _current.Add(entry);
            return completed;
        }

        internal void Recycle(SliceRange range)
        {
            range.Clear();
            lock (_available)
            {
                _available.Push(range);
            }
        }

        internal SliceRange? Flush()
        {
            SliceRange? last = _current;
            _current = null;
            return last;
        }
    }

    private sealed class ParallelSlices : IDisposable
    {
        private readonly SafeFileHandle _handle;
        private readonly long _startPosition;
        private readonly HashSuiteId _hashSuite;
        private readonly int _bufferBytes;
        private readonly ArrayPool<byte> _buffers;
        private readonly Channel<SliceRange> _queue;
        private readonly CancellationTokenSource _cancellation;
        private readonly RangeBuilder _ranges = new();
        private readonly Task[] _workers;
        private int _hasMismatch;

        internal ParallelSlices(
            SafeFileHandle handle,
            long startPosition,
            HashSuiteId hashSuite,
            int workers,
            int bufferBytes,
            ArrayPool<byte> buffers,
            CancellationToken cancellationToken)
        {
            _handle = handle;
            _startPosition = startPosition;
            _hashSuite = hashSuite;
            _bufferBytes = bufferBytes;
            _buffers = buffers;
            _queue = Channel.CreateBounded<SliceRange>(new BoundedChannelOptions(2 * workers)
            {
                SingleWriter = true,
                FullMode = BoundedChannelFullMode.Wait,
            });
            _cancellation = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            _workers = new Task[workers];

            for (int i = 0; i < workers; i++)
            {
                _workers[i] = Task.Run(WorkAsync, CancellationToken.None);
            }
        }

        internal CancellationToken Token => _cancellation.Token;

        internal bool HasMismatch => Volatile.Read(ref _hasMismatch) != 0;

        internal void MarkMismatch() => Interlocked.Exchange(ref _hasMismatch, 1);

        internal ValueTask OnEntryAsync(CsmChunkEntry entry)
        {
            if (Volatile.Read(ref _hasMismatch) != 0)
            {
                return ValueTask.CompletedTask;
            }

            SliceRange? completed = _ranges.Add(entry);
            return completed is null
                ? ValueTask.CompletedTask
                : _queue.Writer.WriteAsync(completed, _cancellation.Token);
        }

        internal ValueTask FlushAsync()
        {
            if (Volatile.Read(ref _hasMismatch) != 0)
            {
                return ValueTask.CompletedTask;
            }

            SliceRange? last = _ranges.Flush();
            return last is null
                ? ValueTask.CompletedTask
                : _queue.Writer.WriteAsync(last, _cancellation.Token);
        }

        internal void Abort() => _cancellation.Cancel();

        internal async Task<Exception?> JoinAsync()
        {
            _queue.Writer.TryComplete();

            try
            {
                await Task.WhenAll(_workers).ConfigureAwait(false);
                return null;
            }
            catch (Exception failure)
            {
                return _workers
                    .Where(static worker => worker.IsFaulted)
                    .Select(static worker => worker.Exception!.InnerException!)
                    .FirstOrDefault(static exception => exception is not OperationCanceledException)
                    ?? failure;
            }
        }

        public void Dispose() => _cancellation.Dispose();

        private async Task WorkAsync()
        {
            CancellationToken token = _cancellation.Token;
            byte[]? buffer = null;

            try
            {
                // A failed rent must also unblock a producer awaiting queue space.
                buffer = _buffers.Rent(_bufferBytes);
                ChannelReader<SliceRange> reader = _queue.Reader;

                while (await reader.WaitToReadAsync(token).ConfigureAwait(false))
                {
                    while (reader.TryRead(out SliceRange? range))
                    {
                        token.ThrowIfCancellationRequested();

                        if (Volatile.Read(ref _hasMismatch) != 0)
                        {
                            continue;
                        }

                        long fileOffset = checked(_startPosition + (long)range.Offset);
                        bool mismatch;

                        if (range.Bytes > buffer.Length)
                        {
                            mismatch = await VerifyLongRecordAsync(
                                range.Records[0],
                                fileOffset,
                                buffer,
                                token).ConfigureAwait(false);
                        }
                        else
                        {
                            int available = await ReadRangeAsync(
                                fileOffset,
                                buffer.AsMemory(0, checked((int)range.Bytes)),
                                token).ConfigureAwait(false);
                            mismatch = HasRangeMismatch(range, _hashSuite, buffer, available);
                        }

                        if (mismatch)
                        {
                            Interlocked.Exchange(ref _hasMismatch, 1);
                        }
                        else
                        {
                            _ranges.Recycle(range);
                        }
                    }
                }
            }
            catch (Exception)
            {
                try
                {
                    await _cancellation.CancelAsync().ConfigureAwait(false);
                }
                catch (AggregateException)
                {
                    // A manifest stream's cancellation callback must not
                    // replace this worker's original read or hash failure.
                }

                throw;
            }
            finally
            {
                if (buffer is not null)
                {
                    _buffers.Return(buffer);
                }
            }
        }

        private async ValueTask<bool> VerifyLongRecordAsync(
            CsmChunkEntry record,
            long fileOffset,
            byte[] buffer,
            CancellationToken token)
        {
            using HashSuiteIncrementalHasher hasher = HashSuiteIncrementalHasher.Create(_hashSuite);
            long done = 0;

            while (done < record.Length)
            {
                int want = (int)Math.Min(Math.Min(PieceBytes, buffer.Length), record.Length - done);
                int got = await ReadRangeAsync(
                    checked(fileOffset + done),
                    buffer.AsMemory(0, want),
                    token).ConfigureAwait(false);

                if (got < want)
                {
                    return true;
                }

                hasher.Append(buffer.AsSpan(0, got));
                done += got;
            }

            return hasher.FinalizeHash() != record.Id.Value;
        }

        private async ValueTask<int> ReadRangeAsync(
            long fileOffset,
            Memory<byte> destination,
            CancellationToken token)
        {
            int filled = 0;

            while (filled < destination.Length)
            {
                int want = Math.Min(PieceBytes, destination.Length - filled);
                int read = await RandomAccess
                    .ReadAsync(_handle, destination.Slice(filled, want), checked(fileOffset + filled), token)
                    .ConfigureAwait(false);

                if (read == 0)
                {
                    break;
                }

                filled += read;
            }

            return filled;
        }
    }
}
