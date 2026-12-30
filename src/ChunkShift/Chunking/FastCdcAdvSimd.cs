using System;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics;
using System.Runtime.Intrinsics.Arm;

namespace ChunkShift.Chunking;

/// <summary>
/// Exact multi-lane ARM64 NEON (<c>AdvSimd.Arm64</c>) FastCDC boundary scanner (#153).
/// </summary>
/// <remarks>
/// <para>
/// In the frozen Gear recurrence <c>h = (h &lt;&lt; 1) + G[b]</c> mod 2^64, each byte's
/// contribution shifts out after 64 updates. At chunk-relative positions
/// <c>p &gt;= Minimum + 63</c>, the 64-bit Gear hash therefore depends exclusively on the
/// 64-byte window <c>[p - 63, p]</c>. Callers keep the exact zero-started scalar
/// recurrence on <c>[Minimum, Minimum + 62]</c> (at most 63 steps per chunk) and invoke
/// <see cref="ScanRegion"/> only once <c>chunkLength &gt;= Minimum + 63</c>.
/// </para>
/// <para>
/// This backend performs scalar L1d table loads into <see cref="Vector128{T}"/> and uses
/// <c>CMTST</c> (<see cref="AdvSimd.Arm64.CompareTest(Vector128{ulong}, Vector128{ulong})"/>)
/// with <c>UMINV</c> (<see cref="AdvSimd.Arm64.MinAcross(Vector128{uint})"/>) for group-level
/// hit detection while requiring zero <c>unsafe</c> code.
/// </para>
/// </remarks>
internal static class FastCdcAdvSimd
{
    internal const int WindowWarmupBytes = 63;
    internal const int DefaultBlockSize = 1024;
    internal const int MinRegionBytes = 4 * DefaultBlockSize;

    /// <summary>
    /// Scans <paramref name="source"/>[<paramref name="start"/>..<paramref name="end"/>)
    /// for the earliest position where <c>(hash &amp; mask) == 0</c>, returning that
    /// index or <c>-1</c> if none is found. When <c>-1</c> is returned,
    /// <paramref name="hash"/> is updated to the exact 64-bit Gear hash at
    /// <paramref name="end"/> - 1.
    /// </summary>
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    internal static int ScanRegion(
        ReadOnlySpan<byte> source,
        int start,
        int end,
        ulong mask,
        ref ulong hash)
    {
        if (!AdvSimd.Arm64.IsSupported || end - start < MinRegionBytes)
        {
            return ScanScalarRange(source, start, end, mask, ref hash);
        }

        ref byte src = ref MemoryMarshal.GetReference(source);
        // tbl is strictly read-only; Unsafe.AsRef avoids per-iteration readonly-overload friction on net8.0.
        ref ulong tbl = ref Unsafe.AsRef(in FastCdcGearTable.GetTableReference());
        int pos = start;

        // Primary 8-lane (4 x Vector128<ulong>) pass over 8 KiB super-blocks.
        int hit = Scan8L(ref src, ref tbl, ref pos, end, mask, DefaultBlockSize, ref hash);
        if (hit >= 0)
        {
            return hit;
        }

        // Secondary 4-lane (2 x Vector128<ulong>) pass over any remaining 4 KiB super-block.
        hit = Scan4L(ref src, ref tbl, ref pos, end, mask, DefaultBlockSize, ref hash);
        if (hit >= 0)
        {
            return hit;
        }

        return ScanScalarRange(ref src, ref tbl, pos, end, mask, ref hash);
    }

