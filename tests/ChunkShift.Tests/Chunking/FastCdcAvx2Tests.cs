using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.Intrinsics.X86;
using System.Threading.Tasks;
using ChunkShift.Chunking;
using ChunkShift.Primitives;

namespace ChunkShift.Tests.Chunking;

public sealed class FastCdcAvx2Tests
{
    private static readonly FastCdcProfile Stable64K = FastCdcProfile.CreateStable64K();
    private static readonly ChunkingKernelProfile StableKernel = ChunkingKernelProfile.FastCdcGear(Stable64K);

    [Theory]
    [InlineData(4, 256)]
    [InlineData(4, 512)]
    [InlineData(4, 1024)]
    [InlineData(4, 4096)]
    [InlineData(8, 256)]
    [InlineData(8, 512)]
    [InlineData(8, 1024)]
    [InlineData(8, 4096)]
    public void ScanRegionParameterized_MatchesScalarReferenceAcrossGeometries(int lanes, int blockSize)
    {
        byte[] data = CreateDeterministicBytes(1024 * 1024, 0x5CA2_002B_1001UL);
        int[] expected = CollectScalarCuts(data, Stable64K);
        int[] actual = CollectParameterizedAvx2Cuts(data, Stable64K, lanes, blockSize);
        Assert.Equal(expected, actual);
    }

    [Fact]
    public void ChunkBoundaryState_WithAvx2_MatchesScalarReferenceAcrossShortAndLongReads()
    {
        byte[] data = CreateDeterministicBytes(1024 * 1024 + 777, 0x5CA2_002B_2002UL);
        int[] expected = CollectScalarCuts(data, Stable64K);

        int[][] schedules =
        [
            [data.Length],
            [256 * 1024],
            [64 * 1024],
            [4096],
            [4097],
            [8191, 8192, 8193],
            [16384 + 62, 1, 1, 8192, 31, 4096],
            [16384 + 63, 4096, 17, 16384],
            [65536 - 512, 1024, 65536],
        ];

        foreach (int[] schedule in schedules)
        {
            int[] actual = CollectStreamingCuts(data, StableKernel, schedule);
            Assert.Equal(expected, actual);
        }
    }

