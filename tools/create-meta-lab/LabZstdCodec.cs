using System.Buffers;
using System.Buffers.Binary;
#if NET11_0_OR_GREATER
using System.IO.Compression;
#else
using System.Runtime.InteropServices;
using ZstdSharp;
using ZstdSharp.Unsafe;
#endif

namespace ChunkShift.CreateMetaLab;

internal static class LabZstdEnvelope
{
    internal const int MaximumWindowLog = 20;
    internal const int MaximumWindowBytes = 1 << MaximumWindowLog;
    internal const int MaximumDictionaryBytes = 1 << 20;
    private const uint ZstdFrameMagic = 0xFD2FB528u;
    private const uint ZstdDictionaryMagic = 0xEC30A437u;

    internal static bool IsUsableDictionary(ReadOnlySpan<byte> dictionary)
    {
        if (dictionary.Length > MaximumDictionaryBytes)
        {
            return false;
        }

        return dictionary.Length < 4 ||
               BinaryPrimitives.ReadUInt32LittleEndian(dictionary) != ZstdDictionaryMagic;
    }

    internal static void Validate(ReadOnlySpan<byte> frame, int expectedLength)
    {
        if (frame.Length < 6 || BinaryPrimitives.ReadUInt32LittleEndian(frame) != ZstdFrameMagic)
        {
            throw new InvalidDataException("Not a valid zstd frame.");
        }

        byte descriptor = frame[4];
        int dictIdFlag = descriptor & 0x03;
        bool hasChecksum = (descriptor & 0x04) != 0;
        bool singleSegment = (descriptor & 0x20) != 0;
        int fcsFlag = (descriptor >> 6) & 0x03;

        if (dictIdFlag != 0)
        {
            throw new InvalidDataException("CSP v1 forbids Dictionary_ID in zstd frames.");
        }

        if (hasChecksum)
        {
            throw new InvalidDataException("CSP v1 forbids content checksums in zstd frames.");
        }

        int pos = 5;
        if (!singleSegment)
        {
            byte windowDescriptor = frame[pos++];
            int exponent = windowDescriptor >> 3;
            int mantissa = windowDescriptor & 0x07;
            ulong windowSize = (1UL << (10 + exponent)) + ((1UL << (7 + exponent)) * (ulong)mantissa);
            if (windowSize > (ulong)MaximumWindowBytes)
            {
                throw new InvalidDataException("Zstd frame window exceeds 1 MiB.");
            }
        }

        ulong fcs = (fcsFlag, singleSegment) switch
        {
            (0, true) => frame[pos],
            (1, _) => (ulong)BinaryPrimitives.ReadUInt16LittleEndian(frame[pos..]) + 256UL,
            (2, _) => BinaryPrimitives.ReadUInt32LittleEndian(frame[pos..]),
            (3, _) => BinaryPrimitives.ReadUInt64LittleEndian(frame[pos..]),
            _ => throw new InvalidDataException("CSP v1 requires Frame_Content_Size."),
        };

        if (fcs != (ulong)expectedLength)
        {
            throw new InvalidDataException("Zstd frame content size does not match chunk length.");
        }
    }
}

#if NET11_0_OR_GREATER
internal sealed class LabZstdEncoder : IDisposable
{
    private const int PrewarmThresholdBytes = 128 * 1024;
    private const int WarmContextFrameLimit = 128;

    private readonly ZstandardCompressionOptions _options;
    private ZstandardEncoder _encoder;
    private byte[] _frameBuffer = [];
    private int _warmContextFrames;
    private bool _disposed;

    internal LabZstdEncoder(int level = 19)
    {
        _options = new ZstandardCompressionOptions
        {
            Quality = level,
            WindowLog2 = LabZstdEnvelope.MaximumWindowLog,
            AppendChecksum = false,
        };
        _encoder = new ZstandardEncoder(_options);
    }

    internal static string BackendVersion => $"net11.0-inbox-zstd-{Environment.Version}";