    /// <summary>
    /// Parameterized entry point used by #137 differential oracle tests to exercise
    /// arbitrary valid <c>(lanes, blockSize)</c> geometries (<c>k in {4, 8}</c>,
    /// <c>B &gt;= 64</c> multiple of 32).
    /// </summary>
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    internal static int ScanRegionParameterized(
        ReadOnlySpan<byte> source,
        int start,
        int end,
        ulong mask,
        int lanes,
        int blockSize,
        ref ulong hash)
    {
        if (!AdvSimd.Arm64.IsSupported || blockSize < 64 || blockSize > int.MaxValue / 8 || (blockSize & 31) != 0 || (lanes != 4 && lanes != 8))
        {
            return ScanScalarRange(source, start, end, mask, ref hash);
        }

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref Unsafe.AsRef(in FastCdcGearTable.GetTableReference());
        int pos = start;

        int hit = lanes == 8
            ? Scan8L(ref src, ref tbl, ref pos, end, mask, blockSize, ref hash)
            : Scan4L(ref src, ref tbl, ref pos, end, mask, blockSize, ref hash);

        if (hit >= 0)
        {
            return hit;
        }

        return ScanScalarRange(ref src, ref tbl, pos, end, mask, ref hash);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int Scan8L(
        ref byte src,
        ref ulong tbl,
        ref int pos,
        int end,
        ulong mask,
        int blockSize,
        ref ulong hash)
    {
        int stride = 8 * blockSize;
        if (end - pos < stride)
        {
            return -1;
        }

        Vector128<ulong> vMask = Vector128.Create(mask);
        Vector128<ulong> vAllOnes = Vector128<ulong>.AllBitsSet;
        ulong h0 = hash;

        while (pos + stride <= end)
        {
            ulong blockStartH0 = h0;
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ref byte p2 = ref Unsafe.Add(ref p1, blockSize);
            ref byte p3 = ref Unsafe.Add(ref p2, blockSize);
            ref byte p4 = ref Unsafe.Add(ref p3, blockSize);
            ref byte p5 = ref Unsafe.Add(ref p4, blockSize);
            ref byte p6 = ref Unsafe.Add(ref p5, blockSize);
            ref byte p7 = ref Unsafe.Add(ref p6, blockSize);

            // Warm up lane 1 in scalar (lane 0 keeps h0) and lanes 2..7 across the
            // 63 preceding bytes using negative nint offsets against p1..p7.
            ulong w1Hash = 0;
            Vector128<ulong> hB = Vector128<ulong>.Zero;
            Vector128<ulong> hC = Vector128<ulong>.Zero;
            Vector128<ulong> hD = Vector128<ulong>.Zero;
            for (nint w = -WindowWarmupBytes; w < 0; w++)
            {
                w1Hash = unchecked((w1Hash << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
                Vector128<ulong> gB = Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p2, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p3, w)));
                Vector128<ulong> gC = Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p4, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p5, w)));
                Vector128<ulong> gD = Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p6, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p7, w)));
                hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), gC);
                hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), gD);
            }

            Vector128<ulong> hA = Vector128.Create(h0, w1Hash);

            for (int t = 0; t < blockSize; t += 32)
            {
                Vector128<ulong> accA = vAllOnes;
                Vector128<ulong> accB = vAllOnes;
                nint offEnd = (nint)t + 32;
                for (nint off = t; off < offEnd; off++)
                {
                    Vector128<ulong> gA = Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    Vector128<ulong> gB = Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                    Vector128<ulong> gC = Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p4, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p5, off)));
                    Vector128<ulong> gD = Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p6, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p7, off)));
                    hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), gA);
                    hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                    hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), gC);
                    hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), gD);

                    // CMTST yields 0x0000... when (h & mask) == 0, else 0xFFFF...
                    accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hA, vMask));
                    accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hB, vMask));
                    accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hC, vMask));
                    accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hD, vMask));
                }

                Vector128<ulong> combined = AdvSimd.And(accA, accB);
                if (AdvSimd.Arm64.MinAcross(combined.AsUInt32()).ToScalar() == 0)
                {
                    return ResolveEarliestHit(
                        ref src,
                        ref tbl,
                        pos,
                        lanes: 8,
                        blockSize,
                        t,
                        mask,
                        blockStartH0);
                }
            }

            h0 = hD.GetElement(1);
            pos += stride;
        }

        hash = h0;
        return -1;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int Scan4L(
        ref byte src,
        ref ulong tbl,
        ref int pos,
        int end,
        ulong mask,
        int blockSize,
        ref ulong hash)
    {
        int stride = 4 * blockSize;
        if (end - pos < stride)
        {
            return -1;
        }

        Vector128<ulong> vMask = Vector128.Create(mask);
        Vector128<ulong> vAllOnes = Vector128<ulong>.AllBitsSet;
        ulong h0 = hash;

        while (pos + stride <= end)
        {
            ulong blockStartH0 = h0;
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ref byte p2 = ref Unsafe.Add(ref p1, blockSize);
            ref byte p3 = ref Unsafe.Add(ref p2, blockSize);

            ulong w1Hash = 0;
            Vector128<ulong> hB = Vector128<ulong>.Zero;
            for (nint w = -WindowWarmupBytes; w < 0; w++)
            {
                w1Hash = unchecked((w1Hash << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
                Vector128<ulong> gB = Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p2, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p3, w)));
                hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
            }

            Vector128<ulong> hA = Vector128.Create(h0, w1Hash);

            for (int t = 0; t < blockSize; t += 32)
            {
                Vector128<ulong> accA = vAllOnes;
                Vector128<ulong> accB = vAllOnes;
                nint offEnd = (nint)t + 32;
                for (nint off = t; off < offEnd; off++)
                {
                    Vector128<ulong> gA = Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    Vector128<ulong> gB = Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                    hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), gA);
                    hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                    accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hA, vMask));
                    accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hB, vMask));
                }

                Vector128<ulong> combined = AdvSimd.And(accA, accB);
                if (AdvSimd.Arm64.MinAcross(combined.AsUInt32()).ToScalar() == 0)
                {
                    return ResolveEarliestHit(
                        ref src,
                        ref tbl,
                        pos,
                        lanes: 4,
                        blockSize,
                        t,
                        mask,
                        blockStartH0);
                }
            }

            h0 = hB.GetElement(1);
            pos += stride;
        }

        hash = h0;
        return -1;
    }

    /// <summary>
    /// Cold-path exact resolver: scans lanes in ascending byte order starting at
    /// <paramref name="tStart"/> and returns the earliest exact boundary.
    /// Never reads before <paramref name="pos"/> (even when streaming spans begin mid-chunk
    /// at index 0), because lane 0 uses <paramref name="blockStartH0"/> whenever
    /// <paramref name="tStart"/> &lt; 63.
    /// </summary>
    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int ResolveEarliestHit(
        ref byte src,
        ref ulong tbl,
        int pos,
        int lanes,
        int blockSize,
        int tStart,
        ulong mask,
        ulong blockStartH0)
    {
        // Lane 0: guaranteed hit-free on [pos, pos + tStart).
        {
            ulong h;
            int scanStart = pos + tStart;
            int scanEnd = pos + blockSize;

            if (tStart < WindowWarmupBytes)
            {
                h = blockStartH0;
                for (int i = pos; i < scanStart; i++)
                {
                    h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
                }
            }
            else
            {
                h = 0;
                for (int w = scanStart - WindowWarmupBytes; w < scanStart; w++)
                {
                    h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, w)));
                }
            }

            for (int i = scanStart; i < scanEnd; i++)
            {
                h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
                if ((h & mask) == 0)
                {
                    return i;
                }
            }
        }

        // Lanes 1..lanes-1: scanStart - 63 >= pos + blockSize - 63 >= pos + 1 >= 0.
        for (int lane = 1; lane < lanes; lane++)
        {
            int scanStart = pos + (lane * blockSize) + tStart;
            int scanEnd = pos + ((lane + 1) * blockSize);
            ulong h = 0;

            for (int w = scanStart - WindowWarmupBytes; w < scanStart; w++)
            {
                h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, w)));
            }

            for (int i = scanStart; i < scanEnd; i++)
            {
                h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
                if ((h & mask) == 0)
                {
                    return i;
                }
            }
        }

        return -1;
    }

    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    private static int ScanScalarRange(
        ReadOnlySpan<byte> source,
        int start,
        int end,
        ulong mask,
        ref ulong hash)
    {
        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref Unsafe.AsRef(in FastCdcGearTable.GetTableReference());
        return ScanScalarRange(ref src, ref tbl, start, end, mask, ref hash);
    }

    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    private static int ScanScalarRange(
        ref byte src,
        ref ulong tbl,
        int start,
        int end,
        ulong mask,
        ref ulong hash)
    {
        ulong h = hash;
        for (int i = start; i < end; i++)
        {
            h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
            if ((h & mask) == 0)
            {
                hash = h;
                return i;
            }
        }

        hash = h;
        return -1;
    }
}
