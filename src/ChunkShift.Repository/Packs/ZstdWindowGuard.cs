using System.Numerics;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Packs.PackIO;

namespace ChunkShift.Repository.Packs;

/// <summary>
/// Validate Zstandard entropy table descriptions, the sequence bitstream
/// extent and match distances (RFC 8878 §§3.1.1.3.2, 3.1.1.4, 4.1.1,
/// 4.2.1.2). A decoder can retain extra history or accept degenerate
/// distributions. The codec owns all literal and match output.
/// </summary>
internal sealed class ZstdWindowGuard
{
    // Predefined normalized counts, RFC 8878 §3.1.1.3.2.2.
    private static ReadOnlySpan<sbyte> LiteralCounts =>
        [4, 3, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 1, 1, 1,
         2, 2, 2, 2, 2, 2, 2, 2, 2, 3, 2, 1, 1, 1, 1, 1, -1, -1, -1, -1];
    private static ReadOnlySpan<sbyte> OffsetCounts =>
        [1, 1, 1, 1, 1, 1, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1,
         1, 1, 1, 1, 1, 1, 1, 1, -1, -1, -1, -1, -1];
    private static ReadOnlySpan<sbyte> MatchCounts =>
        [1, 4, 3, 2, 2, 2, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1,
         1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
         1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, -1, -1, -1, -1, -1, -1, -1];

    private readonly Table _literal = new(9, 35);
    private readonly Table _offset = new(8, 31);
    private readonly Table _match = new(9, 52);

    internal void Reset()
    {
        _literal.Reset();
        _offset.Reset();
        _match.Reset();
    }

    internal static ReadOnlySpan<byte> ReadSequences(ReadOnlySpan<byte> block, int produced, out int count)
    {
        int start = SkipLiterals(block);
        Require(start < block.Length, "Missing zstd sequence count.");
        int lead = block[start++];
        int extra = lead < 128 ? 0 : lead == 255 ? 2 : 1;
        Require(extra <= block.Length - start, "Truncated zstd sequence count.");
        count = extra switch
        {
            0 => lead,
            1 => ((lead - 128) << 8) + block[start],
            _ => 0x7f00 + ReadUInt16LittleEndian(block[start..])
        };
        start += extra;
        if (count == 0)
        {
            Require(start == block.Length, "Extra zstd sequence data.");
            return default;
        }

        // Every match emits at least three bytes. Even RLE tables that
        // consume zero state bits cannot induce unbounded work.
        Require(count <= produced / 3 && start < block.Length, "Invalid zstd sequence count.");
        Require((block[start] & 3) == 0, "Reserved zstd sequence mode bits.");
        return block[start..];
    }

    internal void Validate(ReadOnlySpan<byte> sequences, int count, int window)
    {
        int modes = sequences[0];
        sequences = sequences[1..];
        _literal.Load(ref sequences, modes >> 6, LiteralCounts);
        _offset.Load(ref sequences, (modes >> 4) & 3, OffsetCounts);
        _match.Load(ref sequences, (modes >> 2) & 3, MatchCounts);
        int end = EndBit(sequences);
        var literal = _literal.Start(sequences, ref end);
        var offset = _offset.Start(sequences, ref end);
        var match = _match.Start(sequences, ref end);
        for (int i = 0; i < count; ++i)
        {
            // Values 1..3 reuse or decrement a previous distance. Initial
            // distances 1,4,8 fit every explicit window (at least 1024).
            uint value = (1u << offset.Symbol) + Take(sequences, ref end, offset.Symbol);
            Require(value <= window + 3u, "Zstd match exceeds the declared window.");
            end -= MatchExtra(match.Symbol) + LiteralExtra(literal.Symbol);
            Require(end >= 0, "Truncated zstd sequence bits.");
            if (i + 1 < count)
            {
                literal = _literal.Next(literal, sequences, ref end);
                match = _match.Next(match, sequences, ref end);
                offset = _offset.Next(offset, sequences, ref end);
            }
        }
        Require(end == 0, "Extra zstd sequence bits.");
    }

    private static int SkipLiterals(ReadOnlySpan<byte> block)
    {
        Require(!block.IsEmpty, "Missing zstd literals.");
        int type = block[0] & 3;
        int format = (block[0] >> 2) & 3;
        if (type <= 1)
        {
            int header = format switch { 1 => 2, 3 => 3, _ => 1 };
            int skip = header == 1 ? 3 : 4;
            return header + (type == 1 ? 1 : (int)Bits(block, skip, 8 * header - skip));
        }
        int sizeBits = format switch { 2 => 14, 3 => 18, _ => 10 };
        int start = (4 + 2 * sizeBits) / 8;
        int length = (int)Bits(block, 4 + sizeBits, sizeBits);
        Require(length <= block.Length - start, "Truncated zstd literals.");
        if (type == 2) ValidateWeightTable(block.Slice(start, length));
        return start + length;
    }

    private static void ValidateWeightTable(ReadOnlySpan<byte> literals)
    {
        Require(!literals.IsEmpty, "Missing zstd Huffman tree.");
        int length = literals[0];
        if (length >= 128) return; // Direct four-bit weights, no FSE table.

        Require(length > 0 && length < literals.Length, "Invalid zstd Huffman weight extent.");
        var data = literals.Slice(1, length);
        int log = (data[0] & 15) + 5;
        Require(log <= 6, "Oversized zstd Huffman weight table.");
        // Weights 0..11. Even unused symbols must be in range. The two
        // interleaved initial states must fit before the end marker.
        Span<int> counts = stackalloc int[12];
        int used = Table.ReadCounts(data, counts, 1 << log);
        Require(EndBit(data[used..]) >= 2 * log, "Missing initial zstd Huffman weight states.");
    }

