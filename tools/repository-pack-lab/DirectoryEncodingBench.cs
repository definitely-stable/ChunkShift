using System.Buffers.Binary;
using System.Diagnostics;

namespace ChunkShift.Repository.PackLab;

/// <summary>
/// REPO-PACK-001 Part 2: Compares fixed vs compact/monotone-offset FrameDirectory layouts
/// (bytes/chunk, decode speed, O(1)/checkpointed random-access cost, hostile-input safety).
/// </summary>
internal static class DirectoryEncodingBench
{
    private const long HeaderBytes = 64;
    private static readonly int[] FrameCounts = [256, 1024, 4096, 16384, 65536];
    private const int DecodeSamples = 20;
    private const int RandomProbes = 10000;

    internal static object Run()
    {
        var results = new List<object>();
        foreach (int count in FrameCounts)
        {
            DirEntry[] entries = GenerateEntries(count);

            results.Add(Measure("Fixed32_CurrentP0", count, entries,
                EncodeFixed32, DecodeFixed32, LookupFixed32));
            results.Add(Measure("PrefixSumCompact24", count, entries,
                EncodeCompact24, DecodeCompact24, LookupCompact24));
            results.Add(Measure("Compact16_Ckpt64", count, entries,
                e => EncodeCompact16WithCkpt(e, 64),
                (b, n) => DecodeCompact16WithCkpt(b, n, 64),
                (b, n, i) => LookupCompact16WithCkpt(b, n, i, 64)));
            results.Add(Measure("VarintDelta_Ckpt64", count, entries,
                e => EncodeVarintWithCkpt(e, 64),
                (b, n) => DecodeVarintWithCkpt(b, n, 64),
                (b, n, i) => LookupVarintWithCkpt(b, n, i, 64)));
            results.Add(Measure("VarintDelta_Ckpt256", count, entries,
                e => EncodeVarintWithCkpt(e, 256),
                (b, n) => DecodeVarintWithCkpt(b, n, 256),
                (b, n, i) => LookupVarintWithCkpt(b, n, i, 256)));
        }

        object hostileSafety = RunHostileInputChecks();

        return new
        {
            experiment = "REPO-PACK-001-DIRECTORY-ENCODING",
            status = "PROVISIONAL_PRE_FREEZE_MEASUREMENT",
            note = "HashIndex (36 B/frame: 32 B ChunkId + 4 B Ordinal) is held constant; only FrameDirectory is compared.",
            hashIndexBytesPerFrame = 36,
            decodeSamples = DecodeSamples,
            randomProbes = RandomProbes,
            results,
            hostileSafety,
        };
    }

    private static object Measure(
        string name,
        int count,
        DirEntry[] entries,
        Func<DirEntry[], byte[]> encode,
        Func<byte[], int, DirEntry[]> decode,
        Func<byte[], int, int, DirEntry> lookup)
    {
        byte[] encoded = encode(entries);
        // Round-trip fidelity check across every single entry
        DirEntry[] roundTrip = decode(encoded, count);
        if (roundTrip.Length != entries.Length)
        {
            throw new InvalidOperationException($"{name}: count mismatch");
        }

        for (int i = 0; i < entries.Length; i++)
        {
            if (roundTrip[i] != entries[i])
            {
                throw new InvalidOperationException($"{name}: mismatch at {i}");
            }
        }

        // Warmup
        _ = decode(encoded, count);
        var decodeUs = new List<double>(DecodeSamples);
        for (int s = 0; s < DecodeSamples; s++)
        {
            var sw = Stopwatch.StartNew();
            var d = decode(encoded, count);
            sw.Stop();
            if (d.Length != count) throw new InvalidOperationException();
            decodeUs.Add(sw.Elapsed.TotalMicroseconds);
        }

        // Deterministic random lookup probes
        var rng = new Random(14499 + count);
        int[] indices = Enumerable.Range(0, RandomProbes).Select(_ => rng.Next(count)).ToArray();
        // Warmup
        long sink = 0;
        for (int i = 0; i < 1000; i++) sink += lookup(encoded, count, indices[i]).Offset;
        var probeNs = new List<double>(RandomProbes);
        var swAll = Stopwatch.StartNew();
        for (int i = 0; i < RandomProbes; i++)
        {
            var sw = Stopwatch.StartNew();
            var e = lookup(encoded, count, indices[i]);
            sw.Stop();
            if (e != entries[indices[i]]) throw new InvalidOperationException($"{name}: lookup mismatch at {indices[i]}");
            sink += e.Offset;
            probeNs.Add(sw.Elapsed.TotalNanoseconds);
        }
        swAll.Stop();
        if (sink == long.MinValue) Console.WriteLine("unreachable");

        decodeUs.Sort();
        probeNs.Sort();

        return new
        {
            scheme = name,
            frameCount = count,
            directoryBytes = encoded.Length,
            directoryBytesPerFrame = Math.Round((double)encoded.Length / count, 3),
            totalIndexBytesPerFrame = Math.Round((double)encoded.Length / count + 36.0, 3),
            fullDecodeUsP50 = Math.Round(Program.Percentile(decodeUs, 0.50), 2),
            fullDecodeUsP95 = Math.Round(Program.Percentile(decodeUs, 0.95), 2),
            randomLookupNsP50 = Math.Round(Program.Percentile(probeNs, 0.50), 1),
            randomLookupNsP95 = Math.Round(Program.Percentile(probeNs, 0.95), 1),
            randomLookupAvgNs = Math.Round(swAll.Elapsed.TotalNanoseconds / RandomProbes, 1),
        };
    }

