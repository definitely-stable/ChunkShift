#if NET11_0_OR_GREATER
using System.Buffers;
using System.IO.Compression;
#else
using System.Runtime.InteropServices;
using ZstdSharp;
using ZstdSharp.Unsafe;
#endif
using ChunkShift.Patching.Format;

namespace ChunkShift.Patching.Encoding;

/// <summary>
/// Decodes one CSP payload entry into a caller-provided destination
/// (docs/architecture/CSP-V1-CANDIDATE.md section 5).
/// </summary>
/// <remarks>
/// <para>
/// Encoding 0 copies the stored bytes; encoding 1 validates the frame envelope
/// with <see cref="ZstdFrameEnvelope"/> and decodes exactly one zstd frame,
/// optionally against raw dictionary content of named base chunks. Every other
/// encoding is unsupported (rule 16).
/// </para>
/// <para>
/// The decoder reuses one zstd context, never allocates from a size declared
/// by the stored bytes, and writes output only into the caller's destination
/// span, whose length is the target chunk length. It is not thread-safe and
/// must not be called after <see cref="Dispose"/>.
/// </para>
/// </remarks>
internal sealed class CspPayloadDecoder : IDisposable
{
    private const int MaximumWindowLog = 20;

#if NET11_0_OR_GREATER
    private ZstandardDecoder? _decoder;
    private byte[] _prefixBuffer = [];
#else
    private DecoderContext? _context;
#endif
    private bool _disposed;

    /// <summary>
    /// Reconstructs the entry's target chunk bytes into
    /// <paramref name="destination"/>.
    /// </summary>
    /// <param name="encoding">Payload encoding: 0 raw, 1 one zstd frame.</param>
    /// <param name="stored">Exactly the entry's stored bytes.</param>
    /// <param name="dictionary">
    /// Concatenated raw dictionary content of the entry's named base chunks, or
    /// an empty span for no dictionary.
    /// </param>
    /// <param name="destination">Destination of exactly the target chunk length.</param>
    /// <exception cref="ObjectDisposedException">The decoder has been disposed.</exception>
    /// <exception cref="NotSupportedException">The encoding is not implemented.</exception>
    /// <exception cref="InvalidOperationException">
    /// The stored bytes and the dictionary violate the codec's input contract:
    /// a raw entry whose stored length differs from the destination length, a
    /// raw entry that names a dictionary, or a dictionary that is unusable.
    /// The caller checks the CSP rules that produce these states first
    /// (rules 18 and 28); these are guards, not format checks.
    /// </exception>
    /// <exception cref="InvalidDataException">
    /// The stored bytes are not exactly one valid zstd frame for the target
    /// chunk length (rules 29 and 30).
    /// </exception>
    internal void Decode(
        byte encoding,
        ReadOnlySpan<byte> stored,
        ReadOnlySpan<byte> dictionary,
        Span<byte> destination)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);

        switch (encoding)
        {
            case CspFormat.EncodingRaw:
                DecodeRaw(stored, dictionary, destination);
                return;

            case CspFormat.EncodingZstd:
#if NET11_0_OR_GREATER
                DecodeZstdSpan(stored, dictionary, destination);
#else
                DecodeZstd(stored, dictionary, destination);
#endif
                return;

            default:
                throw new NotSupportedException(
                    $"CSP payload encoding {encoding} is not implemented.");
        }
    }

    /// <summary>
    /// Reconstructs the entry's target chunk bytes into
    /// <paramref name="destination"/> using a caller-owned dictionary memory
    /// slice without copying the dictionary.
    /// </summary>
    internal void Decode(
        byte encoding,
        ReadOnlySpan<byte> stored,
        ReadOnlyMemory<byte> dictionary,
        Span<byte> destination)
    {
#if NET11_0_OR_GREATER
        ObjectDisposedException.ThrowIf(_disposed, this);

        switch (encoding)
        {
            case CspFormat.EncodingRaw:
                DecodeRaw(stored, dictionary.Span, destination);
                return;

            case CspFormat.EncodingZstd:
                DecodeZstd(stored, dictionary, destination);
                return;

            default:
                throw new NotSupportedException(
                    $"CSP payload encoding {encoding} is not implemented.");
        }
#else
        Decode(encoding, stored, dictionary.Span, destination);
#endif
    }

    /// <inheritdoc cref="Decode(byte, ReadOnlySpan{byte}, ReadOnlySpan{byte}, Span{byte})" />
    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
#if NET11_0_OR_GREATER
        _decoder?.Dispose();
#else
        _context?.Dispose();
#endif
    }

    private static void DecodeRaw(
        ReadOnlySpan<byte> stored,
        ReadOnlySpan<byte> dictionary,
        Span<byte> destination)
    {
        if (stored.Length != destination.Length)
        {
            throw new InvalidOperationException(
                "A raw CSP payload entry must store exactly the target chunk length.");
        }

        if (!dictionary.IsEmpty)
        {
            throw new InvalidOperationException(
                "A raw CSP payload entry must not use a dictionary.");
        }

        stored.CopyTo(destination);
    }