    internal ReadOnlySpan<byte> Encode(ReadOnlySpan<byte> chunk, ReadOnlyMemory<byte> dictionary)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);

        int bound = checked((int)ZstandardEncoder.GetMaxCompressedLength(chunk.Length));
        if (_frameBuffer.Length < bound)
        {
            int nextSize = Math.Max(bound, _frameBuffer.Length * 2);
            byte[] next = ArrayPool<byte>.Shared.Rent(nextSize);
            if (_frameBuffer.Length != 0)
            {
                ArrayPool<byte>.Shared.Return(_frameBuffer);
            }

            _frameBuffer = next;
        }

        OperationStatus status;
        int consumed;
        int written;

        try
        {
            if (OperatingSystem.IsLinux() && _options.Quality == 19)
            {
                PrepareWorkspace(chunk.Length, dictionary);
            }

            if (!dictionary.IsEmpty)
            {
                _encoder.SetPrefix(dictionary);
            }

            _encoder.SetSourceLength(chunk.Length);
            status = _encoder.Compress(chunk, _frameBuffer, out consumed, out written, isFinalBlock: true);
        }
        finally
        {
            _encoder.Reset();
        }

        if (status != OperationStatus.Done || consumed != chunk.Length)
        {
            throw new InvalidOperationException($"Zstd compression failed with status {status}.");
        }

        ReadOnlySpan<byte> frame = _frameBuffer.AsSpan(0, written);
        LabZstdEnvelope.Validate(frame, chunk.Length);
        return frame;
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        if (_frameBuffer.Length != 0)
        {
            ArrayPool<byte>.Shared.Return(_frameBuffer);
            _frameBuffer = [];
        }

        _encoder.Dispose();
    }

    private void PrepareWorkspace(int chunkLength, ReadOnlyMemory<byte> dictionary)
    {
        if (_warmContextFrames == WarmContextFrameLimit)
        {
            var next = new ZstandardEncoder(_options);
            _encoder.Dispose();
            _encoder = next;
            _warmContextFrames = 0;
        }

        if (_warmContextFrames > 0)
        {
            _warmContextFrames++;
            return;
        }

        if (dictionary.IsEmpty || (long)chunkLength + dictionary.Length <= PrewarmThresholdBytes)
        {
            return;
        }

        _encoder.SetPrefix(dictionary[..1]);
        _encoder.SetSourceLength(LabZstdEnvelope.MaximumWindowBytes);
        _ = _encoder.Compress([0], _frameBuffer, out _, out _, isFinalBlock: false);
        _encoder.Reset();
        _warmContextFrames = 1;
    }
}
#else
internal sealed unsafe class LabZstdEncoder : IDisposable
{
    private const int HashCap = 20;
    private const int ChainCap = 20;
    private const nuint Granularity = 1 << 20;

    private readonly int _level;
    private void* _workspace;
    private nuint _workspaceSize;
    private ZSTD_CCtx_s* _context;
    private byte[] _frameBuffer = [];
    private bool _disposed;

    internal LabZstdEncoder(int level = 19)
    {
        _level = level;
    }

    internal static string BackendVersion => $"net10.0-zstdsharp-{Methods.ZSTD_versionNumber()}";