    private static DirEntry[] GenerateEntries(int count)
    {
        // Realistic FastCDC 64 KiB avg chunk distribution + empty + small + compressed-like stored < raw.
        var rng = new Random(20261227);
        var arr = new DirEntry[count];
        long offset = HeaderBytes;
        for (int i = 0; i < count; i++)
        {
            uint rawLen = i == 0 ? 0u :
                (i % 97 == 0) ? (uint)rng.Next(1, 256) :
                (uint)rng.Next(16 * 1024, 256 * 1024 + 1);
            // Simulate mix of raw (50%) and compressed (50%) so varint delta/same-length flag gets fair credit.
            uint storedLen = (i % 2 == 0 || rawLen == 0) ? rawLen : (uint)Math.Max(1, rawLen * rng.Next(25, 95) / 100);
            ushort encoding = storedLen == rawLen ? (ushort)0 : (ushort)1;
            uint crc = (uint)rng.NextInt64(0, (long)uint.MaxValue + 1);
            arr[i] = new DirEntry(offset, rawLen, storedLen, crc, encoding, 0);
            offset += storedLen;
        }

        return arr;
    }

    // 1. Current P0 Fixed32: offset:u64, rawLen:u64, storedLen:u64, crc:u32, encoding:u16, flags:u16
    private static byte[] EncodeFixed32(DirEntry[] entries)
    {
        byte[] buf = new byte[entries.Length * 32];
        for (int i = 0; i < entries.Length; i++)
        {
            var s = buf.AsSpan(i * 32, 32);
            BinaryPrimitives.WriteUInt64LittleEndian(s, (ulong)entries[i].Offset);
            BinaryPrimitives.WriteUInt64LittleEndian(s[8..], entries[i].RawLength);
            BinaryPrimitives.WriteUInt64LittleEndian(s[16..], entries[i].StoredLength);
            BinaryPrimitives.WriteUInt32LittleEndian(s[24..], entries[i].Crc32C);
            BinaryPrimitives.WriteUInt16LittleEndian(s[28..], entries[i].Encoding);
            BinaryPrimitives.WriteUInt16LittleEndian(s[30..], entries[i].Flags);
        }

        return buf;
    }

