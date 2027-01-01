using ChunkShift.Primitives;

namespace ChunkShift.Manifest;

/// <summary>One occurrence, with a slice relative to the beginning of that chunk.</summary>
internal readonly record struct CsmSlice(
    HashSuiteId HashSuite, ChunkInfo Chunk, int Offset, int Length);

internal delegate ValueTask CsmSliceHandler(CsmSlice slice, CancellationToken cancellationToken);

/// <summary>Projects a half-open content range onto the ordered CSM stream.</summary>
internal static class CsmRanges
{
    // As with ManifestReader, callbacks are provisional. A successful plan requires
    // normal return AND IsValid. Even a zero-length request drains the whole CSM.
    internal static async Task<ManifestVerificationResult> ReadForwardAsync(
        Stream manifest, long start, long length, CsmSliceHandler accept,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(accept);
        var range = new Window(start, length);
        cancellationToken.ThrowIfCancellationRequested();

        using var reader = await CsmStreamReaderCore.OpenAsync(manifest, cancellationToken)
            .ConfigureAwait(false);
        var batch = new CsmChunkEntry[256];
        while (true)
        {
            cancellationToken.ThrowIfCancellationRequested();
            int count = await reader.ReadAsync(batch, cancellationToken).ConfigureAwait(false);
            if (count == 0) break;

            for (int i = 0; i < count && !range.Covered; i++)
            {
                var item = batch[i];
                var chunk = new ChunkInfo(checked((long)item.Index), checked((long)item.Offset),
                    checked((int)item.Length), item.Id);
                if (range.TryTake(reader.HashSuite, chunk, out var slice))
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    await accept(slice, cancellationToken).ConfigureAwait(false);
                }
            }
        }

        cancellationToken.ThrowIfCancellationRequested();
        var result = ManifestResultMapper.ToVerificationResult(reader.Result);
        if (result.IsValid)
        {
            range.CheckBounds(result.Manifest.ContentLength);
            range.CheckCoverage();
        }

        return result;
    }

    // Only the next requested byte is mutable. Neither the number of occurrences
    // nor the content length controls the size of the planner.
    internal sealed class Window
    {
        private readonly long _start;
        private readonly long _end;
        private long _next;

        internal Window(long start, long length)
        {
            ArgumentOutOfRangeException.ThrowIfNegative(start);
            ArgumentOutOfRangeException.ThrowIfNegative(length);
            _start = _next = start;
            _end = checked(start + length);
        }

        internal bool Covered => _next == _end;

        internal void CheckBounds(long contentLength)
        {
            ArgumentOutOfRangeException.ThrowIfGreaterThan(_start, contentLength, "start");
            ArgumentOutOfRangeException.ThrowIfGreaterThan(_end, contentLength, "length");
        }

        internal bool TryTake(HashSuiteId suite, ChunkInfo chunk, out CsmSlice slice)
        {
            long end = checked(chunk.Offset + chunk.Length);
            if (Covered || end <= _next)
            {
                slice = default;
                return false;
            }

            if (chunk.Offset > _next)
                throw new InvalidDataException("A requested content range has a gap.");

            int offset = checked((int)(_next - chunk.Offset));
            int take = checked((int)(Math.Min(_end, end) - _next));
            slice = new(suite, chunk, offset, take);
            _next = checked(_next + take);
            return true;
        }

        internal void CheckCoverage()
        {
            if (!Covered)
                throw new InvalidDataException("Incomplete content range.");
        }
    }
}