    internal ReadOnlySpan<byte> Encode(ReadOnlySpan<byte> chunk, ReadOnlyMemory<byte> dictionary)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);

        int windowLog = chunk.Length > LabZstdEnvelope.MaximumWindowBytes
            ? LabZstdEnvelope.MaximumWindowLog
            : 0;
        int bound = Compressor.GetCompressBound(chunk.Length);
        if (_frameBuffer.Length < bound)
        {
            int nextSize = Math.Max(bound, _frameBuffer.Length * 2);
            byte[] next = ArrayPool<byte>.Shared.Rent(nextSize);
            if (_frameBuffer.Length != 0)
            {
                ArrayPool<byte>.Shared.Return(_frameBuffer);
            }

            _frameBuffer = next;
        }

        (int hashLog, int chainLog) = TableLogs(chunk.Length, dictionary.Length);
        ZSTD_compressionParameters parameters = Methods.ZSTD_getCParams(
            _level,
            (ulong)chunk.Length,
            (nuint)dictionary.Length);
        if (windowLog != 0)
        {
            parameters.windowLog = (uint)windowLog;
        }

        if (hashLog != 0)
        {
            parameters.hashLog = (uint)hashLog;
        }

        if (chainLog != 0)
        {
            parameters.chainLog = (uint)chainLog;
        }

        Reserve(Methods.ZSTD_estimateCCtxSize_usingCParams(parameters));

        fixed (byte* src = chunk)
        fixed (byte* pfx = dictionary.Span)
        fixed (byte* dst = _frameBuffer)
        {
            while (true)
            {
                Check(Methods.ZSTD_CCtx_reset(_context, ZSTD_ResetDirective.ZSTD_reset_session_and_parameters));
                Check(Methods.ZSTD_CCtx_setParameter(_context, ZSTD_cParameter.ZSTD_c_compressionLevel, _level));
                Check(Methods.ZSTD_CCtx_setParameter(_context, ZSTD_cParameter.ZSTD_c_windowLog, windowLog));
                Check(Methods.ZSTD_CCtx_setParameter(_context, ZSTD_cParameter.ZSTD_c_hashLog, hashLog));
                Check(Methods.ZSTD_CCtx_setParameter(_context, ZSTD_cParameter.ZSTD_c_chainLog, chainLog));
                if (!dictionary.IsEmpty)
                {
                    Check(Methods.ZSTD_CCtx_refPrefix(_context, pfx, (nuint)dictionary.Length));
                }

                nuint written = Methods.ZSTD_compress2(
                    _context,
                    dst,
                    (nuint)_frameBuffer.Length,
                    src,
                    (nuint)chunk.Length);
                if (Methods.ZSTD_isError(written) &&
                    Methods.ZSTD_getErrorCode(written) == ZSTD_ErrorCode.ZSTD_error_memory_allocation)
                {
                    Reserve(_workspaceSize * 2);
                    continue;
                }

                Check(written);
                ReadOnlySpan<byte> frame = _frameBuffer.AsSpan(0, checked((int)written));
                LabZstdEnvelope.Validate(frame, chunk.Length);
                return frame;
            }
        }
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        if (_frameBuffer.Length != 0)
        {
            ArrayPool<byte>.Shared.Return(_frameBuffer);
            _frameBuffer = [];
        }

        if (_workspace is not null)
        {
            NativeMemory.Free(_workspace);
            _workspace = null;
            _workspaceSize = 0;
            _context = null;
        }
    }

    private (int HashLog, int ChainLog) TableLogs(int chunkLength, int dictionaryLength)
    {
        if (dictionaryLength == 0)
        {
            return (0, 0);
        }

        ZSTD_compressionParameters chosen = Methods.ZSTD_getCParams(
            _level,
            (ulong)chunkLength,
            (nuint)dictionaryLength);
        return (
            chosen.hashLog > HashCap ? HashCap : 0,
            chosen.chainLog > ChainCap ? ChainCap : 0);
    }

    private void Reserve(nuint needed)
    {
        if (needed <= _workspaceSize)
        {
            return;
        }

        nuint size = (needed + Granularity - 1) / Granularity * Granularity;
        if (_workspace is not null)
        {
            NativeMemory.Free(_workspace);
            _workspace = null;
            _workspaceSize = 0;
            _context = null;
        }

        _workspace = NativeMemory.Alloc(size);
        _workspaceSize = size;
        _context = Methods.ZSTD_initStaticCCtx(_workspace, size);
        if (_context is null)
        {
            throw new InvalidOperationException("Failed to initialize static zstd context.");
        }
    }

    private static void Check(nuint code)
    {
        if (Methods.ZSTD_isError(code))
        {
            throw new InvalidOperationException($"Zstd error: {Methods.ZSTD_getErrorName(code)}");
        }
    }
}
#endif