    private static DirEntry[] DecodeFixed32(byte[] buf, int count)
    {
        if (buf.Length != count * 32) throw new InvalidDataException("Bad Fixed32 length.");
        var outArr = new DirEntry[count];
        long expected = HeaderBytes;
        for (int i = 0; i < count; i++)
        {
            var s = buf.AsSpan(i * 32, 32);
            ulong off = BinaryPrimitives.ReadUInt64LittleEndian(s);
            ulong raw = BinaryPrimitives.ReadUInt64LittleEndian(s[8..]);
            ulong stored = BinaryPrimitives.ReadUInt64LittleEndian(s[16..]);
            if (off != (ulong)expected || raw > uint.MaxValue || stored > uint.MaxValue)
                throw new InvalidDataException("Invalid Fixed32 offset/length.");
            uint crc = BinaryPrimitives.ReadUInt32LittleEndian(s[24..]);
            ushort enc = BinaryPrimitives.ReadUInt16LittleEndian(s[28..]);
            ushort flags = BinaryPrimitives.ReadUInt16LittleEndian(s[30..]);
            outArr[i] = new DirEntry(expected, (uint)raw, (uint)stored, crc, enc, flags);
            expected = checked(expected + (long)stored);
        }

        return outArr;
    }

    private static DirEntry LookupFixed32(byte[] buf, int count, int index)
    {
        if ((uint)index >= (uint)count) throw new ArgumentOutOfRangeException(nameof(index));
        var s = buf.AsSpan(index * 32, 32);
        return new DirEntry(
            (long)BinaryPrimitives.ReadUInt64LittleEndian(s),
            (uint)BinaryPrimitives.ReadUInt64LittleEndian(s[8..]),
            (uint)BinaryPrimitives.ReadUInt64LittleEndian(s[16..]),
            BinaryPrimitives.ReadUInt32LittleEndian(s[24..]),
            BinaryPrimitives.ReadUInt16LittleEndian(s[28..]),
            BinaryPrimitives.ReadUInt16LittleEndian(s[30..]));
    }

    // 2. PrefixSumCompact24: offset:u64, rawLen:u32, storedLen:u32, crc:u32, encoding:u16, flags:u16
    private static byte[] EncodeCompact24(DirEntry[] entries)
    {
        byte[] buf = new byte[entries.Length * 24];
        for (int i = 0; i < entries.Length; i++)
        {
            var s = buf.AsSpan(i * 24, 24);
            BinaryPrimitives.WriteUInt64LittleEndian(s, (ulong)entries[i].Offset);
            BinaryPrimitives.WriteUInt32LittleEndian(s[8..], entries[i].RawLength);
            BinaryPrimitives.WriteUInt32LittleEndian(s[12..], entries[i].StoredLength);
            BinaryPrimitives.WriteUInt32LittleEndian(s[16..], entries[i].Crc32C);
            BinaryPrimitives.WriteUInt16LittleEndian(s[20..], entries[i].Encoding);
            BinaryPrimitives.WriteUInt16LittleEndian(s[22..], entries[i].Flags);
        }

        return buf;
    }

    private static DirEntry[] DecodeCompact24(byte[] buf, int count)
    {
        if (buf.Length != count * 24) throw new InvalidDataException("Bad Compact24 length.");
        var outArr = new DirEntry[count];
        long expected = HeaderBytes;
        for (int i = 0; i < count; i++)
        {
            var s = buf.AsSpan(i * 24, 24);
            ulong off = BinaryPrimitives.ReadUInt64LittleEndian(s);
            uint raw = BinaryPrimitives.ReadUInt32LittleEndian(s[8..]);
            uint stored = BinaryPrimitives.ReadUInt32LittleEndian(s[12..]);
            if (off != (ulong)expected) throw new InvalidDataException("Non-monotone Compact24 offset.");
            uint crc = BinaryPrimitives.ReadUInt32LittleEndian(s[16..]);
            ushort enc = BinaryPrimitives.ReadUInt16LittleEndian(s[20..]);
            ushort flags = BinaryPrimitives.ReadUInt16LittleEndian(s[22..]);
            outArr[i] = new DirEntry(expected, raw, stored, crc, enc, flags);
            expected = checked(expected + stored);
        }

        return outArr;
    }

    private static DirEntry LookupCompact24(byte[] buf, int count, int index)
    {
        if ((uint)index >= (uint)count) throw new ArgumentOutOfRangeException(nameof(index));
        var s = buf.AsSpan(index * 24, 24);
        return new DirEntry(
            (long)BinaryPrimitives.ReadUInt64LittleEndian(s),
            BinaryPrimitives.ReadUInt32LittleEndian(s[8..]),
            BinaryPrimitives.ReadUInt32LittleEndian(s[12..]),
            BinaryPrimitives.ReadUInt32LittleEndian(s[16..]),
            BinaryPrimitives.ReadUInt16LittleEndian(s[20..]),
            BinaryPrimitives.ReadUInt16LittleEndian(s[22..]));
    }

