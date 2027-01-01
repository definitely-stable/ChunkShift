using ChunkShift.Primitives;

namespace ChunkShift.Repository;

/// <summary>Two independent ceilings on retained entries and private array payloads. Zero disables reuse.</summary>
internal readonly record struct VerificationBudget(int MaxEntries, int MaxBytes)
{
    internal void Validate()
    {
        ArgumentOutOfRangeException.ThrowIfNegative(MaxEntries);
        ArgumentOutOfRangeException.ThrowIfNegative(MaxBytes);
    }
}

/// <summary>Storage namespace plus exact object key, and a provider-issued immutable version.</summary>
internal readonly record struct RemoteObjectVersion(string ObjectName, string Version);

/// <summary>
/// A single consumer of one fully verified pack in one generation. Only exact
/// re-reads of previously checked representations can reuse logical verification.
/// No cached buffer or file handle is shared with the caller.
/// </summary>
internal sealed partial class VerifiedPackSession : IDisposable
{
    // One descriptor and one immutable index give each ordinal exactly one interpretation.
    private readonly record struct Frame(ChunkObjectKey Key, int Ordinal, long Offset, int RawLength,
        int StoredLength, uint Crc32C, ushort Encoding);
    private sealed record Entry(Frame Frame, byte[] Stored, byte[]? Decoded)
    {
        internal long Charge => Stored.LongLength + (Decoded?.LongLength ?? 0);
    }

    private sealed class Lease(FileStream file, Func<ChunkObjectKey, CancellationToken, Frame> locate,
        Func<CancellationToken, Task> scrub, VerificationBudget budget, bool acceleratedCrc,
        Func<Frame, byte[], byte[]>? decodeAndVerify = null, Action? beforeAdmission = null)
    {
        internal readonly FileStream File = file;
        internal readonly Func<ChunkObjectKey, CancellationToken, Frame> Locate = locate;
        internal readonly Func<CancellationToken, Task> Scrub = scrub;
        internal readonly Func<Frame, byte[], byte[]>? DecodeAndVerify = decodeAndVerify;
        internal readonly Action? BeforeAdmission = beforeAdmission;
        internal readonly bool AcceleratedCrc = acceleratedCrc;
        internal readonly Dictionary<int, Entry> Entries = [];
        private readonly Queue<int> _order = [];
        internal long RetainedBytes { get; private set; }

        internal void Remember(Frame frame, byte[] stored, byte[] raw)
        {
            long charge = stored.LongLength + (frame.Encoding == 0 ? 0 : raw.LongLength);
            if (budget.MaxEntries == 0 || budget.MaxBytes == 0 || charge > budget.MaxBytes) return;
            byte[]? witness = null;
            while (Entries.Count >= budget.MaxEntries || charge > budget.MaxBytes - RetainedBytes)
            {
                Entries.Remove(_order.Dequeue(), out var retired);
                RetainedBytes -= retired!.Charge;
                // This lease has one consumer. Only reuse a fully detached private
                // witness, never a caller's output or a still-indexed buffer.
                byte[] candidate = retired.Decoded ?? retired.Stored;
                if (candidate.Length == raw.Length) witness = candidate;
            }

            // Overwrite the complete array before assigning a new identity. The
            // caller owns raw. A compressed stored array can be transferred as-is.
            witness ??= new byte[raw.Length];
            raw.AsSpan().CopyTo(witness);
            var proof = frame.Encoding == 0
                ? new Entry(frame, witness, null)
                : new Entry(frame, stored, witness);
            Entries.Add(frame.Ordinal, proof);
            _order.Enqueue(frame.Ordinal);
            RetainedBytes += charge;
        }
    }

    private Lease? _lease;
    private int _busy;
    internal Hash256 Generation { get; }
    internal Hash256 PackId { get; }
    internal Hash256 PackDigest { get; }
    internal RemoteObjectVersion? Remote { get; }
    private long PhysicalBytes { get; }
    internal long Hits { get; private set; }
    internal long VerifiedBytes { get; private set; }
    internal long AvoidedBytes { get; private set; }
    internal int Count => _lease?.Entries.Count ?? 0;
    internal long RetainedBytes => _lease?.RetainedBytes ?? 0;
    internal bool IsClosed => Volatile.Read(ref _lease) == null;

    private VerifiedPackSession(Lease lease, Hash256 generation, Hash256 packId, Hash256 digest,
        long physicalBytes, RemoteObjectVersion? remote = null) =>
        (_lease, Generation, PackId, PackDigest, PhysicalBytes, Remote) =
        (lease, generation, packId, digest, physicalBytes, remote);

    // FileShare and filesystem metadata are not integrity proofs. Avoid a user-space
    // read buffer that could satisfy a repeat from data preceding an in-place write.
    private static FileStream OpenFile(string path) => new(path, FileMode.Open, FileAccess.Read,
        FileShare.Read, 1, FileOptions.Asynchronous | FileOptions.RandomAccess);

    internal static Task<VerifiedPackSession> OpenLocalAsync(string path, Hash256 generation,
        RawPackDescriptor expected, RawPackReadLimits limits, VerificationBudget budget,
        Action? beforeAdmission = null, CancellationToken ct = default) =>
        OpenRawAsync(path, generation, expected, limits, budget, null, beforeAdmission, ct);

    // A mutable path never gets a lease. Reopen and verify the whole object per request.
    internal static async Task<byte[]> ReadExternalAsync(string path, Hash256 generation,
        RawPackDescriptor expected, RawPackReadLimits limits, ChunkObjectKey key, int expectedLength,
        CancellationToken ct = default)
    {
        using var session = await OpenLocalAsync(path, generation, expected, limits, default, ct: ct)
            .ConfigureAwait(false);
        return await session.ReadAsync(key, expectedLength, ct).ConfigureAwait(false);
    }

