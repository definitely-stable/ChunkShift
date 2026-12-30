using System.Buffers;
using ZstdSharp;
using ZstdSharp.Unsafe;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Packs.PackIO;

namespace ChunkShift.Repository.Packs;

/// <summary>Consumes CRC-checked stored bytes into caller-owned private scratch.</summary>
internal sealed class PackDecoder(PackLimits limits) : IDisposable
{
    private Decompressor? _decoder;
    private ZstdWindowGuard? _distances;

    internal void Verify(PackLocation frame, ReadOnlySpan<byte> stored, Span<byte> decoded)
    {
        if (frame.Encoding == PackEncoding.Raw)
        {
            Require(frame.RawLength == stored.Length, "Raw length mismatch.");
            PackInput.VerifyKey(frame.Key, stored);
            return;
        }

        Require(frame.Encoding == PackEncoding.ZstdSingleChunk && decoded.Length == frame.RawLength,
            "Unsupported representation or incorrect output buffer.");
        try
        {
            Decode(stored, decoded);
            PackInput.VerifyKey(frame.Key, decoded);
        }
        catch (ZstdException error)
        {
            Dispose();
            throw new InvalidDataException("Invalid compressed frame.", error);
        }
        catch
        {
            Dispose();
            throw;
        }
    }

    private void Decode(ReadOnlySpan<byte> stored, Span<byte> output)
    {
        int position = ReadHeader(stored, output.Length, limits.MaxWindowBytes, out int window);
        int blockLimit = Math.Min(window, 128 * 1024);
        _distances?.Reset();
        if (_decoder == null)
        {
            _decoder = new Decompressor();
            _decoder.SetParameter(ZSTD_dParameter.ZSTD_d_windowLogMax, 20);
        }
        else
        {
            // No dictionary or prefix is ever installed. Forget prior frame history.
            _decoder.ResetStream();
        }

        limits.Activity?.Decode();
        int written = 0, consumed = 0;
        Span<byte> emptyGuard = stackalloc byte[1];
        while (true)
        {
            Require(stored.Length - position >= 3, "Missing zstd block header.");
            int header = ReadUInt16LittleEndian(stored[position..]) | (stored[position + 2] << 16);
            position += 3;
            int type = (header >> 1) & 3;
            int size = header >> 3;
            int content = type == 1 ? 1 : size;
            Require(type != 3 && size <= blockLimit && content <= blockLimit &&
                content <= stored.Length - position, "Invalid zstd block type or size.");
            int blockStart = position;
            position += content;
            bool last = (header & 1) != 0;
            if (last)
            {
                int checksum = (stored[4] & 4) == 0 ? 0 : 4;
                Require(stored.Length - position == checksum, "Missing checksum or additional zstd bytes.");
                position += checksum;
            }

            // One call per complete block. The final call includes any checksum.
            // A non-empty destination is needed even for an empty terminal block.
            var input = stored[consumed..position];
            var remaining = output[written..];
            var status = _decoder.UnwrapStream(input, remaining.IsEmpty ? emptyGuard : remaining,
                out int read, out int produced);
            Require(read == input.Length && (uint)produced <= (uint)remaining.Length && produced <= blockLimit &&
                status == (last ? OperationStatus.Done : OperationStatus.NeedMoreData),
                "Invalid zstd block output, checksum or stream boundary.");
            if (type == 2)
            {
                var sequences = ZstdWindowGuard.ReadSequences(stored.Slice(blockStart, content), produced, out int count);
                if (count != 0 && output.Length > window)
                {
                    _distances ??= new ZstdWindowGuard();
                    _distances.CheckDistances(sequences, count, window);
                }
            }
            consumed = position;
            written += produced;
            if (last)
            {
                Require(written == output.Length, "Decoded length differs from RawLength.");
                return;
            }
        }
    }

    internal static int ReadHeader(ReadOnlySpan<byte> stored, int rawLength, int windowLimit, out int windowBytes)
    {
        Require(stored.Length >= 6 && ReadUInt32LittleEndian(stored) == 0xfd2fb528, "Invalid zstd magic.");
        int flags = stored[4];
        // Bit 4 is unused. Bit 3 is reserved. Dictionary_ID must be absent,
        // which also excludes a field spelling zero.
        Require((flags & 0x0b) == 0, "Reserved bit or Dictionary_ID field.");
        bool single = (flags & 0x20) != 0;
        int position = single ? 5 : 6;
        int width = 1 << (flags >> 6);
        Require((single || width != 1) && width <= stored.Length - position, "Missing zstd content size.");
        var field = stored[position..];
        ulong size = width switch
        {
            1 => field[0],
            2 => ReadUInt16LittleEndian(field) + 256UL,
            4 => ReadUInt32LittleEndian(field),
            _ => ReadUInt64LittleEndian(field)
        };
        Require(size == (ulong)rawLength, "Invalid zstd content size.");
        ulong window = size;
        if (!single)
        {
            ulong basis = 1UL << (10 + (stored[5] >> 3));
            window = basis + (basis >> 3) * (ulong)(stored[5] & 7);
        }
        Require(window <= PackLayout.WindowBytes, "Zstd window exceeds format limit.");
        if (window > (ulong)windowLimit)
        {
            throw new PackLimitException("Zstd window exceeds caller limit.");
        }
        windowBytes = (int)window;
        return position + width;
    }

    public void Dispose()
    {
        _decoder?.Dispose();
        _decoder = null;
    }
}