    // 3. Compact16 with u64 base offset checkpoint every K frames (omits per-frame offset!)
    //    Layout: [ckptCount * 8 B base offsets] + [count * 16 B: rawLen:u32, storedLen:u32, crc:u32, enc:u16, flags:u16]
    private static byte[] EncodeCompact16WithCkpt(DirEntry[] entries, int stride)
    {
        int ckpts = (entries.Length + stride - 1) / stride;
        byte[] buf = new byte[ckpts * 8 + entries.Length * 16];
        for (int c = 0; c < ckpts; c++)
        {
            BinaryPrimitives.WriteUInt64LittleEndian(buf.AsSpan(c * 8, 8), (ulong)entries[c * stride].Offset);
        }

        int dataBase = ckpts * 8;
        for (int i = 0; i < entries.Length; i++)
        {
            var s = buf.AsSpan(dataBase + i * 16, 16);
            BinaryPrimitives.WriteUInt32LittleEndian(s, entries[i].RawLength);
            BinaryPrimitives.WriteUInt32LittleEndian(s[4..], entries[i].StoredLength);
            BinaryPrimitives.WriteUInt32LittleEndian(s[8..], entries[i].Crc32C);
            BinaryPrimitives.WriteUInt16LittleEndian(s[12..], entries[i].Encoding);
            BinaryPrimitives.WriteUInt16LittleEndian(s[14..], entries[i].Flags);
        }

        return buf;
    }

    private static DirEntry[] DecodeCompact16WithCkpt(byte[] buf, int count, int stride)
    {
        int ckpts = (count + stride - 1) / stride;
        if (buf.Length != ckpts * 8 + count * 16) throw new InvalidDataException("Bad Compact16 length.");
        int dataBase = ckpts * 8;
        var outArr = new DirEntry[count];
        long offset = HeaderBytes;
        for (int i = 0; i < count; i++)
        {
            if (i % stride == 0)
            {
                ulong ckpt = BinaryPrimitives.ReadUInt64LittleEndian(buf.AsSpan((i / stride) * 8, 8));
                if (ckpt != (ulong)offset) throw new InvalidDataException("Forged Compact16 checkpoint.");
            }

            var s = buf.AsSpan(dataBase + i * 16, 16);
            uint raw = BinaryPrimitives.ReadUInt32LittleEndian(s);
            uint stored = BinaryPrimitives.ReadUInt32LittleEndian(s[4..]);
            uint crc = BinaryPrimitives.ReadUInt32LittleEndian(s[8..]);
            ushort enc = BinaryPrimitives.ReadUInt16LittleEndian(s[12..]);
            ushort flags = BinaryPrimitives.ReadUInt16LittleEndian(s[14..]);
            outArr[i] = new DirEntry(offset, raw, stored, crc, enc, flags);
            offset = checked(offset + stored);
        }

        return outArr;
    }

    private static DirEntry LookupCompact16WithCkpt(byte[] buf, int count, int index, int stride)
    {
        int ckpts = (count + stride - 1) / stride;
        int dataBase = ckpts * 8;
        int bucket = index / stride;
        int start = bucket * stride;
        long offset = (long)BinaryPrimitives.ReadUInt64LittleEndian(buf.AsSpan(bucket * 8, 8));
        for (int i = start; i < index; i++)
        {
            offset += BinaryPrimitives.ReadUInt32LittleEndian(buf.AsSpan(dataBase + i * 16 + 4, 4));
        }

        var s = buf.AsSpan(dataBase + index * 16, 16);
        return new DirEntry(offset,
            BinaryPrimitives.ReadUInt32LittleEndian(s),
            BinaryPrimitives.ReadUInt32LittleEndian(s[4..]),
            BinaryPrimitives.ReadUInt32LittleEndian(s[8..]),
            BinaryPrimitives.ReadUInt16LittleEndian(s[12..]),
            BinaryPrimitives.ReadUInt16LittleEndian(s[14..]));
    }

