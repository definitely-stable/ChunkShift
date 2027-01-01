using ChunkShift.Patching.Format;
using ChunkShift.Patching.Hashing;
using ChunkShift.Primitives;

namespace ChunkShift.Patching.IO;

/// <summary>
/// Sequential, non-seeking reader over a CSP v1 stream that holds back the
/// final 64 bytes (<c>TRAILER</c>) so the section walk knows where the logical
/// body ends, while streaming the running patch <c>FileDigest</c> in O(1)
/// memory.
/// </summary>
/// <remarks>
/// <para>
/// The caller owns the underlying patch stream; disposing this source releases
/// only its incremental hashers and never disposes the caller's stream.
/// </para>
/// <para>
/// Because the embedded <c>TCSM</c> declares the patch <see cref="HashSuiteId"/>
/// and Core's public <see cref="ManifestReader"/> reveals that suite only at the
/// end of <c>TCSM</c>, this source hashes <c>PREAMBLE</c> and <c>TCSM</c> under
/// both registered v1 suites simultaneously and drops the unused hasher as soon
/// as <see cref="SelectHashSuite"/> is called. This avoids buffering an
/// arbitrarily large <c>TCSM</c> prefix in memory.
/// </para>
/// </remarks>
internal sealed class ForwardPatchSource : IDisposable
{
    private const int ReadChunkBytes = 64 * 1024;
    private const int BufferSize = ReadChunkBytes + CspFormat.TrailerSize;
    private const int CompactThreshold = 4 * 1024;
    private const string ByteCountMessage =
        "The CSP patch stream returned a byte count outside the Stream contract.";

    private readonly Stream _patch;
    private readonly byte[] _buffer = new byte[BufferSize];
    private int _head;
    private int _tail;
    private bool _eof;

    private DigestMode _digestMode = DigestMode.Dual;
    private IncrementalPatchHash? _blake3;
    private IncrementalPatchHash? _sha256;
    private IncrementalPatchHash? _activeDigest;
    private bool _disposed;

    internal ForwardPatchSource(Stream patch)
    {
        _patch = patch;
        _blake3 = PatchHashing.CreateIncremental(HashSuiteIds.Blake3256V1);
        _sha256 = PatchHashing.CreateIncremental(HashSuiteIds.Sha256V1);
    }

    /// <summary>
    /// Gets the number of logical bytes (strictly preceding the 64-byte
    /// <c>TRAILER</c>) delivered or skipped so far.
    /// </summary>
    internal ulong LogicalPosition { get; private set; }

    /// <summary>
    /// Pins the running <c>FileDigest</c> to <paramref name="hashSuite"/> and
    /// disposes the unused hasher. Unknown suites disable digesting so the walk
    /// can finish before Stage B reports <see cref="NotSupportedException"/>.
    /// </summary>
    internal void SelectHashSuite(HashSuiteId hashSuite)
    {
        if (_digestMode != DigestMode.Dual)
        {
            return;
        }

        if (hashSuite == HashSuiteIds.Blake3256V1)
        {
            _activeDigest = _blake3;
            _blake3 = null;
            _sha256?.Dispose();
            _sha256 = null;
            _digestMode = DigestMode.Single;
            return;
        }

        if (hashSuite == HashSuiteIds.Sha256V1)
        {
            _activeDigest = _sha256;
            _sha256 = null;
            _blake3?.Dispose();
            _blake3 = null;
            _digestMode = DigestMode.Single;
            return;
        }

        DisableDigest();
    }

    /// <summary>
    /// Releases all incremental hashers when <c>TCSM</c> fails before producing
    /// a usable <see cref="HashSuiteId"/>.
    /// </summary>
    internal void DisableDigest()
    {
        _digestMode = DigestMode.Disabled;
        _blake3?.Dispose();
        _blake3 = null;
        _sha256?.Dispose();
        _sha256 = null;
        _activeDigest?.Dispose();
        _activeDigest = null;
    }

    /// <summary>
    /// Finalizes the selected <c>FileDigest</c> after
    /// <see cref="DrainAndReadTrailerAsync"/> has consumed every logical byte.
    /// </summary>
    internal Hash256 FinalizeDigest() =>
        _activeDigest?.FinalizeHash()
        ?? throw new InvalidOperationException("No active patch digest hasher is selected.");