#if NET11_0_OR_GREATER
    private void DecodeZstdSpan(
        ReadOnlySpan<byte> stored,
        ReadOnlySpan<byte> dictionary,
        Span<byte> destination)
    {
        if (dictionary.IsEmpty)
        {
            DecodeZstd(stored, ReadOnlyMemory<byte>.Empty, destination);
            return;
        }

        if (!CspDictionary.IsUsable(dictionary))
        {
            throw new InvalidOperationException(
                "The CSP dictionary cannot be used: it exceeds 1 MiB or starts "
                + "with the zstd dictionary magic.");
        }

        ZstdFrameEnvelope.Validate(stored, destination.Length);

        if (_prefixBuffer.Length < dictionary.Length)
        {
            _prefixBuffer = new byte[Math.Min(
                CspDictionary.MaximumBytes,
                Math.Max(dictionary.Length, _prefixBuffer.Length * 2))];
        }

        dictionary.CopyTo(_prefixBuffer);
        DecodeZstdValidated(stored, _prefixBuffer.AsMemory(0, dictionary.Length), destination);
    }

    private void DecodeZstd(
        ReadOnlySpan<byte> stored,
        ReadOnlyMemory<byte> dictionary,
        Span<byte> destination)
    {
        if (!CspDictionary.IsUsable(dictionary.Span))
        {
            throw new InvalidOperationException(
                "The CSP dictionary cannot be used: it exceeds 1 MiB or starts "
                + "with the zstd dictionary magic.");
        }

        ZstdFrameEnvelope.Validate(stored, destination.Length);
        DecodeZstdValidated(stored, dictionary, destination);
    }

    private void DecodeZstdValidated(
        ReadOnlySpan<byte> stored,
        ReadOnlyMemory<byte> dictionary,
        Span<byte> destination)
    {
        _decoder ??= new ZstandardDecoder(MaximumWindowLog);

        OperationStatus status;
        int consumed;
        int written;

        try
        {
            if (!dictionary.IsEmpty)
            {
                _decoder.SetPrefix(dictionary);
            }

            status = _decoder.Decompress(stored, destination, out consumed, out written);
        }
        catch (IOException exception)
        {
            throw new InvalidDataException(
                "The zstd frame is corrupt or does not decode into the target chunk length.",
                exception);
        }
        finally
        {
            // Releases any pinned SetPrefix handle and resets the decoder so a
            // failed frame cannot poison subsequent decodes.
            _decoder.Reset();
        }

        if (status != OperationStatus.Done || consumed != stored.Length)
        {
            throw new InvalidDataException(
                "The zstd frame is corrupt or does not decode into the target chunk length.");
        }

        if (written != destination.Length)
        {
            throw new InvalidDataException(
                "The zstd frame decoded to a length other than the target chunk length.");
        }
    }
#else
    private void DecodeZstd(
        ReadOnlySpan<byte> stored,
        ReadOnlySpan<byte> dictionary,
        Span<byte> destination)
    {
        if (!CspDictionary.IsUsable(dictionary))
        {
            throw new InvalidOperationException(
                "The CSP dictionary cannot be used: it exceeds 1 MiB or starts "
                + "with the zstd dictionary magic.");
        }

        ZstdFrameEnvelope.Validate(stored, destination.Length);
        _context ??= new DecoderContext();

        int written;

        try
        {
            written = _context.Decompress(stored, dictionary, destination);
        }
        catch (ZstdException exception)
        {
            throw new InvalidDataException(
                "The zstd frame is corrupt or does not decode into the target chunk length.",
                exception);
        }

        if (written != destination.Length)
        {
            throw new InvalidDataException(
                "The zstd frame decoded to a length other than the target chunk length.");
        }
    }

    // LoadDictionary copies up to 1 MiB per frame. RefPrefix(byte[]) pins an
    // entire array, which may be larger than the valid dictionary in a pool
    // rental. The one-shot API borrows exactly the supplied span for this call.
    private sealed unsafe class DecoderContext : SafeHandle
    {
        internal DecoderContext()
            : base(IntPtr.Zero, ownsHandle: true)
        {
            SetHandle((IntPtr)Methods.ZSTD_createDCtx());
            if (IsInvalid)
            {
                throw new InvalidOperationException("Could not allocate a zstd decompression context.");
            }

            Methods.ZSTD_DCtx_setParameter(
                (ZSTD_DCtx_s*)handle,
                ZSTD_dParameter.ZSTD_d_windowLogMax,
                MaximumWindowLog).EnsureZstdSuccess();
        }

        public override bool IsInvalid => handle == IntPtr.Zero;

        internal int Decompress(
            ReadOnlySpan<byte> stored,
            ReadOnlySpan<byte> dictionary,
            Span<byte> destination)
        {
            bool acquired = false;
            try
            {
                DangerousAddRef(ref acquired);
                fixed (byte* source = stored)
                fixed (byte* history = dictionary)
                fixed (byte* output = destination)
                {
                    // CSP excludes trained dictionary magic before this call.
                    // Each frame starts with just this history, including none.
                    nuint written = Methods.ZSTD_decompress_usingDict(
                        (ZSTD_DCtx_s*)handle,
                        output,
                        (nuint)destination.Length,
                        source,
                        (nuint)stored.Length,
                        history,
                        (nuint)dictionary.Length);
                    return checked((int)written.EnsureZstdSuccess());
                }
            }
            finally
            {
                if (acquired)
                {
                    DangerousRelease();
                }
            }
        }

        protected override bool ReleaseHandle() =>
            Methods.ZSTD_freeDCtx((ZSTD_DCtx_s*)handle) == 0;
    }
#endif
}