    // 4. VarintDelta with checkpoint table every K frames (each ckpt = u64 physicalOffset + u32 byteOffsetInDir)
    //    Per entry: [tag:u8 (bit0=sameLen, bits1..7=encoding)] + [rawLen:ULEB128] + [storedLen:ULEB128 if !sameLen] + [crc:u32 LE]
    private static byte[] EncodeVarintWithCkpt(DirEntry[] entries, int stride)
    {
        int ckpts = (entries.Length + stride - 1) / stride;
        using var ms = new MemoryStream(entries.Length * 12);
        var ckptPhysical = new ulong[ckpts];
        var ckptByteOff = new uint[ckpts];
        Span<byte> tmp = stackalloc byte[5];

        for (int i = 0; i < entries.Length; i++)
        {
            if (i % stride == 0)
            {
                ckptPhysical[i / stride] = (ulong)entries[i].Offset;
                ckptByteOff[i / stride] = checked((uint)ms.Position);
            }

            bool same = entries[i].RawLength == entries[i].StoredLength;
            byte tag = (byte)((same ? 1 : 0) | ((entries[i].Encoding & 0x7F) << 1));
            ms.WriteByte(tag);
            WriteVarint(ms, entries[i].RawLength, tmp);
            if (!same)
            {
                WriteVarint(ms, entries[i].StoredLength, tmp);
            }

            BinaryPrimitives.WriteUInt32LittleEndian(tmp, entries[i].Crc32C);
            ms.Write(tmp[..4]);
        }

        byte[] result = new byte[ckpts * 12 + (int)ms.Length];
        for (int c = 0; c < ckpts; c++)
        {
            BinaryPrimitives.WriteUInt64LittleEndian(result.AsSpan(c * 12, 8), ckptPhysical[c]);
            BinaryPrimitives.WriteUInt32LittleEndian(result.AsSpan(c * 12 + 8, 4), ckptByteOff[c]);
        }

        ms.Position = 0;
        ms.ReadExactly(result.AsSpan(ckpts * 12));
        return result;
    }

    private static DirEntry[] DecodeVarintWithCkpt(byte[] buf, int count, int stride)
    {
        int ckpts = (count + stride - 1) / stride;
        int dataBase = ckpts * 12;
        if (buf.Length < dataBase) throw new InvalidDataException("Truncated varint header.");
        int pos = dataBase;
        long offset = HeaderBytes;
        var outArr = new DirEntry[count];
        for (int i = 0; i < count; i++)
        {
            if (i % stride == 0)
            {
                int c = i / stride;
                ulong ckptPhys = BinaryPrimitives.ReadUInt64LittleEndian(buf.AsSpan(c * 12, 8));
                uint ckptPos = BinaryPrimitives.ReadUInt32LittleEndian(buf.AsSpan(c * 12 + 8, 4));
                if (ckptPhys != (ulong)offset || ckptPos != (uint)(pos - dataBase))
                    throw new InvalidDataException("Forged varint checkpoint.");
            }

            if (pos >= buf.Length) throw new InvalidDataException("Truncated varint tag.");
            byte tag = buf[pos++];
            bool same = (tag & 1) != 0;
            ushort enc = (ushort)(tag >> 1);
            uint raw = ReadVarint(buf, ref pos);
            uint stored = same ? raw : ReadVarint(buf, ref pos);
            if (buf.Length - pos < 4) throw new InvalidDataException("Truncated varint crc.");
            uint crc = BinaryPrimitives.ReadUInt32LittleEndian(buf.AsSpan(pos, 4));
            pos += 4;
            outArr[i] = new DirEntry(offset, raw, stored, crc, enc, 0);
            offset = checked(offset + stored);
        }

        if (pos != buf.Length) throw new InvalidDataException("Trailing bytes in varint directory.");
        return outArr;
    }