    /// <summary>
    /// Reads up to <paramref name="destination"/>.Length logical bytes, looping
    /// across short reads and returning fewer bytes only at logical EOF.
    /// </summary>
    internal async ValueTask<int> ReadAsync(
        Memory<byte> destination,
        CancellationToken cancellationToken)
    {
        int written = 0;

        while (written < destination.Length)
        {
            int available = (_tail - _head) - CspFormat.TrailerSize;

            if (available <= 0)
            {
                if (!await PullAsync(cancellationToken).ConfigureAwait(false))
                {
                    break;
                }

                continue;
            }

            int take = Math.Min(destination.Length - written, available);
            ReadOnlySpan<byte> slice = _buffer.AsSpan(_head, take);
            slice.CopyTo(destination.Span.Slice(written, take));
            Observe(slice);
            _head += take;
            LogicalPosition += (ulong)take;
            written += take;
        }

        return written;
    }

    /// <summary>
    /// Reads at least one logical byte into <paramref name="destination"/>, or
    /// returns zero at logical EOF.
    /// </summary>
    internal async ValueTask<int> ReadSomeAsync(
        Memory<byte> destination,
        CancellationToken cancellationToken)
    {
        if (destination.IsEmpty)
        {
            return 0;
        }

        while (true)
        {
            int available = (_tail - _head) - CspFormat.TrailerSize;

            if (available > 0)
            {
                int take = Math.Min(destination.Length, available);
                ReadOnlySpan<byte> slice = _buffer.AsSpan(_head, take);
                slice.CopyTo(destination.Span[..take]);
                Observe(slice);
                _head += take;
                LogicalPosition += (ulong)take;
                return take;
            }

            if (!await PullAsync(cancellationToken).ConfigureAwait(false))
            {
                return 0;
            }
        }
    }

    /// <summary>
    /// Skips up to <paramref name="count"/> logical bytes in O(1) memory while
    /// feeding the running <c>FileDigest</c>. Returns fewer than
    /// <paramref name="count"/> only at logical EOF.
    /// </summary>
    internal async ValueTask<ulong> SkipAsync(
        ulong count,
        CancellationToken cancellationToken)
    {
        ulong skipped = 0;

        while (skipped < count)
        {
            int available = (_tail - _head) - CspFormat.TrailerSize;

            if (available <= 0)
            {
                if (!await PullAsync(cancellationToken).ConfigureAwait(false))
                {
                    break;
                }

                continue;
            }

            int take = (int)Math.Min((ulong)available, count - skipped);
            ReadOnlySpan<byte> slice = _buffer.AsSpan(_head, take);
            Observe(slice);
            _head += take;
            LogicalPosition += (ulong)take;
            skipped += (ulong)take;
        }

        return skipped;
    }

    /// <summary>
    /// Skips up to <paramref name="count"/> logical bytes in O(1) memory while
    /// updating both the running <c>FileDigest</c> and a section CRC-32C state.
    /// </summary>
    internal async ValueTask<(ulong Skipped, uint CrcState)> SkipWithCrcAsync(
        ulong count,
        uint crcState,
        CancellationToken cancellationToken)
    {
        ulong skipped = 0;

        while (skipped < count)
        {
            int available = (_tail - _head) - CspFormat.TrailerSize;

            if (available <= 0)
            {
                if (!await PullAsync(cancellationToken).ConfigureAwait(false))
                {
                    break;
                }

                continue;
            }

            int take = (int)Math.Min((ulong)available, count - skipped);
            ReadOnlySpan<byte> slice = _buffer.AsSpan(_head, take);
            Observe(slice);
            crcState = Crc32C.Append(crcState, slice);
            _head += take;
            LogicalPosition += (ulong)take;
            skipped += (ulong)take;
        }

        return (skipped, crcState);
    }

    /// <summary>
    /// Returns whether no logical bytes remain before the held-back 64-byte
    /// <c>TRAILER</c>.
    /// </summary>
    internal async ValueTask<bool> AtLogicalEndAsync(CancellationToken cancellationToken)
    {
        while ((_tail - _head) <= CspFormat.TrailerSize &&
            await PullAsync(cancellationToken).ConfigureAwait(false))
        {
        }

        return (_tail - _head) <= CspFormat.TrailerSize;
    }

