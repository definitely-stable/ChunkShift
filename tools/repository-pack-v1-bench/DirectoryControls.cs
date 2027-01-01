using System.Diagnostics;
using System.Security.Cryptography;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackV1Bench;

// These fixtures have no payload. No alternate layout is read by Pack v1.
internal static class DirectoryControls
{
    private const int Probes = 4096;
    private const int Seed = 144024;
    private enum Layout { Fixed32, Fixed24, Direct, SoaDirect, SoaTwoLevel, Materialized }

    internal sealed record Observation(string Operation, string Variant, int Frames, int Bytes,
        int Operations, int Repeats, long Elapsed, long Overhead, long Allocated, ulong Result);

    private readonly record struct Frame(ulong Offset, ulong Raw, ulong Stored, uint Crc, ushort Encoding, ushort Flags)
    {
        internal ulong Fold => Offset ^ Raw ^ (Stored << 8) ^ Crc ^ Encoding ^ Flags;

        internal void Write(Span<byte> dest, bool wide)
        {
            WriteUInt64LittleEndian(dest, Offset);
            if (wide)
            {
                WriteUInt64LittleEndian(dest[8..], Raw);
                WriteUInt64LittleEndian(dest[16..], Stored);
            }
            else
            {
                WriteUInt32LittleEndian(dest[8..], checked((uint)Raw));
                WriteUInt32LittleEndian(dest[12..], checked((uint)Stored));
            }
            WriteUInt32LittleEndian(dest[^8..], Crc);
            WriteUInt16LittleEndian(dest[^4..], Encoding);
            WriteUInt16LittleEndian(dest[^2..], Flags);
        }

        internal static Frame Read(ReadOnlySpan<byte> src, bool wide) => new(
            ReadUInt64LittleEndian(src),
            wide ? ReadUInt64LittleEndian(src[8..]) : ReadUInt32LittleEndian(src[8..]),
            wide ? ReadUInt64LittleEndian(src[16..]) : ReadUInt32LittleEndian(src[12..]),
            ReadUInt32LittleEndian(src[^8..]), ReadUInt16LittleEndian(src[^4..]), ReadUInt16LittleEndian(src[^2..]));
    }

    private sealed class Table
    {
        private readonly int _stride;
        private readonly int _width;
        private readonly int _count;
        private readonly bool _direct;
        private readonly byte[] _keys;
        private readonly byte[] _ordinals;
        private readonly int[] _reverse;
        private readonly byte[] _directory;
        private readonly Frame[]? _frames;

        // Count only backing bytes the operation needs. Physical traversal with
        // full keys uses the reverse map for *every* layout.
        internal int FullBytes => _keys.Length + _ordinals.Length + _directory.Length +
            4 * _reverse.Length + (_frames?.Length ?? 0) * 32;
        internal int Bytes => FullBytes - (_direct ? 0 : 4 * _count);

        internal Table(Layout layout, byte[][] keys, int[] sorted, Frame[] frames)
        {
            _count = keys.Length;
            _stride = layout switch { Layout.Direct => 60, Layout.SoaDirect or Layout.SoaTwoLevel => 32, _ => 36 };
            _width = layout == Layout.Fixed32 ? 32 : 24;
            _direct = layout is Layout.Direct or Layout.SoaDirect;
            _keys = new byte[_count * _stride];
            _ordinals = _stride == 32 ? new byte[4 * _count] : [];
            _reverse = new int[_count];
            _frames = layout == Layout.Materialized ? frames : null;
            _directory = _stride == 60 || _frames != null ? [] : new byte[_count * _width];
            for (int i = 0; i < _count; ++i)
            {
                int ordinal = sorted[i];
                keys[ordinal].CopyTo(_keys, i * _stride);
                WriteInt32LittleEndian(Ordinal(i), ordinal);
                _reverse[ordinal] = i;
                if (_frames == null) frames[ordinal].Write(Record(_direct ? i : ordinal), _width == 32);
            }
        }

        private Span<byte> Ordinal(int i) => _stride == 32
            ? _ordinals.AsSpan(4 * i, 4) : _keys.AsSpan(i * _stride + 32, 4);

        private Span<byte> Record(int i) => _stride == 60
            ? _keys.AsSpan(i * 60 + 36, 24) : _directory.AsSpan(i * _width, _width);

        internal Frame At(int ordinal) => _frames != null ? _frames[ordinal] :
            Frame.Read(Record(_direct ? _reverse[ordinal] : ordinal), _width == 32);

        internal (int Ordinal, Frame Frame) Find(ReadOnlySpan<byte> key)
        {
            int lo = 0, hi = _count - 1;
            while (lo <= hi)
            {
                int mid = (lo + hi) >> 1;
                int cmp = _keys.AsSpan(mid * _stride, 32).SequenceCompareTo(key);
                if (cmp == 0)
                {
                    int ordinal = ReadInt32LittleEndian(Ordinal(mid));
                    return (ordinal, _direct ? Frame.Read(Record(mid), false) : At(ordinal));
                }
                if (cmp < 0) lo = mid + 1;
                else hi = mid - 1;
            }
            return (-1, default);
        }