    // Only for a complete staged download. No ETag, URL or partial-response promotion.
    internal static Task<VerifiedPackSession> OpenDownloadedAsync(string path, Hash256 generation,
        RawPackDescriptor expected, RawPackReadLimits limits, VerificationBudget budget,
        RemoteObjectVersion requested, RemoteObjectVersion observed, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        if (string.IsNullOrWhiteSpace(requested.ObjectName) || string.IsNullOrWhiteSpace(requested.Version) ||
            requested.Version == "null" || requested != observed)
            throw new InvalidDataException("A matching immutable object version is required.");
        return OpenRawAsync(path, generation, expected, limits, budget, requested, null, ct);
    }

    private static async Task<VerifiedPackSession> OpenRawAsync(string path, Hash256 generation,
        RawPackDescriptor expected, RawPackReadLimits limits, VerificationBudget budget,
        RemoteObjectVersion? remote, Action? beforeAdmission, CancellationToken ct)
    {
        budget.Validate();
        ct.ThrowIfCancellationRequested();
        var file = OpenFile(path);
        try
        {
            Task<VerifiedRawPack> Verify(CancellationToken token) =>
                RawPackReader.VerifyWithCrcAsync(file, limits, true, expected, token);
            var pack = await Verify(ct).ConfigureAwait(false);
            Frame Locate(ChunkObjectKey key, CancellationToken token)
            {
                token.ThrowIfCancellationRequested();
                if (!pack.TryLocate(key, out var item)) throw new KeyNotFoundException("Missing pack entry.");
                if (item.Length > Array.MaxLength) throw new InvalidDataException("Frame cannot be materialized.");
                return new(key, item.Ordinal, item.Offset, (int)item.Length, (int)item.Length, item.Crc32C, 0);
            }

            ct.ThrowIfCancellationRequested();
            return new(new(file, Locate, Verify, budget, true, beforeAdmission: beforeAdmission), generation,
                expected.PackId.Value, expected.PackDigest.Value, expected.PhysicalBytes, remote);
        }
        catch
        {
            file.Dispose();
            throw;
        }
    }

    private Lease Enter()
    {
        var lease = Volatile.Read(ref _lease) ?? throw new ObjectDisposedException(nameof(VerifiedPackSession));
        if (Interlocked.CompareExchange(ref _busy, 1, 0) != 0)
            throw new InvalidOperationException("Use separate pack sessions for concurrent readers.");
        return lease;
    }

    internal async ValueTask<byte[]> ReadAsync(ChunkObjectKey key, int expectedLength, CancellationToken ct = default)
    {
        var lease = Enter();
        try
        {
            ct.ThrowIfCancellationRequested();
            var frame = lease.Locate(key, ct);
            if (frame.Key != key || frame.RawLength != expectedLength)
                throw new InvalidDataException("Unexpected logical key or length.");

            CheckExtent(lease);
            var stored = new byte[frame.StoredLength];
            await RawPackReader.ReadAtAsync(lease.File, frame.Offset, stored, ct).ConfigureAwait(false);
            CheckExtent(lease);
            if (lease.Entries.TryGetValue(frame.Ordinal, out var proof))
            {
                if (proof.Frame != frame || !stored.AsSpan().SequenceEqual(proof.Stored))
                    throw new InvalidDataException($"Changed physical frame {frame.Ordinal} in pack {PackId.ToHexLower()}.");
                // The exact same representation passed CRC, decode and logical verification.
                byte[] result = proof.Decoded == null ? stored : (byte[])proof.Decoded.Clone();
                CheckCompletion(ct);
                ++Hits;
                AvoidedBytes += frame.RawLength;
                return result;
            }

            if (~RawPackCrc32C.Append(uint.MaxValue, stored, lease.AcceleratedCrc) != frame.Crc32C)
                throw new InvalidDataException($"Frame {frame.Ordinal} failed CRC32C in pack {PackId.ToHexLower()}.");
            byte[] raw;
            if (frame.Encoding == 0)
            {
                if (stored.Length != frame.RawLength ||
                    !ChunkDigest.Hash(key.HashSuite, stored).Value.FixedTimeEquals(key.ChunkId.Value))
                    throw new InvalidDataException("Raw frame logical digest mismatch.");
                raw = stored;
            }
            else
            {
                raw = lease.DecodeAndVerify?.Invoke(frame, stored) ??
                    throw new InvalidDataException("Unsupported frame encoding.");
            }
            lease.BeforeAdmission?.Invoke();
            CheckCompletion(ct);
            lease.Remember(frame, stored, raw);
            CheckCompletion(ct);
            VerifiedBytes += raw.LongLength;
            return raw;
        }
        catch
        {
            Dispose();
            throw;
        }
        finally { Volatile.Write(ref _busy, 0); }
    }

    private void CheckExtent(Lease lease)
    {
        if (lease.File.Length != PhysicalBytes) throw new InvalidDataException("Pack length changed.");
    }

    private void CheckCompletion(CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        ObjectDisposedException.ThrowIf(IsClosed, this);
    }

    // Always re-read the complete physical object. Any failure revokes the whole lease.
    internal async Task ScrubAsync(CancellationToken ct = default)
    {
        var lease = Enter();
        try
        {
            await lease.Scrub(ct).ConfigureAwait(false);
            CheckCompletion(ct);
        }
        catch
        {
            Dispose();
            throw;
        }
        finally { Volatile.Write(ref _busy, 0); }
    }

    public void Dispose() => Interlocked.Exchange(ref _lease, null)?.File.Dispose();
}