    /// <summary>
    /// Drains any remaining logical bytes to physical EOF (feeding the running
    /// <c>FileDigest</c>) and returns the total physical byte length together
    /// with the held-back tail bytes (at most 64).
    /// </summary>
    internal async ValueTask<(ulong PhysicalLength, byte[] Trailer)> DrainAndReadTrailerAsync(
        CancellationToken cancellationToken)
    {
        while (true)
        {
            int available = (_tail - _head) - CspFormat.TrailerSize;

            if (available > 0)
            {
                ReadOnlySpan<byte> slice = _buffer.AsSpan(_head, available);
                Observe(slice);
                _head += available;
                LogicalPosition += (ulong)available;
                continue;
            }

            if (!await PullAsync(cancellationToken).ConfigureAwait(false))
            {
                break;
            }
        }

        int tailLength = _tail - _head;
        var trailer = new byte[tailLength];
        _buffer.AsSpan(_head, tailLength).CopyTo(trailer);
        return (checked(LogicalPosition + (ulong)tailLength), trailer);
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        DisableDigest();
    }

    private async ValueTask<bool> PullAsync(CancellationToken cancellationToken)
    {
        if (_eof)
        {
            return false;
        }

        if (_head > 0 && (_buffer.Length - _tail) < CompactThreshold)
        {
            int remaining = _tail - _head;
            if (remaining > 0)
            {
                Buffer.BlockCopy(_buffer, _head, _buffer, 0, remaining);
            }

            _head = 0;
            _tail = remaining;
        }

        int space = _buffer.Length - _tail;
        cancellationToken.ThrowIfCancellationRequested();
        int read = await _patch
            .ReadAsync(_buffer.AsMemory(_tail, space), cancellationToken)
            .ConfigureAwait(false);

        if ((uint)read > (uint)space)
        {
            throw new InvalidOperationException(ByteCountMessage);
        }

        if (read == 0)
        {
            _eof = true;
            return false;
        }

        _tail += read;
        return true;
    }

    private void Observe(ReadOnlySpan<byte> data)
    {
        switch (_digestMode)
        {
            case DigestMode.Dual:
                _blake3!.Append(data);
                _sha256!.Append(data);
                break;

            case DigestMode.Single:
                _activeDigest!.Append(data);
                break;
        }
    }

    private enum DigestMode
    {
        Dual,
        Single,
        Disabled,
    }
}

/// <summary>
/// Forward-only bounded substream exposing at most <c>length</c> logical bytes
/// from a <see cref="ForwardPatchSource"/>, optionally teeing consumed bytes
/// into a <see cref="TcsmCaptureBuffer"/> for non-boundary re-chunk checks.
/// </summary>
internal sealed class BoundedForwardSectionStream : Stream
{
    private readonly ForwardPatchSource _source;
    private readonly TcsmCaptureBuffer? _capture;
    private ulong _remaining;

    internal BoundedForwardSectionStream(
        ForwardPatchSource source,
        ulong length,
        TcsmCaptureBuffer? capture)
    {
        _source = source;
        _remaining = length;
        _capture = capture;
    }

    /// <summary>Gets the number of bytes actually consumed from the underlying source.</summary>
    internal ulong BytesConsumed { get; private set; }

    /// <summary>
    /// Gets whether the underlying source reached logical EOF before the
    /// declared section length was satisfied (rule 7).
    /// </summary>
    internal bool HitPrematureEof { get; private set; }

    public override bool CanRead => true;

    public override bool CanSeek => false;

    public override bool CanWrite => false;

    public override long Length => throw new NotSupportedException();

    public override long Position
    {
        get => throw new NotSupportedException();
        set => throw new NotSupportedException();
    }

    public override async ValueTask<int> ReadAsync(
        Memory<byte> buffer,
        CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();

        if (_remaining == 0 || buffer.IsEmpty)
        {
            return 0;
        }

        int requested = (int)Math.Min((ulong)buffer.Length, _remaining);
        int read = await _source
            .ReadSomeAsync(buffer[..requested], cancellationToken)
            .ConfigureAwait(false);

        if (read == 0)
        {
            HitPrematureEof = true;
            return 0;
        }

        BytesConsumed += (ulong)read;
        _remaining -= (ulong)read;

        if (_capture is not null)
        {
            await _capture
                .WriteAsync(buffer[..read], cancellationToken)
                .ConfigureAwait(false);
        }

        return read;
    }

    public override Task<int> ReadAsync(
        byte[] buffer,
        int offset,
        int count,
        CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(buffer);

        return ReadAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();
    }

    public override int Read(byte[] buffer, int offset, int count) =>
        throw new NotSupportedException("BoundedForwardSectionStream supports asynchronous reads only.");

    public override void Flush()
    {
    }

    public override long Seek(long offset, SeekOrigin origin) =>
        throw new NotSupportedException();

    public override void SetLength(long value) =>
        throw new NotSupportedException();