        internal ulong Ordinals(int[]? requests)
        {
            ulong sum = 0;
            for (int i = 0; i < (requests?.Length ?? _count); ++i)
                sum += At(requests == null ? i : requests[i]).Fold;
            return sum;
        }

        internal ulong ScanWithKeys()
        {
            ulong sum = 0;
            for (int i = 0; i < _count; ++i)
            {
                var key = _keys.AsSpan(_reverse[i] * _stride, 32);
                uint fold = 0;
                for (int k = 0; k < key.Length; k += 4) fold ^= ReadUInt32LittleEndian(key[k..]);
                sum += fold ^ At(i).Fold;
            }
            return sum;
        }

        internal ulong Lookup(byte[][] requests)
        {
            ulong sum = 0;
            foreach (byte[] query in requests)
            {
                var hit = Find(query);
                sum += (ulong)(hit.Ordinal + 1) ^ hit.Frame.Fold;
            }
            return sum;
        }

        internal ulong Decode(Frame[] dest, ulong end)
        {
            ulong cursor = 64;
            for (int i = 0; i < dest.Length; ++i)
            {
                var row = Frame.Read(_directory.AsSpan(i * _width, _width), _width == 32);
                if (row.Offset != cursor || cursor > end || end > long.MaxValue || row.Stored > end - cursor ||
                    row.Raw > long.MaxValue || row.Flags != 0 || row.Encoding > 1 ||
                    (row.Encoding == 0 ? row.Stored != row.Raw : row.Stored == 0))
                    throw new InvalidDataException("Control geometry");
                dest[i] = row;
                cursor += row.Stored;
            }
            if (cursor != end) throw new InvalidDataException("Control payload extent");
            return cursor;
        }

        internal uint MetadataCrc(bool accelerated)
        {
            ReadOnlySpan<byte> header = "CSHPACK1\x01\x00\x40\x00\x02\x00\0\0"u8;
            Span<byte> full = stackalloc byte[64];
            full.Clear();
            header.CopyTo(full);
            uint crc = RawPackCrc32C.Append(uint.MaxValue, full, accelerated);
            crc = RawPackCrc32C.Append(crc, _directory, accelerated);
            return ~RawPackCrc32C.Append(crc, _keys, accelerated);
        }
    }

    internal static Observation[] Measure(bool smoke, bool reverse)
    {
        CheckWidthLimits();
        var rows = new List<Observation>();
        int[] counts = smoke ? [177, 512] : [20, 177, 256, 512, 1024, 4096, 16384, 65536];
        if (reverse) Array.Reverse(counts);
        foreach (int n in counts)
        {
            Random rng = new(Seed + n);
            var keys = new byte[n][];
            var frames = new Frame[n];
            ulong end = 64;
            for (int i = 0; i < n; i++)
            {
                keys[i] = Key(i);
                ulong raw = (uint)rng.Next(16384, 262145);
                ulong stored = i % 2 == 0 ? raw : raw / 2;
                frames[i] = new Frame(end, raw, stored, (uint)rng.Next(), (ushort)(i % 2), 0);
                end += stored;
            }
            int[] sorted = Enumerable.Range(0, n).ToArray();
            Array.Sort(sorted, (a, b) => keys[a].AsSpan().SequenceCompareTo(keys[b]));
            int[] ordinals = Enumerable.Range(0, Probes).Select(_ => rng.Next(n)).ToArray();
            byte[][] queries = ordinals.Select((id, i) => i % 4 == 0 ? Key(n + i) : keys[id]).ToArray();
            var layouts = Enum.GetValues<Layout>();
            if (reverse) Array.Reverse(layouts);
            foreach (var layout in layouts)
            {
                var table = new Table(layout, keys, sorted, frames);
                for (int i = 0; i < n; i++)
                    Require(table.At(i) == frames[i] && table.Find(keys[i]) == (i, frames[i]), "Control hit");
                for (int i = 0; i < queries.Length; i += 4)
                    Require(table.Find(queries[i]).Ordinal == -1, "Control miss");

                string name = layout.ToString();
                if (layout is Layout.Fixed24 or Layout.Fixed32)
                {
                    var dest = new Frame[n];
                    rows.Add(Batch("decode", name, n, table.Bytes, n, () => table.Decode(dest, end), smoke));
                    Require(dest.AsSpan().SequenceEqual(frames), "Width parity");
                }
                rows.Add(Batch("scan", name, n, table.Bytes, n, () => table.Ordinals(null), smoke));
                rows.Add(Batch("scan-keys", name, n, table.FullBytes, n, table.ScanWithKeys, smoke));
                rows.Add(Batch("ordinal", name, n, table.Bytes, Probes, () => table.Ordinals(ordinals), smoke));
                rows.Add(Batch("lookup", name, n, table.Bytes, Probes, () => table.Lookup(queries), smoke));
                if (layout == Layout.Fixed24)
                    CrcRows("metadata-crc", n, 64 + 60 * n, table.MetadataCrc);
            }
        }
        foreach (int size in new[] { 96, 16384, 65536, 262144 })
        {
            byte[] domain = new byte[size];
            new Random(Seed).NextBytes(domain);
            CrcRows(size == 96 ? "tail-crc" : "frame-crc", 0, size,
                accelerated => ~RawPackCrc32C.Append(uint.MaxValue, domain, accelerated));
        }
        return rows.ToArray();

        void CrcRows(string op, int frames, int bytes, Func<bool, uint> crc)
        {
            Require(crc(true) == crc(false), "CRC parity");
            foreach (bool use in new[] { reverse, !reverse })
                rows.Add(Batch(op, use ? "accelerated" : "portable", frames, bytes, 1, () => crc(use), smoke));
        }
    }

