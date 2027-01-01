using Microsoft.Win32.SafeHandles;

namespace ChunkShift.Repository;

// Inputs can supply candidate bytes. Only this assembly can report a
// verified hit. A probe cannot attest to its own bytes or grant a lease.
internal enum InputKind { ExistingOutput, Seed, ChunkCache, PatchPayload }
internal enum InputStatus { NotFound, Supplied, Corrupt, Unavailable, Failed, Cancelled, Verified }
internal readonly record struct InputRead(InputStatus Status, int Written = 0, bool More = false);
internal readonly record struct InputObservation(InputKind Kind, int Source, int Candidate,
    RestoreRequest Request, InputStatus Status);
internal delegate ValueTask<InputRead> ReadInput(RestoreRequest request, int candidate,
    Memory<byte> destination, CancellationToken ct);

internal readonly record struct SeedExtent(ChunkObjectKey Key, long Offset, int Length);

internal sealed record RestoreInput(InputKind Kind, ReadInput Read)
{
    internal const int MaximumAttempts = 8;

    // The handle is borrowed and never repositioned. Build this bounded
    // occurrence map for a window, or supply a persistent locator delegate.
    internal static RestoreInput FromFile(InputKind kind, SafeFileHandle handle, ReadOnlySpan<SeedExtent> extents)
    {
        ArgumentNullException.ThrowIfNull(handle);
        if (kind is not (InputKind.Seed or InputKind.ExistingOutput) || extents.Length > FetchPolicy.MaximumCandidates)
            throw new ArgumentOutOfRangeException(nameof(extents));
        long length = RandomAccess.GetLength(handle);
        var map = new Dictionary<ChunkObjectKey, List<SeedExtent>>();
        foreach (var extent in extents)
        {
            if (extent.Key.HashSuite == null || extent.Offset < 0 || extent.Length < 1 ||
                extent.Length > length - extent.Offset)
                throw new InvalidDataException("Invalid seed extent.");
            if (!map.TryGetValue(extent.Key, out var copies)) map.Add(extent.Key, copies = []);
            if (copies.Count == MaximumAttempts || copies.Count > 0 && extent.Length != copies[0].Length)
                throw new InvalidDataException("Inconsistent or excessive seed occurrences.");
            copies.Add(extent);
        }

        async ValueTask<InputRead> ReadAt(RestoreRequest request, int candidate, Memory<byte> destination,
            CancellationToken ct)
        {
            if (!map.TryGetValue(request.Key, out var list)) return new(InputStatus.NotFound);
            var extent = list[candidate];
            if (extent.Length != request.RawLength || RandomAccess.GetLength(handle) != length)
                return new(InputStatus.Corrupt);
            int read = 0;
            while (read < destination.Length)
            {
                ct.ThrowIfCancellationRequested();
                int n = await RandomAccess.ReadAsync(handle, destination[read..], extent.Offset + read, ct)
                    .ConfigureAwait(false);
                if (n == 0) return new(InputStatus.Corrupt);
                read += n;
            }
            if (RandomAccess.GetLength(handle) != length) return new(InputStatus.Corrupt);
            return new(InputStatus.Supplied, read, candidate + 1 < list.Count);
        }
        return new(kind, ReadAt);
    }
}

internal sealed class RestoreInputs
{
    private readonly RestoreInput[] _inputs;
    private readonly Action<InputObservation>? _observe;
    private readonly bool _recoverCorrupt;
    private readonly bool _recoverUnavailable;

    internal RestoreInputs(ReadOnlySpan<RestoreInput> inputs, Action<InputObservation>? observe = null,
        bool recoverCorrupt = false, bool recoverUnavailable = false)
    {
        if (inputs.Length > 8) throw new ArgumentOutOfRangeException(nameof(inputs));
        if ((recoverCorrupt || recoverUnavailable) && observe == null)
            throw new ArgumentException("Fallback requires an explicit observation sink.", nameof(observe));
        _inputs = inputs.ToArray();
        foreach (var input in _inputs)
            if (input?.Read == null || !Enum.IsDefined(input.Kind))
                throw new ArgumentException("Invalid reconstruction input.", nameof(inputs));
        _observe = observe;
        _recoverCorrupt = recoverCorrupt;
        _recoverUnavailable = recoverUnavailable;
    }

    internal async ValueTask<(byte[]? Bytes, InputStatus Status)> ResolveAsync(RestoreRequest request,
        CancellationToken ct)
    {
        if (request.Key.HashSuite == null || request.RawLength is <= 0 or > VerifiedPackSession.WindowBytes)
            throw new InvalidDataException("Invalid input request.");
        var deferred = InputStatus.NotFound;
        for (int i = 0; i < _inputs.Length; i++)
        {
            var input = _inputs[i];
            for (int attempt = 0; attempt < RestoreInput.MaximumAttempts; attempt++)
            {
                ct.ThrowIfCancellationRequested();
                byte[] received = new byte[request.RawLength];
                InputRead result;
                Exception? failure = null;
                try
                {
                    result = await input.Read(request, attempt, received, ct).ConfigureAwait(false);
                    ct.ThrowIfCancellationRequested();
                }
                catch (OperationCanceledException)
                {
                    Report(InputStatus.Cancelled);
                    throw;
                }
                catch (Exception error) when (error is InvalidDataException or IOException or
                    TimeoutException or UnauthorizedAccessException)
                {
                    ct.ThrowIfCancellationRequested();
                    failure = error;
                    result = new(error switch
                    {
                        InvalidDataException => InputStatus.Corrupt,
                        TimeoutException => InputStatus.Unavailable,
                        _ => InputStatus.Failed
                    });
                }

                byte[]? verified = null;
                var status = result.Status;
                if (status == InputStatus.Supplied)
                {
                    // Input code may retain its destination. Verify the same
                    // private snapshot that will be used to serve every slice.
                    status = InputStatus.Corrupt;
                    if (result.Written == request.RawLength)
                    {
                        var snapshot = (byte[])received.Clone();
                        if (ChunkDigest.Hash(request.Key.HashSuite, snapshot).Value.FixedTimeEquals(request.Key.ChunkId.Value))
                        {
                            status = InputStatus.Verified;
                            verified = snapshot;
                        }
                    }
                }
                else if (status == InputStatus.Verified || !Enum.IsDefined(status) ||
                    result.Written != 0 || result.More)
                    throw new InvalidDataException("Invalid source result.");

                Report(status);
                ct.ThrowIfCancellationRequested();
                switch (status)
                {
                    case InputStatus.Verified: return (verified!, status);
                    case InputStatus.Cancelled: throw new OperationCanceledException(ct);
                    case InputStatus.Failed: throw new IOException("Permanent reconstruction input failure.", failure);
                    case InputStatus.Unavailable when !_recoverUnavailable:
                        throw new TimeoutException("Reconstruction input unavailable.", failure);
                    case InputStatus.Corrupt when !_recoverCorrupt:
                        throw new InvalidDataException("Corrupt reconstruction input.", failure);
                    case InputStatus.Corrupt:
                    case InputStatus.Unavailable when deferred != InputStatus.Corrupt:
                        deferred = status;
                        break;
                }
                if (!result.More) break;
                if (attempt + 1 == RestoreInput.MaximumAttempts)
                    throw new InvalidDataException("Too many reconstruction candidates.");

                void Report(InputStatus outcome) => _observe?.Invoke(new(input.Kind, i, attempt, request, outcome));
            }
        }
        return (null, deferred);
    }
}