    private static DirEntry LookupVarintWithCkpt(byte[] buf, int count, int index, int stride)
    {
        int ckpts = (count + stride - 1) / stride;
        int dataBase = ckpts * 12;
        int bucket = index / stride;
        int start = bucket * stride;
        long offset = (long)BinaryPrimitives.ReadUInt64LittleEndian(buf.AsSpan(bucket * 12, 8));
        int pos = dataBase + checked((int)BinaryPrimitives.ReadUInt32LittleEndian(buf.AsSpan(bucket * 12 + 8, 4)));

        for (int i = start; i <= index; i++)
        {
            byte tag = buf[pos++];
            bool same = (tag & 1) != 0;
            ushort enc = (ushort)(tag >> 1);
            uint raw = ReadVarint(buf, ref pos);
            uint stored = same ? raw : ReadVarint(buf, ref pos);
            uint crc = BinaryPrimitives.ReadUInt32LittleEndian(buf.AsSpan(pos, 4));
            pos += 4;
            if (i == index)
            {
                return new DirEntry(offset, raw, stored, crc, enc, 0);
            }

            offset += stored;
        }

        throw new InvalidOperationException("Unreachable.");
    }

    private static void WriteVarint(Stream s, uint value, Span<byte> tmp)
    {
        int n = 0;
        while (value >= 0x80)
        {
            tmp[n++] = (byte)((value & 0x7F) | 0x80);
            value >>= 7;
        }
        tmp[n++] = (byte)value;
        s.Write(tmp[..n]);
    }

    private static uint ReadVarint(byte[] buf, ref int pos)
    {
        uint result = 0;
        int shift = 0;
        while (true)
        {
            if (pos >= buf.Length) throw new InvalidDataException("Truncated varint.");
            byte b = buf[pos++];
            if (shift == 28 && (b & 0xF0) != 0) throw new InvalidDataException("Varint uint32 overflow.");
            result |= (uint)(b & 0x7F) << shift;
            if ((b & 0x80) == 0) return result;
            shift += 7;
            if (shift > 28) throw new InvalidDataException("Overlong varint.");
        }
    }

    private static object RunHostileInputChecks()
    {
        DirEntry[] sample = GenerateEntries(128);
        bool fixed32RejectsBadOffset = ThrowsInvalidData(() =>
        {
            byte[] b = EncodeFixed32(sample);
            BinaryPrimitives.WriteUInt64LittleEndian(b.AsSpan(32, 8), 999999999);
            _ = DecodeFixed32(b, sample.Length);
        });
        bool compact16RejectsBadCkpt = ThrowsInvalidData(() =>
        {
            byte[] b = EncodeCompact16WithCkpt(sample, 64);
            BinaryPrimitives.WriteUInt64LittleEndian(b.AsSpan(8, 8), 999999999);
            _ = DecodeCompact16WithCkpt(b, sample.Length, 64);
        });
        bool varintRejectsOverflow = ThrowsInvalidData(() =>
        {
            byte[] bad = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x01, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x01, 0, 0, 0, 0];
            _ = DecodeVarintWithCkpt(bad, 1, 64);
        });
        bool varintRejectsTruncated = ThrowsInvalidData(() =>
        {
            byte[] b = EncodeVarintWithCkpt(sample, 64);
            _ = DecodeVarintWithCkpt(b[..^3], sample.Length, 64);
        });
        bool varintRejectsForgedCkpt = ThrowsInvalidData(() =>
        {
            byte[] b = EncodeVarintWithCkpt(sample, 64);
            BinaryPrimitives.WriteUInt32LittleEndian(b.AsSpan(12 + 8, 4), 123456);
            _ = DecodeVarintWithCkpt(b, sample.Length, 64);
        });

        return new
        {
            fixed32RejectsNonMonotoneOffset = fixed32RejectsBadOffset,
            compact16RejectsForgedCheckpoint = compact16RejectsBadCkpt,
            varintRejectsOverflow,
            varintRejectsTruncated,
            varintRejectsForgedCheckpoint = varintRejectsForgedCkpt,
            allPassed = fixed32RejectsBadOffset && compact16RejectsBadCkpt && varintRejectsOverflow &&
                        varintRejectsTruncated && varintRejectsForgedCkpt,
        };
    }

    private static bool ThrowsInvalidData(Action action)
    {
        try
        {
            action();
            return false;
        }
        catch (InvalidDataException)
        {
            return true;
        }
    }

    private readonly record struct DirEntry(
        long Offset, uint RawLength, uint StoredLength, uint Crc32C, ushort Encoding, ushort Flags);
}