    private static byte[] Key(int index)
    {
        Span<byte> value = stackalloc byte[4];
        WriteInt32LittleEndian(value, index);
        return SHA256.HashData(value);
    }

    private static void CheckWidthLimits()
    {
        var wide = new Frame(64, 1UL << 32, 1UL << 32, 42, 0, 0);
        var control = new Table(Layout.Fixed32, [Key(0)], [0], [wide]);
        var dest = new Frame[1];
        control.Decode(dest, wide.Offset + wide.Stored);
        Require(dest[0] == wide, "Lost 64-bit length");
        MustReject<OverflowException>(() => wide.Write(new byte[24], false));
        MustReject<OverflowException>(() => (wide with { Raw = 1 }).Write(new byte[24], false));
        foreach (Layout layout in new[] { Layout.Fixed24, Layout.Fixed32 })
        {
            var bad = new Table(layout, [Key(0)], [0], [new Frame(65, 1, 1, 42, 0, 0)]);
            MustReject<InvalidDataException>(() => bad.Decode(dest, 65));
        }
        var top = wide with { Raw = long.MaxValue - 64, Stored = long.MaxValue - 64 };
        var maxExtent = new Table(Layout.Fixed32, [Key(0)], [0], [top]);
        maxExtent.Decode(dest, (ulong)long.MaxValue);
        Require(dest[0] == top, "Lost signed file boundary");
        MustReject<InvalidDataException>(() => maxExtent.Decode(dest, 1UL << 63));
        var wrap = new Table(Layout.Fixed32, [Key(0)], [0], [wide with { Stored = ulong.MaxValue }]);
        MustReject<InvalidDataException>(() => wrap.Decode(dest, 63));
        var large = new Table(Layout.Fixed32, [Key(0)], [0],
            [new Frame(64, ulong.MaxValue, 1, 42, 1, 0)]);
        MustReject<InvalidDataException>(() => large.Decode(dest, 65));

        static void MustReject<T>(Action test) where T : Exception
        {
            try { test(); }
            catch (T) { return; }
            throw new InvalidDataException("Control accepted invalid field");
        }
    }

    internal static Observation Batch(string op, string variant, int frames, int bytes, int operations,
        Func<ulong> work, bool smoke)
    {
        long target = Stopwatch.Frequency / (smoke ? 1000 : 25);
        _ = Time(work, 2, out _); // Exclude first-use compilation from calibration.
        int repeats = 1;
        while (Time(work, repeats, out _) < target / 2 || Time(work, repeats, out _) < target / 2)
            repeats = checked(repeats * 2);
        repeats = checked(repeats * 2);
        Span<long> dispatch = stackalloc long[5];
        for (int i = 0; i < dispatch.Length; ++i)
            dispatch[i] = Time(static () => 1, repeats, out _);
        dispatch.Sort();
        long overhead = dispatch[2];
        long allocated = GC.GetTotalAllocatedBytes(precise: true);
        long elapsed = Time(work, repeats, out ulong result);
        allocated = GC.GetTotalAllocatedBytes(precise: true) - allocated;
        Require(elapsed > overhead, "Timer resolution");
        return new(op, variant, frames, bytes, operations, repeats, elapsed, overhead, allocated, result);
    }

    private static long Time(Func<ulong> work, int repeats, out ulong result)
    {
        ulong sum = 0;
        long start = Stopwatch.GetTimestamp();
        for (int i = 0; i < repeats; ++i) sum += work();
        long elapsed = Stopwatch.GetTimestamp() - start;
        result = sum;
        return elapsed;
    }

    private static void Require(bool ok, string detail)
    {
        if (!ok) throw new InvalidDataException(detail);
    }
}
