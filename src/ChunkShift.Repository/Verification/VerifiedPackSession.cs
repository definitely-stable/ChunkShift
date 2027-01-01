using ChunkShift.Primitives;

namespace ChunkShift.Repository;

/// <summary>Two independent ceilings on retained entries and private array payloads. Zero disables reuse.</summary>
internal readonly record struct VerificationBudget(int MaxEntries, int MaxBytes, bool ProtectRepeated = false)
{
    internal void Validate()
    {
        ArgumentOutOfRangeException.ThrowIfNegative(MaxEntries);
        ArgumentOutOfRangeException.ThrowIfNegative(MaxBytes);
    }
}

/// <summary>Storage namespace plus exact object key, and a provider-issued immutable version.</summary>
internal readonly record struct RemoteObjectVersion(string ObjectName, string Version);

// From one immutable index. An ordinal is meaningful only within that identity.
internal readonly record struct StoredFrame(ChunkObjectKey Key, int Ordinal, long Offset, int RawLength,
    int StoredLength, uint Crc32C, ushort Encoding)
{
    internal void VerifyStored(Hash256 id, ReadOnlySpan<byte> stored, bool accelerated)
    {
        if (stored.Length != StoredLength) throw new InvalidDataException("Incomplete stored frame.");
        if (~RawPackCrc32C.Append(uint.MaxValue, stored, accelerated) != Crc32C)
            throw new InvalidDataException($"Frame {Ordinal} failed CRC32C in pack {id.ToHexLower()}.");
        if (Encoding == 0 && (stored.Length != RawLength ||
            !ChunkDigest.Hash(Key.HashSuite, stored).Value.FixedTimeEquals(Key.ChunkId.Value)))
            throw new InvalidDataException("Raw frame logical digest mismatch.");
    }
}

/// <summary>
/// A single consumer of one fully verified pack in one generation. Only exact
/// re-reads of previously checked representations can reuse logical verification.
/// No cached buffer or file handle is shared with the caller.
/// </summary>
internal sealed partial class VerifiedPackSession : IDisposable
{
    private sealed class Entry(StoredFrame frame, byte[] stored, byte[]? decoded)
    {
        internal readonly StoredFrame Frame = frame;
        internal readonly byte[] Stored = stored;
        internal readonly byte[]? Decoded = decoded;
        internal byte PointHits;
        internal long Charge => Stored.LongLength + (Decoded?.LongLength ?? 0);
    }

    private interface IFrameDecoder : IDisposable
    {
        void Verify(StoredFrame frame, ReadOnlySpan<byte> stored, Span<byte> decoded);
    }

    private sealed class Lease(FileStream file, Func<ChunkObjectKey, CancellationToken, StoredFrame> locate,
        Func<CancellationToken, Task> scrub, VerificationBudget budget, bool acceleratedCrc,
        IFrameDecoder? decoder = null, Action? beforeAdmission = null,
        Func<RestoreRequest[], CancellationToken, StoredFrame[]>? locateBatch = null) : IDisposable
    {
        internal readonly FileStream File = file;
        internal readonly Func<ChunkObjectKey, CancellationToken, StoredFrame> Locate = locate;
        internal readonly Func<CancellationToken, Task> Scrub = scrub;
        internal readonly Func<RestoreRequest[], CancellationToken, StoredFrame[]>? LocateBatch = locateBatch;
        internal readonly bool CanAdmit = budget.MaxEntries > 0 && budget.MaxBytes > 0;
        internal readonly bool ProtectRepeated = budget.ProtectRepeated;
        internal readonly Action? BeforeAdmission = beforeAdmission;
        internal readonly bool AcceleratedCrc = acceleratedCrc;
        internal readonly Dictionary<int, Entry> Entries = [];
        private readonly Queue<int> _order = [];
        private int _deferred = -1;
        internal long RetainedBytes { get; private set; }

        internal void Decode(StoredFrame frame, ReadOnlySpan<byte> stored, Span<byte> decoded)
        {
            if (decoder == null) throw new InvalidDataException("Unsupported frame encoding.");
            decoder.Verify(frame, stored, decoded);
        }

        internal long Remember(StoredFrame frame, ReadOnlySpan<byte> stored, ReadOnlySpan<byte> raw,
            byte[]? pointStorage)
        {
            long charge = (long)stored.Length + (frame.Encoding == 0 ? 0 : raw.Length);
            if (!CanAdmit || charge > budget.MaxBytes) return 0;
            // Online calls lack window lookahead. Under pressure, repeatedly
            // used FIFO heads can defer a one-off miss. A second request for
            // the deferred ordinal wins, and a cold scan drains the credits.
            // These counters never authorize a hit or suppress verification.
            if (ProtectRepeated && pointStorage != null && _order.Count != 0 &&
                (Entries.Count >= budget.MaxEntries || charge > budget.MaxBytes - RetainedBytes))
            {
                var oldest = Entries[_order.Peek()];
                if (oldest.PointHits > 1 && _deferred != frame.Ordinal)
                {
                    --oldest.PointHits;
                    _deferred = frame.Ordinal;
                    return 0;
                }
            }
            _deferred = -1;
            byte[]? witness = null, encoded = null;
            while (Entries.Count >= budget.MaxEntries || charge > budget.MaxBytes - RetainedBytes)
            {
                Entries.Remove(_order.Dequeue(), out var retired);
                RetainedBytes -= retired!.Charge;
                // This lease has one consumer. Only reuse a fully detached private
                // witness, never a caller's output or a still-indexed buffer.
                byte[] candidate = retired.Decoded ?? retired.Stored;
                if (candidate.Length == raw.Length) witness = candidate;
                // The encoded and decoded arrays of a compressed entry are
                // distinct. A point miss already owns its encoded array.
                if (pointStorage == null && frame.Encoding != 0 && retired.Decoded != null &&
                    retired.Stored.Length == stored.Length)
                    encoded = retired.Stored;
            }

            // Overwrite the complete array before assigning a new identity. The
            // raw buffer may be handed to the caller or reused as scratch. Only a
            // detached private compressed array may be transferred as-is.
            witness ??= GC.AllocateUninitializedArray<byte>(raw.Length);
            raw.CopyTo(witness);
            if (encoded != null) stored.CopyTo(encoded);
            var proof = frame.Encoding == 0
                ? new Entry(frame, witness, null)
                : new Entry(frame, pointStorage ?? encoded ?? stored.ToArray(), witness);
            Entries.Add(frame.Ordinal, proof);
            _order.Enqueue(frame.Ordinal);
            RetainedBytes += charge;
            return charge;
        }

        public void Dispose()
        {
            try { decoder?.Dispose(); }
            finally { File.Dispose(); }
        }
    }