    [Fact]
    public void ChunkBoundaryState_MidChunkHitInFirst63BytesOfSpan_MatchesScalarReference()
    {
        // Specifically exercises ResolveEarliestHit lane 0 with tStart < 63 when
        // ChunkBoundaryState.Scan receives a span starting at index 0 mid-chunk
        // (chunkLength >= Minimum + 63) so no negative read before source[0] can occur.
        byte[] data = CreateDeterministicBytes(512 * 1024, 0x5CA2_002B_3003UL);
        int[] expected = CollectScalarCuts(data, Stable64K);
        Assert.True(expected.Length >= 3);

        // Find a natural cut well beyond Minimum + 63 and split the streaming input
        // 5, 16, 31, 32, 62, 63, and 64 bytes before that exact cut!
        int firstCut = expected[0];
        Assert.True(firstCut > Stable64K.Minimum + 128);

        foreach (int delta in new[] { 0, 1, 5, 16, 31, 32, 62, 63, 64 })
        {
            int split = firstCut - delta;
            var actual = new List<int>();
            var state = new ChunkBoundaryState(StableKernel);

            FeedSpan(ref state, data.AsSpan(0, split), actual);
            FeedSpan(ref state, data.AsSpan(split), actual);

            int rem = state.Finish();
            if (rem > 0)
            {
                actual.Add(rem);
            }

            Assert.Equal(expected, actual);
        }
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(16383)]
    [InlineData(16384)]
    [InlineData(16384 + 62)]
    [InlineData(16384 + 63)]
    [InlineData(16384 + 64)]
    [InlineData(65535)]
    [InlineData(65536)]
    [InlineData(262144)]
    public async Task ChunkScanner_EdgeLengthsAndBothSuites_MatchReference(int length)
    {
        byte[] data = CreateDeterministicBytes(length, 0x5CA2_002B_4004UL ^ (uint)length);

        foreach (HashSuiteId suite in new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 })
        {
            ChunkKernelChunk[] expected = ChunkingReference.Chunk(data, StableKernel, suite);
            var actual = new List<ChunkKernelChunk>();

            using var ms = new MemoryStream(data, writable: false);
            await ChunkScanner.ScanAsync(
                ms,
                (info, _, _) =>
                {
                    actual.Add(new ChunkKernelChunk(info.Offset, info.Length, info.Id));
                    return ValueTask.CompletedTask;
                },
                new ChunkScanOptions { HashSuite = suite });

            Assert.Equal(expected, actual);
        }
    }

    [Fact]
    public void AllZeroAndPeriodicInputs_MatchScalarReference()
    {
        byte[] zeros = new byte[600 * 1024];
        byte[] periodic = new byte[600 * 1024];
        for (int i = 0; i < periodic.Length; i++)
        {
            periodic[i] = (byte)((i * 37 + 13) % 17);
        }

        foreach (byte[] buf in new[] { zeros, periodic })
        {
            int[] expected = CollectScalarCuts(buf, Stable64K);
            int[] actual = CollectStreamingCuts(buf, StableKernel, [256 * 1024]);
            Assert.Equal(expected, actual);
        }
    }

    private static byte[] CreateDeterministicBytes(int length, ulong seed)
    {
        byte[] data = new byte[length];
        ulong state = seed;
        int i = 0;
        while (i < length)
        {
            state += 0x9E37_79B9_7F4A_7C15UL;
            ulong z = state;
            z = (z ^ (z >> 30)) * 0xBF58_476D_1CE4_E5B9UL;
            z = (z ^ (z >> 27)) * 0x94D0_49BB_1331_11EBUL;
            z ^= z >> 31;

            for (int b = 0; b < 8 && i < length; b++)
            {
                data[i++] = (byte)(z >> (b * 8));
            }
        }

        return data;
    }

    private static int[] CollectScalarCuts(byte[] data, FastCdcProfile profile)
    {
        var cuts = new List<int>();
        int offset = 0;
        while (offset < data.Length)
        {
            int len = FastCdcScalar.FindCut(data.AsSpan(offset), profile);
            cuts.Add(len);
            offset += len;
        }

        return [.. cuts];
    }

    private static int[] CollectParameterizedAvx2Cuts(byte[] data, FastCdcProfile profile, int lanes, int blockSize)
    {
        var cuts = new List<int>();
        int offset = 0;
        while (offset < data.Length)
        {
            ReadOnlySpan<byte> slice = data.AsSpan(offset);
            int remaining = Math.Min(slice.Length, profile.Maximum);
            int len;
            if (remaining <= profile.Minimum)
            {
                len = remaining;
            }
            else
            {
                int center = Math.Min(profile.Target, remaining);
                int prefixEnd = Math.Min(remaining, profile.Minimum + FastCdcAvx2.WindowWarmupBytes);
                ulong hash = 0;
                int hit = -1;

                for (int i = profile.Minimum; i < Math.Min(center, prefixEnd); i++)
                {
                    hash = unchecked((hash << 1) + FastCdcGearTable.Get(slice[i]));
                    if ((hash & profile.StrictMask) == 0)
                    {
                        hit = i;
                        break;
                    }
                }

                if (hit < 0 && center < prefixEnd)
                {
                    for (int i = center; i < prefixEnd; i++)
                    {
                        hash = unchecked((hash << 1) + FastCdcGearTable.Get(slice[i]));
                        if ((hash & profile.RelaxedMask) == 0)
                        {
                            hit = i;
                            break;
                        }
                    }
                }

                int pos = prefixEnd;
                if (hit < 0 && pos < center)
                {
                    hit = FastCdcAvx2.ScanRegionParameterized(slice, pos, center, profile.StrictMask, lanes, blockSize, ref hash);
                    pos = center;
                }

                if (hit < 0 && pos < remaining)
                {
                    hit = FastCdcAvx2.ScanRegionParameterized(slice, pos, remaining, profile.RelaxedMask, lanes, blockSize, ref hash);
                }

                len = hit >= 0 ? hit : remaining;
            }

            cuts.Add(len);
            offset += len;
        }

        return [.. cuts];
    }

    private static int[] CollectStreamingCuts(byte[] data, ChunkingKernelProfile profile, int[] schedule)
    {
        var cuts = new List<int>();
        var state = new ChunkBoundaryState(profile);
        int offset = 0;
        int step = 0;

        while (offset < data.Length)
        {
            int take = Math.Min(schedule[step++ % schedule.Length], data.Length - offset);
            FeedSpan(ref state, data.AsSpan(offset, take), cuts);
            offset += take;
        }

        int rem = state.Finish();
        if (rem > 0)
        {
            cuts.Add(rem);
        }

        return [.. cuts];
    }

    private static void FeedSpan(ref ChunkBoundaryState state, ReadOnlySpan<byte> span, List<int> cuts)
    {
        int index = 0;
        while (index < span.Length)
        {
            ChunkBoundaryScanResult res = state.Scan(span[index..]);
            index += res.Consumed;
            if (res.HasBoundary)
            {
                cuts.Add(res.CompletedChunkLength);
            }
        }
    }
}