    public override void Write(byte[] buffer, int offset, int count) =>
        throw new NotSupportedException();
}

/// <summary>
/// Bounded replay buffer for embedded <c>TCSM</c> bytes when a non-boundary
/// re-chunk check (<see cref="Application.ChunkingCheck.Sequential"/> or
/// <see cref="Application.ChunkingCheck.Overlapped"/>) needs to re-read the
/// manifest on a non-seekable patch stream. Keeps small manifests in memory up
/// to <see cref="SpillThresholdBytes"/> and spills larger ones to a private
/// temporary file in the system temp directory.
/// </summary>
internal sealed class TcsmCaptureBuffer : IAsyncDisposable
{
    private const int SpillThresholdBytes = 1024 * 1024;
    private const int FileBufferBytes = 64 * 1024;

    private MemoryStream? _memory = new();
    private FileStream? _file;
    private string? _filePath;
    private bool _disposed;

    internal async ValueTask WriteAsync(
        ReadOnlyMemory<byte> bytes,
        CancellationToken cancellationToken)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);

        if (_file is not null)
        {
            await _file.WriteAsync(bytes, cancellationToken).ConfigureAwait(false);
            return;
        }

        if (_memory!.Length + bytes.Length <= SpillThresholdBytes)
        {
            _memory.Write(bytes.Span);
            return;
        }

        // Spill to a private temp file outside the destination directory so RAM
        // stays bounded even for very large embedded manifests.
        string path = Path.Combine(
            Path.GetTempPath(),
            $"chunkshift-tcsm-{Guid.NewGuid():N}.tmp");
        var file = new FileStream(
            path,
            new FileStreamOptions
            {
                Mode = FileMode.CreateNew,
                Access = FileAccess.ReadWrite,
                Share = FileShare.None,
                BufferSize = FileBufferBytes,
                Options = FileOptions.Asynchronous | FileOptions.DeleteOnClose,
            });

        try
        {
            if (_memory.Length > 0)
            {
                _memory.Position = 0;
                await _memory.CopyToAsync(file, cancellationToken).ConfigureAwait(false);
            }

            await file.WriteAsync(bytes, cancellationToken).ConfigureAwait(false);
        }
        catch
        {
            await file.DisposeAsync().ConfigureAwait(false);
            TryDelete(path);
            throw;
        }

        _file = file;
        _filePath = path;
        _memory.Dispose();
        _memory = null;
    }

    /// <summary>
    /// Opens a readable stream positioned at the start of the captured
    /// <c>TCSM</c> bytes. Caller must not dispose the returned stream before
    /// finishing, and this buffer must remain alive until the reader completes.
    /// </summary>
    internal Stream OpenReadStream()
    {
        ObjectDisposedException.ThrowIf(_disposed, this);

        if (_file is not null)
        {
            _file.Position = 0;
            return new NonDisposingStreamView(_file);
        }

        _memory!.Position = 0;
        return new NonDisposingStreamView(_memory);
    }

    public async ValueTask DisposeAsync()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        _memory?.Dispose();
        _memory = null;

        if (_file is not null)
        {
            try
            {
                await _file.DisposeAsync().ConfigureAwait(false);
            }
            finally
            {
                _file = null;
                if (_filePath is not null)
                {
                    TryDelete(_filePath);
                    _filePath = null;
                }
            }
        }
    }

    private static void TryDelete(string path)
    {
        try
        {
            File.Delete(path);
        }
        catch (IOException)
        {
        }
        catch (UnauthorizedAccessException)
        {
        }
    }

    private sealed class NonDisposingStreamView(Stream inner) : Stream
    {
        public override bool CanRead => inner.CanRead;
        public override bool CanSeek => inner.CanSeek;
        public override bool CanWrite => false;
        public override long Length => inner.Length;
        public override long Position
        {
            get => inner.Position;
            set => inner.Position = value;
        }

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count) =>
            inner.Read(buffer, offset, count);

        public override int Read(Span<byte> buffer) => inner.Read(buffer);

        public override ValueTask<int> ReadAsync(
            Memory<byte> buffer,
            CancellationToken cancellationToken = default) =>
            inner.ReadAsync(buffer, cancellationToken);

        public override Task<int> ReadAsync(
            byte[] buffer,
            int offset,
            int count,
            CancellationToken cancellationToken) =>
            inner.ReadAsync(buffer, offset, count, cancellationToken);

        public override long Seek(long offset, SeekOrigin origin) =>
            inner.Seek(offset, origin);

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) =>
            throw new NotSupportedException();
    }
}