    private Lease? _lease;
    private const int Idle = 0, Busy = 1, Closed = 2;
    private int _state;
    internal Hash256 Generation { get; }
    internal Hash256 PackId { get; }
    internal Hash256 PackDigest { get; }
    internal RemoteObjectVersion? Remote { get; }
    private long PhysicalBytes { get; }
    internal long Hits { get; private set; }
    internal long VerifiedBytes { get; private set; }
    internal long AvoidedBytes { get; private set; }
    internal long AdmittedBytes { get; private set; }
    internal long StoredHashedBytes { get; private set; }
    internal long ReadOperations { get; private set; }
    internal int Count => _lease?.Entries.Count ?? 0;
    internal long RetainedBytes => _lease?.RetainedBytes ?? 0;
    internal bool IsClosed => Volatile.Read(ref _state) == Closed;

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
            StoredFrame Locate(ChunkObjectKey key, CancellationToken token)
            {
                token.ThrowIfCancellationRequested();
                if (!pack.TryLocate(key, out var item)) throw new KeyNotFoundException("Missing pack entry.");
                if (item.Length > Array.MaxLength) throw new InvalidDataException("StoredFrame cannot be materialized.");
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
        int state = Interlocked.CompareExchange(ref _state, Busy, Idle);
        ObjectDisposedException.ThrowIf(state == Closed, this);
        if (state != Idle) throw new InvalidOperationException("Use separate pack sessions for concurrent readers.");
        return _lease!;
    }

    // Dispose can race a user of the reusable decoder. Only the operation that
    // owns Busy may release that decoder, including on cancellation or failure.
    private void Exit()
    {
        if (Interlocked.CompareExchange(ref _state, Idle, Busy) == Closed) Release();
    }

    private void Release() => Interlocked.Exchange(ref _lease, null)?.Dispose();

    private async ValueTask ReadStoredAsync(Lease lease, long offset, Memory<byte> bytes, CancellationToken ct)
    {
        CheckExtent(lease);
        while (!bytes.IsEmpty)
        {
            CheckCompletion(ct);
            int read = await RandomAccess.ReadAsync(lease.File.SafeFileHandle, bytes, offset, ct).ConfigureAwait(false);
            if (read <= 0 || read > bytes.Length) throw new InvalidDataException("Truncated pack.");
            offset = checked(offset + read);
            bytes = bytes[read..];
            ++ReadOperations;
        }
        CheckExtent(lease);
        CheckCompletion(ct);
    }

    // A hit certifies the current representation only after exact comparison.
    // On a miss CRC precedes logical verification and, where needed, decode.
    private Entry? CheckStored(Lease lease, StoredFrame frame, ReadOnlySpan<byte> stored)
    {
        if (lease.Entries.TryGetValue(frame.Ordinal, out var proof))
        {
            if (proof.Frame != frame || !stored.SequenceEqual(proof.Stored))
                throw new InvalidDataException($"Changed physical frame {frame.Ordinal} in pack {PackId.ToHexLower()}.");
            return proof;
        }

        frame.VerifyStored(PackId, stored, lease.AcceleratedCrc);
        return null;
    }

    private void Complete(Lease lease, StoredFrame frame, ReadOnlySpan<byte> stored, ReadOnlySpan<byte> raw,
        bool hit, bool admit, CancellationToken ct, byte[]? pointStorage = null)
    {
        if (hit)
        {
            CheckCompletion(ct);
            ++Hits;
            AvoidedBytes += frame.RawLength;
            return;
        }

        lease.BeforeAdmission?.Invoke();
        CheckCompletion(ct);
        if (admit && lease.CanAdmit)
        {
            long admitted = lease.Remember(frame, stored, raw, pointStorage);
            CheckCompletion(ct);
            AdmittedBytes += admitted;
        }
        if (frame.Encoding != 0) StoredHashedBytes += frame.StoredLength;
        VerifiedBytes += raw.Length;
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

            var stored = GC.AllocateUninitializedArray<byte>(frame.StoredLength);
            await ReadStoredAsync(lease, frame.Offset, stored, ct).ConfigureAwait(false);
            var proof = CheckStored(lease, frame, stored);
            byte[] raw = stored;
            if (frame.Encoding != 0)
            {
                if (proof != null) raw = (byte[])proof.Decoded!.Clone();
                else
                {
                    raw = GC.AllocateUninitializedArray<byte>(frame.RawLength);
                    lease.Decode(frame, stored, raw);
                }
            }

            if (lease.ProtectRepeated && proof is { PointHits: < 8 }) ++proof.PointHits;
            Complete(lease, frame, stored, raw, proof != null, true, ct, stored);
            return raw;
        }
        catch
        {
            Dispose();
            throw;
        }
        finally { Exit(); }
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
        finally { Exit(); }
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref _state, Closed) == Idle) Release();
    }
}