    private static int EndBit(ReadOnlySpan<byte> data)
    {
        Require(!data.IsEmpty && data[^1] != 0, "Missing zstd end bit.");
        return 8 * (data.Length - 1) + BitOperations.Log2(data[^1]);
    }

    private static int LiteralExtra(int code) => code switch
    {
        < 16 => 0, < 20 => 1, < 22 => 2, < 24 => 3, 24 => 4, _ => code - 19
    };

    private static int MatchExtra(int code) => code switch
    {
        < 32 => 0, < 36 => 1, < 38 => 2, < 40 => 3, < 42 => 4, 42 => 5, _ => code - 36
    };

    private static uint Take(ReadOnlySpan<byte> data, ref int end, int width)
    {
        end -= width;
        return Bits(data, end, width);
    }

    // The caller supplies a single bounded block (at most 128 KiB).
    private static uint Bits(ReadOnlySpan<byte> data, int first, int width)
    {
        Require(first >= 0 && first + width <= 8 * data.Length, "Missing zstd sequence bits.");
        var rest = data[(first >> 3)..];
        ulong word = 0;
        if (rest.Length >= 8)
        {
            word = ReadUInt64LittleEndian(rest);
        }
        else
        {
            for (int i = 0; i < rest.Length; ++i) word |= (ulong)rest[i] << (8 * i);
        }
        return (uint)((word >> (first & 7)) & ((1UL << width) - 1));
    }

    // Only the three bounded RFC state tables needed to locate distance bits.
    private readonly record struct State(ushort Baseline, byte Width, byte Symbol);

    private sealed class Table(int maxLog, int maxSymbol)
    {
        private readonly State[] _states = new State[1 << maxLog];
        private int _log = -1;

        internal void Reset() => _log = -1;
        internal State Start(ReadOnlySpan<byte> data, ref int end) => _states[Take(data, ref end, _log)];

        internal State Next(State state, ReadOnlySpan<byte> data, ref int end) =>
            _states[state.Baseline + Take(data, ref end, state.Width)];

        internal void Load(ref ReadOnlySpan<byte> data, int mode, ReadOnlySpan<sbyte> predefined)
        {
            if (mode == 3)
            {
                Require(_log >= 0, "Missing previous zstd sequence table.");
                return;
            }
            if (mode == 1)
            {
                Require(!data.IsEmpty && data[0] <= maxSymbol, "Invalid zstd repeated symbol.");
                _states[0] = new(0, 0, data[0]);
                _log = 0;
                data = data[1..];
                return;
            }

            Span<int> counts = stackalloc int[53];
            counts.Clear();
            if (mode == 0)
            {
                _log = maxLog == 8 ? 5 : 6;
                for (int i = 0; i < predefined.Length; i++) counts[i] = predefined[i];
            }
            else
            {
                _log = (int)Bits(data, 0, 4) + 5;
                Require(_log <= maxLog, "Oversized zstd sequence table.");
                int used = ReadCounts(data, counts[..(maxSymbol + 1)], 1 << _log);
                data = data[used..];
            }
            Populate(counts[..(maxSymbol + 1)]);
        }

        // RFC 8878 §4.1.1. The description grows forward, independently
        // of the backwards sequence bitstream.
        internal static int ReadCounts(ReadOnlySpan<byte> data, Span<int> counts, int remaining)
        {
            int bit = 4, symbol = 0, present = 0;
            while (remaining > 0)
            {
                Require(symbol < counts.Length, "Too many zstd symbols.");
                int low = BitOperations.Log2((uint)remaining + 1);
                int threshold = (2 << low) - 2 - remaining;
                int value = (int)Bits(data, bit, low);
                bit += low;
                if (value >= threshold)
                {
                    value += (int)Bits(data, bit, 1) * ((1 << low) - threshold);
                    bit++;
                }
                int weight = value - 1;
                counts[symbol++] = weight;
                if (weight != 0)
                {
                    remaining -= Math.Abs(weight);
                    present++;
                    continue;
                }

                int run;
                do
                {
                    run = (int)Bits(data, bit, 2);
                    bit += 2;
                    symbol += run;
                    Require(symbol < counts.Length, "Invalid zstd zero run.");
                } while (run == 3);
            }
            Require(present >= 2 && remaining == 0, "Invalid zstd probability distribution.");
            return (bit + 7) / 8;
        }

        private void Populate(Span<int> counts)
        {
            int size = 1 << _log, high = size;
            for (byte i = 0; i < counts.Length; i++)
            {
                if (counts[i] == -1) _states[--high] = new(0, 0, i);
            }
            int position = 0, step = (size >> 1) + (size >> 3) + 3;
            for (byte i = 0; i < counts.Length; i++)
            {
                for (int row = 0; row < counts[i]; ++row)
                {
                    _states[position] = new(0, 0, i);
                    do { position = (position + step) & (size - 1); } while (position >= high);
                }
                counts[i] = Math.Abs(counts[i]);
            }
            for (int i = 0; i < size; ++i)
            {
                byte symbol = _states[i].Symbol;
                int rank = counts[symbol]++;
                int width = _log - BitOperations.Log2((uint)rank);
                _states[i] = new((ushort)((rank << width) - size), (byte)width, symbol);
            }
        }
    }
}
