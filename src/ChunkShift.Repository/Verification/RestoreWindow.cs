namespace ChunkShift.Repository;

internal readonly record struct RestoreRequest(ChunkObjectKey Key, int RawLength);

internal sealed partial class VerifiedPackSession
{
    // These are execution limits, independent of the pack format. Larger
    // restores split on frame boundaries. ReadAsync remains the point API.
    internal const int WindowRequests = 256;
    internal const int WindowBytes = 8 << 20;
    private const int SequentialBytes = 256 << 10;

    /// <summary>
    /// Restore one bounded window in physical order into logical offsets. Each occurrence reads
    /// its own stored bytes. Only adjacent physical extents share an I/O.
    /// On failure discard the output, which may contain noncontiguous verified extents.
    /// </summary>
    internal async ValueTask RestoreWindowAsync(ReadOnlyMemory<RestoreRequest> requests,
        Memory<byte> output, CancellationToken ct = default)
    {
        var lease = Enter();
        try
        {
            CheckCompletion(ct);
            if (requests.Length > WindowRequests || output.Length > WindowBytes)
                throw new ArgumentOutOfRangeException(nameof(requests), "Split the restoration into smaller windows.");

            // Freeze the input before the first await. Repeated keys retain
            // separate occurrences even if a single BatchLocate resolved them.
            var items = requests.ToArray();
            var frames = Resolve(lease, items, output.Length, ct);
            if (frames.Length == 0) return;
            // Group repeats by physical ordinal, keeping their logical output
            // offsets. Even a one-entry budget can cover a run of repeats.
            var offsets = new int[frames.Length];
            int decodedBytes = 0, targetOffset = 0;
            bool ordered = true;
            for (int i = 0; i < frames.Length; ++i)
            {
                var frame = frames[i];
                offsets[i] = targetOffset;
                targetOffset += frame.RawLength; // bounded by Resolve
                if (frame.Encoding != 0) decodedBytes = Math.Max(decodedBytes, frame.RawLength);
                if (i > 0 && frame.Ordinal < frames[i - 1].Ordinal) ordered = false;
            }
            if (!ordered) Array.Sort(frames, offsets, ByOrdinal);

            int storedBytes = 0;
            for (int i = 0; i < frames.Length;)
                storedBytes = Math.Max(storedBytes, RunBytes(frames, ref i));
            var scratch = GC.AllocateUninitializedArray<byte>(storedBytes);
            var decoded = GC.AllocateUninitializedArray<byte>(decodedBytes);
            for (int next = 0; next < frames.Length;)
            {
                int first = next;
                int bytes = RunBytes(frames, ref next);
                await ReadStoredAsync(lease, frames[first].Offset, scratch.AsMemory(0, bytes), ct)
                    .ConfigureAwait(false);
                int start = 0;
                for (int i = first; i < next; ++i)
                {
                    var frame = frames[i];
                    CheckCompletion(ct);
                    var stored = scratch.AsSpan(start, frame.StoredLength);
                    var proof = CheckStored(lease, frame, stored);
                    ReadOnlySpan<byte> raw = stored;
                    if (frame.Encoding != 0)
                    {
                        if (proof != null) raw = proof.Decoded!;
                        else
                        {
                            var target = decoded.AsSpan(0, frame.RawLength);
                            lease.Decode(frame, stored, target);
                            raw = target;
                        }
                    }

                    bool nextUse = i + 1 < frames.Length && frames[i + 1].Ordinal == frame.Ordinal;
                    Complete(lease, frame, stored, raw, proof != null, nextUse, ct);
                    raw.CopyTo(output.Span[offsets[i]..]);
                    start += frame.StoredLength;
                }
            }
            CheckCompletion(ct);
        }
        catch
        {
            Dispose();
            throw;
        }
        finally { Exit(); }
    }

    private static readonly IComparer<StoredFrame> ByOrdinal =
        Comparer<StoredFrame>.Create(static (left, right) => left.Ordinal.CompareTo(right.Ordinal));

    private static StoredFrame[] Resolve(Lease lease, RestoreRequest[] requests, int outputBytes, CancellationToken ct)
    {
        var frames = lease.LocateBatch?.Invoke(requests, ct) ?? new StoredFrame[requests.Length];
        for (int i = 0; i < requests.Length; ++i)
        {
            ct.ThrowIfCancellationRequested();
            var request = requests[i];
            if (lease.LocateBatch == null) frames[i] = lease.Locate(request.Key, ct);
            var frame = frames[i];
            if (frame.Key != request.Key || frame.RawLength != request.RawLength ||
                (uint)frame.RawLength > (uint)outputBytes || (uint)frame.StoredLength > WindowBytes)
                throw new InvalidDataException("A restore frame does not match the request or fit the window.");
            outputBytes -= frame.RawLength;
        }
        if (outputBytes != 0) throw new InvalidDataException("Unexpected restore destination length.");
        return frames;
    }

    private static int RunBytes(StoredFrame[] frames, ref int end)
    {
        var first = frames[end++];
        int size = first.StoredLength;
        while (end < frames.Length && frames[end].StoredLength <= SequentialBytes - size &&
               frames[end].Offset == first.Offset + size)
            size += frames[end++].StoredLength;
        return size;
    }
}
