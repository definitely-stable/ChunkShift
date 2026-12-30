using System.Diagnostics;
using System.Globalization;
using System.Numerics;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics;
using System.Runtime.Intrinsics.Arm;
using System.Runtime.Intrinsics.X86;
using ChunkShift.Benchmarks.Lab;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Primitives;

namespace ChunkShift.Benchmarks;

/// <summary>
/// CORE011-SCAN-002 (#153) local research and measurement harness:
/// compares multi-lane scalar (002a), Vector256/Vector512 SIMD + Gear gather probe (002b),
/// and two-stage SS-CDC eager/lazy (002c) against production Scan, ScalarLocals, and ChainFloor.
/// </summary>
internal static class Scan002BenchmarkHarness
{
    private const int DataLength = 16 * 1024 * 1024;
    private const ulong DataSeed = 0xF08_5CA2_2026UL;
    private static readonly ulong[] GearTable = FastCdcGearTable.Values.ToArray();

    private delegate int FindCutFn(ReadOnlySpan<byte> source, FastCdcProfile profile);

    private sealed record KernelEntry(string Name, string Lane, FindCutFn Fn);

    public static int Run(string[] args)
    {
        int rounds = GetIntArg(args, "--rounds", 12);
        int warmupCalls = GetIntArg(args, "--warmup", 48);
        bool runEndToEnd = !args.Contains("--no-e2e");

        Console.WriteLine("=== CORE011-SCAN-002 Environment & ISA ===");
        Console.WriteLine($"Runtime: {RuntimeInformation.FrameworkDescription}");
        Console.WriteLine($"OS: {RuntimeInformation.OSDescription}");
        Console.WriteLine($"Arch: {RuntimeInformation.ProcessArchitecture}, Cores: {Environment.ProcessorCount}");
        Console.WriteLine($"SSE2={Sse2.IsSupported} AVX={Avx.IsSupported} AVX2={Avx2.IsSupported} AVX512F={Avx512F.IsSupported} AdvSimd={AdvSimd.IsSupported}");
        Console.WriteLine($"Vector256.IsHardwareAccelerated={Vector256.IsHardwareAccelerated} Vector512.IsHardwareAccelerated={Vector512.IsHardwareAccelerated}");
        Console.WriteLine();

        FastCdcProfile profile = FastCdcProfile.CreateStable64K();
        byte[] data = new byte[DataLength];
        new DeterministicPrng(DataSeed).Fill(data);

        int[] referenceCuts = CollectCuts(data, profile, FastCdcScalar.FindCut);
        long refChecksum = ComputeCutChecksum(referenceCuts);
        Console.WriteLine($"Reference 16 MiB: chunks={referenceCuts.Length}, checksum={refChecksum}");

        var kernels = BuildKernels();

        Console.WriteLine("\n=== Step 1: Exactness Verification (16 MiB + edge cases + all-zero + periodic + small profile) ===");
        VerifyAllKernels(kernels, data, profile, referenceCuts);

        Console.WriteLine("\n=== Step 2: 64-bit Gear Table Gather Throughput (002b prerequisite) ===");
        RunGatherProbe(data, rounds, warmupCalls);

        Console.WriteLine($"\n=== Step 3: Boundary Scan Kernels ({rounds} alternating rounds, 16 MiB/sample) ===");
        var kernelProfile = ChunkingKernelProfile.FastCdcGear(profile);
        var allVariants = new List<(string Name, string Lane, Func<long> RunFn)>
        {
            ("ProdScan", "baseline", () => BoundaryScanKernels.Scan(data, kernelProfile, null)),
            ("ScalarLocals", "baseline", () => BoundaryScanKernels.ScalarLocals(data, profile, null)),
            ("ChainFloor", "floor", () => (long)BoundaryScanKernels.ChainFloor(data, referenceCuts, profile)),
        };

        foreach (KernelEntry k in kernels)
        {
            FindCutFn fn = k.Fn;
            allVariants.Add((k.Name, k.Lane, () => RunCutKernel(data, profile, fn)));
        }

        allVariants.Add(("002c-SsCdcEager-4L", "002c", () => RunSsCdcEager4L(data, profile)));
        allVariants.Add(("002c-SsCdcLazy-4L-B1024", "002c", () => RunCutKernel(data, profile, FindCutSsCdcLazy4L1024)));
        VerifySsCdcEager(data, profile, referenceCuts);

        // Tier1 warmup with pauses so every method promotes from Tier0/OSR cleanly
        foreach (var v in allVariants)
        {
            long expected = v.RunFn();
            for (int w = 1; w <= warmupCalls; w++)
            {
                long actual = v.RunFn();
                if (actual != expected)
                {
                    throw new InvalidOperationException($"Non-deterministic result in {v.Name}");
                }
                if (w % 16 == 0) Thread.Sleep(40);
            }
        }
        Thread.Sleep(200);

        var samples = allVariants.ToDictionary(v => v.Name, _ => new List<double>(rounds));
        for (int r = 0; r < rounds; r++)
        {
            IEnumerable<(string Name, string Lane, Func<long> RunFn)> order =
                (r & 1) == 0 ? allVariants : Enumerable.Reverse(allVariants);

            foreach (var v in order)
            {
                long t0 = Stopwatch.GetTimestamp();
                long check = v.RunFn();
                double elapsedNs = Stopwatch.GetElapsedTime(t0).TotalNanoseconds;
                if (v.Lane != "floor" && check != refChecksum)
                {
                    throw new InvalidOperationException($"{v.Name} checksum mismatch: {check} != {refChecksum}");
                }
                samples[v.Name].Add(elapsedNs / data.Length);
            }
        }

        double prodP50 = Percentile(samples["ProdScan"], 0.50);
        double floorP50 = Percentile(samples["ChainFloor"], 0.50);

        Console.WriteLine($"{"Variant",-30} {"Lane",-10} {"p50 ns/B",10} {"p95 ns/B",10} {"min ns/B",10} {"GiB/s",8} {"vs Prod",9} {"vs Floor",9}");
        Console.WriteLine(new string('-', 104));

        string bestName = "ScalarLocals";
        double bestP50 = double.MaxValue;
        FindCutFn? bestFn = null;

        foreach (var v in allVariants)
        {
            List<double> s = samples[v.Name];
            double p50 = Percentile(s, 0.50);
            double p95 = Percentile(s, 0.95);
            double min = s.Min();
            double gibPerSec = (1e9 / p50) / (1024.0 * 1024.0 * 1024.0);
            Console.WriteLine(FormattableString.Invariant(
                $"{v.Name,-30} {v.Lane,-10} {p50,10:F4} {p95,10:F4} {min,10:F4} {gibPerSec,8:F2} {prodP50 / p50,8:F2}x {floorP50 / p50,8:F2}x"));

            KernelEntry? ke = kernels.FirstOrDefault(x => x.Name == v.Name);
            if (ke is not null && p50 < bestP50)
            {
                bestP50 = p50;
                bestName = v.Name;
                bestFn = ke.Fn;
            }
        }

        if (runEndToEnd && bestFn is not null)
        {
            Console.WriteLine($"\n=== Step 4: End-to-End In-Memory Cut + Hash ({bestName} vs ScalarLocals, {rounds} rounds, 16 MiB) ===");
            RunEndToEndComparison(data, profile, bestName, bestFn, rounds, warmupCalls);
        }

        return 0;
    }

    private static List<KernelEntry> BuildKernels()
    {
        var list = new List<KernelEntry>
        {
            new("002a-Scalar2L-B1024", "002a", (s, p) => FindCutScalar2L(s, p, 1024)),
            new("002a-Scalar2L-B2048", "002a", (s, p) => FindCutScalar2L(s, p, 2048)),
            new("002a-Scalar4L-B512", "002a", (s, p) => FindCutScalar4L(s, p, 512)),
            new("002a-Scalar4L-B1024", "002a", (s, p) => FindCutScalar4L(s, p, 1024)),
            new("002a-Scalar4L-B2048", "002a", (s, p) => FindCutScalar4L(s, p, 2048)),
            new("002a-Scalar4L-B4096", "002a", (s, p) => FindCutScalar4L(s, p, 4096)),
            new("002a-Scalar8L-B1024", "002a", (s, p) => FindCutScalar8L(s, p, 1024)),
        };

        if (Avx2.IsSupported)
        {
            list.Add(new("002b-Avx2Gather4L-B512", "002b", (s, p) => FindCutAvx2Gather4L(s, p, 512)));
            list.Add(new("002b-Avx2Gather4L-B1024", "002b", (s, p) => FindCutAvx2Gather4L(s, p, 1024)));
            list.Add(new("002b-Avx2Gather4L-B2048", "002b", (s, p) => FindCutAvx2Gather4L(s, p, 2048)));
            list.Add(new("002b-Avx2Gather8L-B1024", "002b", (s, p) => FindCutAvx2Gather8L(s, p, 1024)));
            list.Add(new("002b-Avx2Load4L-B1024", "002b", (s, p) => FindCutAvx2Load4L(s, p, 1024)));
            list.Add(new("002b-Avx2Load4L-B2048", "002b", (s, p) => FindCutAvx2Load4L(s, p, 2048)));
            list.Add(new("002b-Avx2Load8L-B512", "002b", (s, p) => FindCutAvx2Load8L(s, p, 512)));
            list.Add(new("002b-Avx2Load8L-B1024", "002b", (s, p) => FindCutAvx2Load8L(s, p, 1024)));
            list.Add(new("002b-Avx2Load8L-B2048", "002b", (s, p) => FindCutAvx2Load8L(s, p, 2048)));
        }

        if (Avx512F.IsSupported)
        {
            list.Add(new("002b-Avx512Gather8L-B1024", "002b", (s, p) => FindCutAvx512Gather8L(s, p, 1024)));
        }

        return list;
    }

    private static void VerifyAllKernels(List<KernelEntry> kernels, byte[] data, FastCdcProfile profile, int[] referenceCuts)
    {
        byte[] allZero = new byte[512 * 1024];
        byte[] periodic = new byte[512 * 1024];
        for (int i = 0; i < periodic.Length; i++)
        {
            periodic[i] = (byte)((i * 37 + 13) % 17);
        }

        var extraCases = new List<(string Name, byte[] Buf)>
        {
            ("all-zero-512k", allZero),
            ("periodic-512k", periodic),
            ("len-min+62", data[..(profile.Minimum + 62)]),
            ("len-min+63", data[..(profile.Minimum + 63)]),
            ("len-min+64", data[..(profile.Minimum + 64)]),
            ("len-target+128", data[..(profile.Target + 128)]),
            ("len-max", data[..profile.Maximum]),
        };

        var smallProfile = new FastCdcProfile(128, 512, 2048);
        byte[] smallData = data[..65536];
        int[] smallRef = CollectCuts(smallData, smallProfile, FastCdcScalar.FindCut);
        var extraRefs = extraCases.Select(c => (c.Name, c.Buf, Cuts: CollectCuts(c.Buf, profile, FastCdcScalar.FindCut))).ToList();

        foreach (KernelEntry k in kernels)
        {
            int[] cuts = CollectCuts(data, profile, k.Fn);
            if (!cuts.SequenceEqual(referenceCuts))
            {
                throw new InvalidOperationException($"EXACTNESS FAILURE in {k.Name} on 16 MiB random data!");
            }

            foreach (var ec in extraRefs)
            {
                int[] ecCuts = CollectCuts(ec.Buf, profile, k.Fn);
                if (!ecCuts.SequenceEqual(ec.Cuts))
                {
                    throw new InvalidOperationException($"EXACTNESS FAILURE in {k.Name} on {ec.Name}!");
                }
            }

            int[] sCuts = CollectCuts(smallData, smallProfile, k.Fn);
            if (!sCuts.SequenceEqual(smallRef))
            {
                throw new InvalidOperationException($"EXACTNESS FAILURE in {k.Name} on small profile!");
            }
        }

        int[] lazyCuts = CollectCuts(data, profile, FindCutSsCdcLazy4L1024);
        if (!lazyCuts.SequenceEqual(referenceCuts))
        {
            throw new InvalidOperationException("EXACTNESS FAILURE in 002c-SsCdcLazy-4L-B1024!");
        }

        Console.WriteLine($"ALL {kernels.Count + 1} kernels passed 100% exact cut equivalence across 16 MiB + 7 edge/adversarial cases + small profile.");
    }

    private static void VerifySsCdcEager(byte[] data, FastCdcProfile profile, int[] referenceCuts)
    {
        var cuts = new List<int>();
        _ = RunSsCdcEager4L(data, profile, cuts);
        if (!cuts.SequenceEqual(referenceCuts))
        {
            throw new InvalidOperationException("EXACTNESS FAILURE in 002c-SsCdcEager-4L!");
        }
        Console.WriteLine("002c-SsCdcEager-4L passed 100% exact cut equivalence on 16 MiB.");
    }

    private static void RunGatherProbe(byte[] data, int rounds, int warmupCalls)
    {
        var probes = new List<(string Name, Func<ulong> Fn)>
        {
            ("Chain-Scalar1L", () => ProbeScalar1L(data)),
            ("Chain-Scalar2L", () => ProbeScalar2L(data)),
            ("Chain-Scalar4L", () => ProbeScalar4L(data)),
        };
        if (Avx2.IsSupported)
        {
            probes.Add(("Chain-Avx2Gather4L-B1", () => ProbeAvx2Gather4LByte(data)));
            probes.Add(("Chain-Avx2Gather4L-U32", () => ProbeAvx2Gather4LU32(data)));
            probes.Add(("Chain-Avx2Gather8L-U32", () => ProbeAvx2Gather8LU32(data)));
            probes.Add(("Chain-Avx2Load4L", () => ProbeAvx2Load4L(data)));
            probes.Add(("Chain-Avx2Load8L", () => ProbeAvx2Load8L(data)));
        }

        foreach (var p in probes)
        {
            for (int w = 1; w <= warmupCalls; w++)
            {
                _ = p.Fn();
                if (w % 16 == 0) Thread.Sleep(30);
            }
        }
        Thread.Sleep(150);

        var timings = probes.ToDictionary(p => p.Name, _ => new List<double>(rounds));
        ulong sink = 0;
        for (int r = 0; r < rounds; r++)
        {
            IEnumerable<(string Name, Func<ulong> Fn)> order = (r & 1) == 0 ? probes : Enumerable.Reverse(probes);
            foreach (var p in order)
            {
                long t0 = Stopwatch.GetTimestamp();
                sink ^= p.Fn();
                double ns = Stopwatch.GetElapsedTime(t0).TotalNanoseconds;
                timings[p.Name].Add(ns / data.Length);
            }
        }

        double scalar1P50 = Percentile(timings["Chain-Scalar1L"], 0.50);
        Console.WriteLine($"{"Probe (no predicate)",-26} {"p50 ns/B",10} {"p95 ns/B",10} {"min ns/B",10} {"GiB/s",8} {"vs 1L",8}  (sink=0x{sink:x16})");
        foreach (var p in probes)
        {
            double p50 = Percentile(timings[p.Name], 0.50);
            double p95 = Percentile(timings[p.Name], 0.95);
            double min = timings[p.Name].Min();
            double gib = (1e9 / p50) / (1024.0 * 1024.0 * 1024.0);
            Console.WriteLine(FormattableString.Invariant($"{p.Name,-26} {p50,10:F4} {p95,10:F4} {min,10:F4} {gib,8:F2} {scalar1P50 / p50,7:F2}x"));
        }
    }

    private static void RunEndToEndComparison(
        byte[] data,
        FastCdcProfile profile,
        string bestName,
        FindCutFn bestFn,
        int rounds,
        int warmupCalls)
    {
        HashSuiteId[] suites = [HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1];
        foreach (HashSuiteId suite in suites)
        {
            ChunkKernelChunk[] expected = ChunkingReference.Chunk(data, ChunkingKernelProfile.FastCdcGear(profile), suite);
            VerifyE2E(data, profile, suite, bestFn, expected);

            for (int w = 0; w < Math.Min(warmupCalls, 16); w++)
            {
                _ = RunE2E(data, profile, suite, FastCdcScalar.FindCut);
                _ = RunE2E(data, profile, suite, bestFn);
            }
            Thread.Sleep(100);

            var baseMs = new List<double>(rounds);
            var candMs = new List<double>(rounds);
            for (int r = 0; r < rounds; r++)
            {
                if ((r & 1) == 0)
                {
                    long t0 = Stopwatch.GetTimestamp();
                    _ = RunE2E(data, profile, suite, FastCdcScalar.FindCut);
                    baseMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);

                    t0 = Stopwatch.GetTimestamp();
                    _ = RunE2E(data, profile, suite, bestFn);
                    candMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);
                }
                else
                {
                    long t0 = Stopwatch.GetTimestamp();
                    _ = RunE2E(data, profile, suite, bestFn);
                    candMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);

                    t0 = Stopwatch.GetTimestamp();
                    _ = RunE2E(data, profile, suite, FastCdcScalar.FindCut);
                    baseMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);
                }
            }

            double bp50 = Percentile(baseMs, 0.50);
            double bp95 = Percentile(baseMs, 0.95);
            double cp50 = Percentile(candMs, 0.50);
            double cp95 = Percentile(candMs, 0.95);
            double bMiB = 16.0 / (bp50 / 1000.0);
            double cMiB = 16.0 / (cp50 / 1000.0);
            Console.WriteLine(FormattableString.Invariant(
                $"Suite={suite.Value,-24} Baseline p50={bp50:F3}ms ({bMiB:F1} MiB/s, p95={bp95:F3}ms) | {bestName} p50={cp50:F3}ms ({cMiB:F1} MiB/s, p95={cp95:F3}ms) | gain={((bp50 / cp50) - 1) * 100:+0.0;-0.0}% ({bp50 / cp50:F2}x)"));
        }
    }

    private static void VerifyE2E(byte[] data, FastCdcProfile profile, HashSuiteId suite, FindCutFn fn, ChunkKernelChunk[] expected)
    {
        int offset = 0;
        int idx = 0;
        while (offset < data.Length)
        {
            int len = fn(data.AsSpan(offset), profile);
            Hash256 h = HashSuiteHasher.Hash(suite, data.AsSpan(offset, len));
            if (idx >= expected.Length || expected[idx].Offset != offset || expected[idx].Length != len || expected[idx].Id != new ChunkId(h))
            {
                throw new InvalidOperationException($"E2E ChunkId mismatch at chunk {idx} for {suite.Value}!");
            }
            offset += len;
            idx++;
        }
        if (idx != expected.Length) throw new InvalidOperationException("E2E chunk count mismatch!");
    }

    private static ulong RunE2E(byte[] data, FastCdcProfile profile, HashSuiteId suite, FindCutFn fn)
    {
        int offset = 0;
        ulong acc = 0;
        while (offset < data.Length)
        {
            int len = fn(data.AsSpan(offset), profile);
            Hash256 h = HashSuiteHasher.Hash(suite, data.AsSpan(offset, len));
            acc ^= (uint)h.GetHashCode();
            offset += len;
        }
        return acc;
    }

    // =========================================================================
    // Gather / Chain-only Probes (no predicate)
    // =========================================================================

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeScalar1L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        ulong h = 0;
        int len = data.Length;
        for (int i = 0; i < len; i++)
        {
            h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
        }
        return h;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeScalar2L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 2;
        ulong h0 = 0, h1 = 0;
        ref byte p0 = ref src;
        ref byte p1 = ref Unsafe.Add(ref src, q);
        for (int i = 0; i < q; i++)
        {
            h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)));
            h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i)));
        }
        return h0 ^ h1;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeScalar4L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 4;
        ulong h0 = 0, h1 = 0, h2 = 0, h3 = 0;
        ref byte p0 = ref src;
        ref byte p1 = ref Unsafe.Add(ref src, q);
        ref byte p2 = ref Unsafe.Add(ref src, 2 * q);
        ref byte p3 = ref Unsafe.Add(ref src, 3 * q);
        for (int i = 0; i < q; i++)
        {
            h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)));
            h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i)));
            h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, i)));
            h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, i)));
        }
        return h0 ^ h1 ^ h2 ^ h3;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe ulong ProbeAvx2Gather4LByte(byte[] data)
    {
        int q = data.Length / 4;
        Vector256<ulong> h = Vector256<ulong>.Zero;
        fixed (byte* pSrc = data)
        fixed (ulong* pTbl = GearTable)
        {
            byte* p0 = pSrc, p1 = pSrc + q, p2 = pSrc + 2 * q, p3 = pSrc + 3 * q;
            for (int i = 0; i < q; i++)
            {
                Vector128<int> idx = Vector128.Create((int)p0[i], (int)p1[i], (int)p2[i], (int)p3[i]);
                Vector256<ulong> g = Avx2.GatherVector256(pTbl, idx, 8);
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), g);
            }
        }
        return h.GetElement(0) ^ h.GetElement(1) ^ h.GetElement(2) ^ h.GetElement(3);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe ulong ProbeAvx2Gather4LU32(byte[] data)
    {
        int q = data.Length / 4;
        Vector256<ulong> h = Vector256<ulong>.Zero;
        Vector128<uint> vFF = Vector128.Create(0xFFu);
        fixed (byte* pSrc = data)
        fixed (ulong* pTbl = GearTable)
        {
            byte* p0 = pSrc, p1 = pSrc + q, p2 = pSrc + 2 * q, p3 = pSrc + 3 * q;
            for (int i = 0; i < q; i += 4)
            {
                Vector128<uint> w = Vector128.Create(*(uint*)(p0 + i), *(uint*)(p1 + i), *(uint*)(p2 + i), *(uint*)(p3 + i));

                Vector256<ulong> g0 = Avx2.GatherVector256(pTbl, Avx2.And(w, vFF).AsInt32(), 8);
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), g0);

                Vector256<ulong> g1 = Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(w, 8), vFF).AsInt32(), 8);
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), g1);

                Vector256<ulong> g2 = Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(w, 16), vFF).AsInt32(), 8);
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), g2);

                Vector256<ulong> g3 = Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(w, 24).AsInt32(), 8);
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), g3);
            }
        }
        return h.GetElement(0) ^ h.GetElement(1) ^ h.GetElement(2) ^ h.GetElement(3);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe ulong ProbeAvx2Gather8LU32(byte[] data)
    {
        int q = data.Length / 8;
        Vector256<ulong> hA = Vector256<ulong>.Zero;
        Vector256<ulong> hB = Vector256<ulong>.Zero;
        Vector128<uint> vFF = Vector128.Create(0xFFu);
        fixed (byte* pSrc = data)
        fixed (ulong* pTbl = GearTable)
        {
            byte* p0 = pSrc, p1 = pSrc + q, p2 = pSrc + 2 * q, p3 = pSrc + 3 * q;
            byte* p4 = pSrc + 4 * q, p5 = pSrc + 5 * q, p6 = pSrc + 6 * q, p7 = pSrc + 7 * q;
            for (int i = 0; i < q; i += 4)
            {
                Vector128<uint> wA = Vector128.Create(*(uint*)(p0 + i), *(uint*)(p1 + i), *(uint*)(p2 + i), *(uint*)(p3 + i));
                Vector128<uint> wB = Vector128.Create(*(uint*)(p4 + i), *(uint*)(p5 + i), *(uint*)(p6 + i), *(uint*)(p7 + i));

                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(wA, vFF).AsInt32(), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(wB, vFF).AsInt32(), 8));

                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wA, 8), vFF).AsInt32(), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wB, 8), vFF).AsInt32(), 8));

                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wA, 16), vFF).AsInt32(), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wB, 16), vFF).AsInt32(), 8));

                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(wA, 24).AsInt32(), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(wB, 24).AsInt32(), 8));
            }
        }
        Vector256<ulong> x = Avx2.Xor(hA, hB);
        return x.GetElement(0) ^ x.GetElement(1) ^ x.GetElement(2) ^ x.GetElement(3);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeAvx2Load4L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 4;
        Vector256<ulong> h = Vector256<ulong>.Zero;
        ref byte p0 = ref src;
        ref byte p1 = ref Unsafe.Add(ref src, q);
        ref byte p2 = ref Unsafe.Add(ref src, 2 * q);
        ref byte p3 = ref Unsafe.Add(ref src, 3 * q);
        for (int i = 0; i < q; i++)
        {
            Vector256<ulong> g = Vector256.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p2, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p3, i)));
            h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), g);
        }
        return h.GetElement(0) ^ h.GetElement(1) ^ h.GetElement(2) ^ h.GetElement(3);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeAvx2Load8L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 8;
        Vector256<ulong> hA = Vector256<ulong>.Zero;
        Vector256<ulong> hB = Vector256<ulong>.Zero;
        ref byte p0 = ref src;
        ref byte p1 = ref Unsafe.Add(ref src, q);
        ref byte p2 = ref Unsafe.Add(ref src, 2 * q);
        ref byte p3 = ref Unsafe.Add(ref src, 3 * q);
        ref byte p4 = ref Unsafe.Add(ref src, 4 * q);
        ref byte p5 = ref Unsafe.Add(ref src, 5 * q);
        ref byte p6 = ref Unsafe.Add(ref src, 6 * q);
        ref byte p7 = ref Unsafe.Add(ref src, 7 * q);
        for (int i = 0; i < q; i++)
        {
            Vector256<ulong> gA = Vector256.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p2, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p3, i)));
            Vector256<ulong> gB = Vector256.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p4, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p5, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p6, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p7, i)));
            hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), gA);
            hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), gB);
        }
        Vector256<ulong> x = Avx2.Xor(hA, hB);
        return x.GetElement(0) ^ x.GetElement(1) ^ x.GetElement(2) ^ x.GetElement(3);
    }

    // =========================================================================
    // Shared Exact Prefix & Cold Hit Resolver (zero inner-loop register saving!)
    // =========================================================================

    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    private static bool ScanPrefix63(
        ReadOnlySpan<byte> source,
        FastCdcProfile profile,
        int remaining,
        int center,
        out int pos,
        out ulong hash,
        out int cut)
    {
        int prefixEnd = Math.Min(remaining, profile.Minimum + 63);
        int strictPrefixEnd = Math.Min(center, prefixEnd);
        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        ulong h = 0;
        ulong strictMask = profile.StrictMask;

        for (int i = profile.Minimum; i < strictPrefixEnd; i++)
        {
            h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
            if ((h & strictMask) == 0)
            {
                pos = i;
                hash = h;
                cut = i;
                return true;
            }
        }

        if (strictPrefixEnd < prefixEnd)
        {
            ulong relaxedMask = profile.RelaxedMask;
            for (int i = strictPrefixEnd; i < prefixEnd; i++)
            {
                h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
                if ((h & relaxedMask) == 0)
                {
                    pos = i;
                    hash = h;
                    cut = i;
                    return true;
                }
            }
        }

        pos = prefixEnd;
        hash = h;
        cut = remaining;
        return prefixEnd >= remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    private static int ScanTailScalar(
        ref byte src,
        ref ulong tbl,
        int pos,
        int end,
        ulong mask,
        ref ulong hash)
    {
        ulong h = hash;
        for (int i = pos; i < end; i++)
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

    // Cold exact resolver: recomputes 63-byte window hash for each lane at tStart
    // (always valid because pos >= Minimum + 63, so laneBase + tStart - 63 >= Minimum!).
    // Zero register pressure added to the hot inner loop!
    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int ResolveLanesFromWindow(
        ref byte src,
        ref ulong tbl,
        int pos,
        int lanes,
        int blockSize,
        int tStart,
        ulong mask)
    {
        for (int lane = 0; lane < lanes; lane++)
        {
            int start = pos + lane * blockSize + tStart;
            int end = pos + (lane + 1) * blockSize;
            ulong h = 0;
            for (int w = start - 63; w < start; w++)
            {
                h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, w)));
            }
            for (int i = start; i < end; i++)
            {
                h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
                if ((h & mask) == 0) return i;
            }
        }
        return -1;
    }

    // =========================================================================
    // 002a: Register-Frugal Scalar 2-lane, 4-lane, 8-lane (group OR-reduction)
    // =========================================================================

    private static int FindCutScalar2L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanRegionScalar2L(ref src, ref tbl, pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }
        if (pos < remaining)
        {
            int hit = ScanRegionScalar2L(ref src, ref tbl, pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanRegionScalar2L(ref byte src, ref ulong tbl, int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 2 * blockSize;
        ulong h0 = hash;
        while (pos + stride <= end)
        {
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ulong h1 = 0;
            ref byte w1 = ref Unsafe.Add(ref src, pos + blockSize - 63);
            for (int w = 0; w < 63; w++)
            {
                h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref w1, w)));
            }

            for (int t = 0; t < blockSize; t += 8)
            {
                ulong any = 0;
                for (int b = 0; b < 8; b++)
                {
                    int off = t + b;
                    h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)));
                    h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    any |= unchecked(((h0 & mask) - 1) | ((h1 & mask) - 1));
                }
                if ((long)any < 0)
                {
                    return ResolveLanesFromWindow(ref src, ref tbl, pos, 2, blockSize, t, mask);
                }
            }
            h0 = h1;
            pos += stride;
        }
        hash = h0;
        return ScanTailScalar(ref src, ref tbl, pos, end, mask, ref hash);
    }

    private static int FindCutScalar4L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanRegionScalar4L(ref src, ref tbl, pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }
        if (pos < remaining)
        {
            int hit = ScanRegionScalar4L(ref src, ref tbl, pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanRegionScalar4L(ref byte src, ref ulong tbl, int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 4 * blockSize;
        ulong h0 = hash;
        while (pos + stride <= end)
        {
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ref byte p2 = ref Unsafe.Add(ref p1, blockSize);
            ref byte p3 = ref Unsafe.Add(ref p2, blockSize);

            ulong h1 = 0, h2 = 0, h3 = 0;
            ref byte w1 = ref Unsafe.Add(ref src, pos + blockSize - 63);
            ref byte w2 = ref Unsafe.Add(ref w1, blockSize);
            ref byte w3 = ref Unsafe.Add(ref w2, blockSize);
            for (int w = 0; w < 63; w++)
            {
                h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref w1, w)));
                h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref w2, w)));
                h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref w3, w)));
            }

            // 16-byte group OR-reduction: zero saved hashes, 1 branch per 64 bytes!
            for (int t = 0; t < blockSize; t += 16)
            {
                ulong any = 0;
                int tEnd = t + 16;
                for (int off = t; off < tEnd; off++)
                {
                    h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)));
                    h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)));
                    h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                    any |= unchecked(((h0 & mask) - 1) | ((h1 & mask) - 1) | ((h2 & mask) - 1) | ((h3 & mask) - 1));
                }
                if ((long)any < 0)
                {
                    return ResolveLanesFromWindow(ref src, ref tbl, pos, 4, blockSize, t, mask);
                }
            }

            h0 = h3;
            pos += stride;
        }
        hash = h0;
        return ScanTailScalar(ref src, ref tbl, pos, end, mask, ref hash);
    }

    private static int FindCutScalar8L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanRegionScalar8L(ref src, ref tbl, pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }
        if (pos < remaining)
        {
            int hit = ScanRegionScalar8L(ref src, ref tbl, pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanRegionScalar8L(ref byte src, ref ulong tbl, int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 8 * blockSize;
        ulong h0 = hash;
        while (pos + stride <= end)
        {
            int p0 = pos;
            ulong h1 = 0, h2 = 0, h3 = 0, h4 = 0, h5 = 0, h6 = 0, h7 = 0;
            for (int w = -63; w < 0; w++)
            {
                h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + blockSize + w)));
                h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 2 * blockSize + w)));
                h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 3 * blockSize + w)));
                h4 = unchecked((h4 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 4 * blockSize + w)));
                h5 = unchecked((h5 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 5 * blockSize + w)));
                h6 = unchecked((h6 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 6 * blockSize + w)));
                h7 = unchecked((h7 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 7 * blockSize + w)));
            }

            for (int t = 0; t < blockSize; t += 16)
            {
                ulong any = 0;
                int tEnd = t + 16;
                for (int off = t; off < tEnd; off++)
                {
                    h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + off)));
                    h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + blockSize + off)));
                    h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 2 * blockSize + off)));
                    h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 3 * blockSize + off)));
                    h4 = unchecked((h4 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 4 * blockSize + off)));
                    h5 = unchecked((h5 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 5 * blockSize + off)));
                    h6 = unchecked((h6 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 6 * blockSize + off)));
                    h7 = unchecked((h7 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, p0 + 7 * blockSize + off)));
                    any |= unchecked(((h0 & mask) - 1) | ((h1 & mask) - 1) | ((h2 & mask) - 1) | ((h3 & mask) - 1) |
                                     ((h4 & mask) - 1) | ((h5 & mask) - 1) | ((h6 & mask) - 1) | ((h7 & mask) - 1));
                }
                if ((long)any < 0)
                {
                    return ResolveLanesFromWindow(ref src, ref tbl, pos, 8, blockSize, t, mask);
                }
            }
            h0 = h7;
            pos += stride;
        }
        hash = h0;
        return ScanTailScalar(ref src, ref tbl, pos, end, mask, ref hash);
    }

    // =========================================================================
    // 002b: AVX2 U32-Batched Gather 4L / 8L, AVX2 Direct Load 4L / 8L, AVX-512 8L
    // =========================================================================

    private static unsafe int FindCutAvx2Gather4L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        fixed (byte* pSrc = source)
        fixed (ulong* pTbl = GearTable)
        {
            if (pos < center)
            {
                int hit = ScanRegionAvx2Gather4L(pSrc, pTbl, pos, center, profile.StrictMask, blockSize, ref hash);
                if (hit >= 0) return hit;
                pos = center;
            }
            if (pos < remaining)
            {
                int hit = ScanRegionAvx2Gather4L(pSrc, pTbl, pos, remaining, profile.RelaxedMask, blockSize, ref hash);
                if (hit >= 0) return hit;
            }
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe int ScanRegionAvx2Gather4L(byte* pSrc, ulong* pTbl, int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 4 * blockSize;
        Vector256<ulong> vMask = Vector256.Create(mask);
        Vector256<ulong> vZero = Vector256<ulong>.Zero;
        Vector128<uint> vFF = Vector128.Create(0xFFu);
        ulong h0 = hash;

        while (pos + stride <= end)
        {
            byte* p0 = pSrc + pos;
            byte* p1 = p0 + blockSize;
            byte* p2 = p1 + blockSize;
            byte* p3 = p2 + blockSize;

            // Warmup lanes 1..3 (63 bytes = 15*4 + 3)
            Vector256<ulong> h = vZero;
            byte* w1 = p1 - 63, w2 = p2 - 63, w3 = p3 - 63;
            for (int i = 0; i < 60; i += 4)
            {
                Vector128<uint> w = Vector128.Create(0u, *(uint*)(w1 + i), *(uint*)(w2 + i), *(uint*)(w3 + i));
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, Avx2.And(w, vFF).AsInt32(), 8));
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(w, 8), vFF).AsInt32(), 8));
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(w, 16), vFF).AsInt32(), 8));
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(w, 24).AsInt32(), 8));
            }
            for (int i = 60; i < 63; i++)
            {
                Vector128<int> idx = Vector128.Create(0, (int)w1[i], (int)w2[i], (int)w3[i]);
                h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, idx, 8));
            }
            h = h.WithElement(0, h0);

            // 16-byte group = 4x uint loads per lane = 64 bytes per vptest!
            for (int t = 0; t < blockSize; t += 16)
            {
                Vector256<ulong> acc = vZero;
                for (int off = t; off < t + 16; off += 4)
                {
                    Vector128<uint> w = Vector128.Create(*(uint*)(p0 + off), *(uint*)(p1 + off), *(uint*)(p2 + off), *(uint*)(p3 + off));

                    h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, Avx2.And(w, vFF).AsInt32(), 8));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(h, vMask), vZero));

                    h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(w, 8), vFF).AsInt32(), 8));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(h, vMask), vZero));

                    h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(w, 16), vFF).AsInt32(), 8));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(h, vMask), vZero));

                    h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(w, 24).AsInt32(), 8));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(h, vMask), vZero));
                }

                if (!Avx.TestZ(acc, acc))
                {
                    return ResolveLanesFromWindow(ref Unsafe.AsRef<byte>(pSrc), ref Unsafe.AsRef<ulong>(pTbl), pos, 4, blockSize, t, mask);
                }
            }

            h0 = h.GetElement(3);
            pos += stride;
        }

        hash = h0;
        return ScanTailScalar(ref Unsafe.AsRef<byte>(pSrc), ref Unsafe.AsRef<ulong>(pTbl), pos, end, mask, ref hash);
    }

    private static unsafe int FindCutAvx2Gather8L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        fixed (byte* pSrc = source)
        fixed (ulong* pTbl = GearTable)
        {
            if (pos < center)
            {
                int hit = ScanRegionAvx2Gather8L(pSrc, pTbl, pos, center, profile.StrictMask, blockSize, ref hash);
                if (hit >= 0) return hit;
                pos = center;
            }
            if (pos < remaining)
            {
                int hit = ScanRegionAvx2Gather8L(pSrc, pTbl, pos, remaining, profile.RelaxedMask, blockSize, ref hash);
                if (hit >= 0) return hit;
            }
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe int ScanRegionAvx2Gather8L(byte* pSrc, ulong* pTbl, int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 8 * blockSize;
        Vector256<ulong> vMask = Vector256.Create(mask);
        Vector256<ulong> vZero = Vector256<ulong>.Zero;
        Vector128<uint> vFF = Vector128.Create(0xFFu);
        ulong h0 = hash;

        while (pos + stride <= end)
        {
            byte* p0 = pSrc + pos;
            byte* p1 = p0 + blockSize;
            byte* p2 = p1 + blockSize;
            byte* p3 = p2 + blockSize;
            byte* p4 = p3 + blockSize;
            byte* p5 = p4 + blockSize;
            byte* p6 = p5 + blockSize;
            byte* p7 = p6 + blockSize;

            Vector256<ulong> hA = vZero, hB = vZero;
            for (int i = -63; i < -3; i += 4)
            {
                Vector128<uint> wA = Vector128.Create(0u, *(uint*)(p1 + i), *(uint*)(p2 + i), *(uint*)(p3 + i));
                Vector128<uint> wB = Vector128.Create(*(uint*)(p4 + i), *(uint*)(p5 + i), *(uint*)(p6 + i), *(uint*)(p7 + i));
                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(wA, vFF).AsInt32(), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(wB, vFF).AsInt32(), 8));
                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wA, 8), vFF).AsInt32(), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wB, 8), vFF).AsInt32(), 8));
                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wA, 16), vFF).AsInt32(), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wB, 16), vFF).AsInt32(), 8));
                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(wA, 24).AsInt32(), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(wB, 24).AsInt32(), 8));
            }
            for (int i = -3; i < 0; i++)
            {
                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Vector128.Create(0, (int)p1[i], (int)p2[i], (int)p3[i]), 8));
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Vector128.Create((int)p4[i], (int)p5[i], (int)p6[i], (int)p7[i]), 8));
            }
            hA = hA.WithElement(0, h0);

            for (int t = 0; t < blockSize; t += 16)
            {
                Vector256<ulong> acc = vZero;
                for (int off = t; off < t + 16; off += 4)
                {
                    Vector128<uint> wA = Vector128.Create(*(uint*)(p0 + off), *(uint*)(p1 + off), *(uint*)(p2 + off), *(uint*)(p3 + off));
                    Vector128<uint> wB = Vector128.Create(*(uint*)(p4 + off), *(uint*)(p5 + off), *(uint*)(p6 + off), *(uint*)(p7 + off));

                    hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(wA, vFF).AsInt32(), 8));
                    hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(wB, vFF).AsInt32(), 8));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hA, vMask), vZero));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hB, vMask), vZero));

                    hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wA, 8), vFF).AsInt32(), 8));
                    hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wB, 8), vFF).AsInt32(), 8));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hA, vMask), vZero));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hB, vMask), vZero));

                    hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wA, 16), vFF).AsInt32(), 8));
                    hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.And(Avx2.ShiftRightLogical(wB, 16), vFF).AsInt32(), 8));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hA, vMask), vZero));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hB, vMask), vZero));

                    hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(wA, 24).AsInt32(), 8));
                    hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), Avx2.GatherVector256(pTbl, Avx2.ShiftRightLogical(wB, 24).AsInt32(), 8));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hA, vMask), vZero));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hB, vMask), vZero));
                }

                if (!Avx.TestZ(acc, acc))
                {
                    return ResolveLanesFromWindow(ref Unsafe.AsRef<byte>(pSrc), ref Unsafe.AsRef<ulong>(pTbl), pos, 8, blockSize, t, mask);
                }
            }

            h0 = hB.GetElement(3);
            pos += stride;
        }

        hash = h0;
        return ScanTailScalar(ref Unsafe.AsRef<byte>(pSrc), ref Unsafe.AsRef<ulong>(pTbl), pos, end, mask, ref hash);
    }

    private static int FindCutAvx2Load4L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanRegionAvx2Load4L(ref src, ref tbl, pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }
        if (pos < remaining)
        {
            int hit = ScanRegionAvx2Load4L(ref src, ref tbl, pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanRegionAvx2Load4L(ref byte src, ref ulong tbl, int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 4 * blockSize;
        Vector256<ulong> vMask = Vector256.Create(mask);
        Vector256<ulong> vZero = Vector256<ulong>.Zero;
        ulong h0 = hash;

        while (pos + stride <= end)
        {
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ref byte p2 = ref Unsafe.Add(ref p1, blockSize);
            ref byte p3 = ref Unsafe.Add(ref p2, blockSize);

            ulong w1 = 0, w2 = 0, w3 = 0;
            ref byte r1 = ref Unsafe.Add(ref src, pos + blockSize - 63);
            ref byte r2 = ref Unsafe.Add(ref r1, blockSize);
            ref byte r3 = ref Unsafe.Add(ref r2, blockSize);
            for (int w = 0; w < 63; w++)
            {
                w1 = unchecked((w1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref r1, w)));
                w2 = unchecked((w2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref r2, w)));
                w3 = unchecked((w3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref r3, w)));
            }

            Vector256<ulong> h = Vector256.Create(h0, w1, w2, w3);

            for (int t = 0; t < blockSize; t += 16)
            {
                Vector256<ulong> acc = vZero;
                int tEnd = t + 16;
                for (int off = t; off < tEnd; off++)
                {
                    Vector256<ulong> g = Vector256.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                    h = Avx2.Add(Avx2.ShiftLeftLogical(h, 1), g);
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(h, vMask), vZero));
                }

                if (!Avx.TestZ(acc, acc))
                {
                    return ResolveLanesFromWindow(ref src, ref tbl, pos, 4, blockSize, t, mask);
                }
            }

            h0 = h.GetElement(3);
            pos += stride;
        }

        hash = h0;
        return ScanTailScalar(ref src, ref tbl, pos, end, mask, ref hash);
    }

    private static int FindCutAvx2Load8L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanRegionAvx2Load8L(ref src, ref tbl, pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }
        if (pos < remaining)
        {
            int hit = ScanRegionAvx2Load8L(ref src, ref tbl, pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanRegionAvx2Load8L(ref byte src, ref ulong tbl, int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 8 * blockSize;
        Vector256<ulong> vMask = Vector256.Create(mask);
        Vector256<ulong> vZero = Vector256<ulong>.Zero;
        ulong h0 = hash;

        while (pos + stride <= end)
        {
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ref byte p2 = ref Unsafe.Add(ref p1, blockSize);
            ref byte p3 = ref Unsafe.Add(ref p2, blockSize);
            ref byte p4 = ref Unsafe.Add(ref p3, blockSize);
            ref byte p5 = ref Unsafe.Add(ref p4, blockSize);
            ref byte p6 = ref Unsafe.Add(ref p5, blockSize);
            ref byte p7 = ref Unsafe.Add(ref p6, blockSize);

            Vector256<ulong> hA = vZero;
            Vector256<ulong> hB = vZero;
            for (int w = -63; w < 0; w++)
            {
                Vector256<ulong> gA = Vector256.Create(
                    0UL,
                    Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + blockSize + w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + 2 * blockSize + w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + 3 * blockSize + w)));
                Vector256<ulong> gB = Vector256.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + 4 * blockSize + w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + 5 * blockSize + w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + 6 * blockSize + w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + 7 * blockSize + w)));
                hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), gA);
                hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), gB);
            }
            hA = hA.WithElement(0, h0);

            for (int t = 0; t < blockSize; t += 32)
            {
                Vector256<ulong> acc = vZero;
                int tEnd = t + 32;
                for (int off = t; off < tEnd; off++)
                {
                    Vector256<ulong> gA = Vector256.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                    Vector256<ulong> gB = Vector256.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p4, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p5, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p6, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p7, off)));
                    hA = Avx2.Add(Avx2.ShiftLeftLogical(hA, 1), gA);
                    hB = Avx2.Add(Avx2.ShiftLeftLogical(hB, 1), gB);
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hA, vMask), vZero));
                    acc = Avx2.Or(acc, Avx2.CompareEqual(Avx2.And(hB, vMask), vZero));
                }

                if (!Avx.TestZ(acc, acc))
                {
                    return ResolveLanesFromWindow(ref src, ref tbl, pos, 8, blockSize, t, mask);
                }
            }

            h0 = hB.GetElement(3);
            pos += stride;
        }

        hash = h0;
        return ScanTailScalar(ref src, ref tbl, pos, end, mask, ref hash);
    }

    private static unsafe int FindCutAvx512Gather8L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        fixed (byte* pSrc = source)
        fixed (ulong* pTbl = GearTable)
        {
            if (pos < center)
            {
                int hit = ScanRegionAvx512Gather8L(pSrc, pTbl, pos, center, profile.StrictMask, blockSize, ref hash);
                if (hit >= 0) return hit;
                pos = center;
            }
            if (pos < remaining)
            {
                int hit = ScanRegionAvx512Gather8L(pSrc, pTbl, pos, remaining, profile.RelaxedMask, blockSize, ref hash);
                if (hit >= 0) return hit;
            }
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe int ScanRegionAvx512Gather8L(byte* pSrc, ulong* pTbl, int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 8 * blockSize;
        Vector512<ulong> vMask = Vector512.Create(mask);
        Vector512<ulong> vZero = Vector512<ulong>.Zero;
        ulong h0 = hash;

        while (pos + stride <= end)
        {
            byte* p0 = pSrc + pos;
            Vector512<ulong> h = vZero;
            for (int i = -63; i < 0; i++)
            {
                Vector512<ulong> g = Vector512.Create(
                    0UL, pTbl[p0[blockSize + i]], pTbl[p0[2 * blockSize + i]], pTbl[p0[3 * blockSize + i]],
                    pTbl[p0[4 * blockSize + i]], pTbl[p0[5 * blockSize + i]], pTbl[p0[6 * blockSize + i]], pTbl[p0[7 * blockSize + i]]);
                h = Avx512F.Add(Avx512F.ShiftLeftLogical(h, 1), g);
            }
            h = h.WithElement(0, h0);

            for (int t = 0; t < blockSize; t += 16)
            {
                Vector512<ulong> acc = vZero;
                for (int off = t; off < t + 16; off++)
                {
                    Vector512<ulong> g = Vector512.Create(
                        pTbl[p0[off]], pTbl[p0[blockSize + off]], pTbl[p0[2 * blockSize + off]], pTbl[p0[3 * blockSize + off]],
                        pTbl[p0[4 * blockSize + off]], pTbl[p0[5 * blockSize + off]], pTbl[p0[6 * blockSize + off]], pTbl[p0[7 * blockSize + off]]);
                    h = Avx512F.Add(Avx512F.ShiftLeftLogical(h, 1), g);
                    acc = Avx512F.Or(acc, Avx512F.CompareEqual(Avx512F.And(h, vMask), vZero));
                }

                if (acc != vZero)
                {
                    return ResolveLanesFromWindow(ref Unsafe.AsRef<byte>(pSrc), ref Unsafe.AsRef<ulong>(pTbl), pos, 8, blockSize, t, mask);
                }
            }

            h0 = h.GetElement(7);
            pos += stride;
        }

        hash = h0;
        return ScanTailScalar(ref Unsafe.AsRef<byte>(pSrc), ref Unsafe.AsRef<ulong>(pTbl), pos, end, mask, ref hash);
    }

    // =========================================================================
    // 002c: Two-stage SS-CDC (Eager whole-buffer & Lazy per-chunk block)
    // =========================================================================

    private static long RunSsCdcEager4L(byte[] data, FastCdcProfile profile, List<int>? cuts = null)
    {
        const int windowBytes = 256 * 1024;
        ulong[] strictBits = new ulong[(windowBytes + 63) / 64];
        ulong[] relaxedBits = new ulong[(windowBytes + 63) / 64];
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        ulong strictMask = profile.StrictMask;
        ulong relaxedMask = profile.RelaxedMask;

        long checksum = 0;
        int tileStart = -1;
        int tileLen = 0;
        int chunkStart = 0;

        while (chunkStart < data.Length)
        {
            int remaining = Math.Min(data.Length - chunkStart, profile.Maximum);
            int length;

            if (remaining <= profile.Minimum)
            {
                length = remaining;
            }
            else
            {
                int center = Math.Min(profile.Target, remaining);
                if (ScanPrefix63(data.AsSpan(chunkStart, remaining), profile, remaining, center, out int relPos, out _, out int cut))
                {
                    length = cut;
                }
                else
                {
                    int found = -1;
                    int absPos = chunkStart + relPos;
                    int absCenter = chunkStart + center;
                    int absEnd = chunkStart + remaining;

                    int cur = absPos;
                    while (cur < absEnd)
                    {
                        if (tileStart < 0 || cur < tileStart || cur >= tileStart + tileLen)
                        {
                            tileStart = (cur / windowBytes) * windowBytes;
                            tileLen = Math.Min(windowBytes, data.Length - tileStart);
                            BuildEagerTileBitmaps(ref src, ref tbl, tileStart, tileLen, strictMask, relaxedMask, strictBits, relaxedBits);
                        }

                        bool isStrict = cur < absCenter;
                        int segEnd = Math.Min(isStrict ? absCenter : absEnd, tileStart + tileLen);
                        ulong[] bm = isStrict ? strictBits : relaxedBits;
                        int hit = FindFirstSetBit(bm, cur - tileStart, segEnd - tileStart);
                        if (hit >= 0)
                        {
                            found = (tileStart + hit) - chunkStart;
                            break;
                        }
                        cur = segEnd;
                    }

                    length = found >= 0 ? found : remaining;
                }
            }

            checksum = unchecked((checksum * 31) + length);
            cuts?.Add(length);
            chunkStart += length;
        }

        return checksum;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static void BuildEagerTileBitmaps(
        ref byte src, ref ulong tbl, int tileStart, int tileLen,
        ulong strictMask, ulong relaxedMask, ulong[] strictBits, ulong[] relaxedBits)
    {
        int words = (tileLen + 63) / 64;
        Array.Clear(strictBits, 0, words);
        Array.Clear(relaxedBits, 0, words);

        int wordsPerLane = words / 4;
        int laneBytes = wordsPerLane * 64;

        if (wordsPerLane >= 2 && tileStart >= 63)
        {
            ref byte p0 = ref Unsafe.Add(ref src, tileStart);
            ref byte p1 = ref Unsafe.Add(ref p0, laneBytes);
            ref byte p2 = ref Unsafe.Add(ref p1, laneBytes);
            ref byte p3 = ref Unsafe.Add(ref p2, laneBytes);

            ulong h0 = 0, h1 = 0, h2 = 0, h3 = 0;
            for (int w = -63; w < 0; w++)
            {
                h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, tileStart + w)));
                h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, tileStart + laneBytes + w)));
                h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, tileStart + 2 * laneBytes + w)));
                h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, tileStart + 3 * laneBytes + w)));
            }

            for (int wi = 0; wi < wordsPerLane; wi++)
            {
                ulong s0 = 0, s1 = 0, s2 = 0, s3 = 0;
                ulong r0 = 0, r1 = 0, r2 = 0, r3 = 0;
                int baseOff = wi * 64;
                for (int b = 0; b < 64; b++)
                {
                    int off = baseOff + b;
                    h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)));
                    h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)));
                    h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));

                    s0 |= (unchecked((h0 & strictMask) - 1) >> 63) << b;
                    s1 |= (unchecked((h1 & strictMask) - 1) >> 63) << b;
                    s2 |= (unchecked((h2 & strictMask) - 1) >> 63) << b;
                    s3 |= (unchecked((h3 & strictMask) - 1) >> 63) << b;
                    r0 |= (unchecked((h0 & relaxedMask) - 1) >> 63) << b;
                    r1 |= (unchecked((h1 & relaxedMask) - 1) >> 63) << b;
                    r2 |= (unchecked((h2 & relaxedMask) - 1) >> 63) << b;
                    r3 |= (unchecked((h3 & relaxedMask) - 1) >> 63) << b;
                }
                strictBits[wi] = s0;
                strictBits[wordsPerLane + wi] = s1;
                strictBits[2 * wordsPerLane + wi] = s2;
                strictBits[3 * wordsPerLane + wi] = s3;
                relaxedBits[wi] = r0;
                relaxedBits[wordsPerLane + wi] = r1;
                relaxedBits[2 * wordsPerLane + wi] = r2;
                relaxedBits[3 * wordsPerLane + wi] = r3;
            }

            int tailStart = 4 * laneBytes;
            if (tailStart < tileLen)
            {
                BuildEagerTileScalar(ref src, ref tbl, tileStart, tailStart, tileLen, strictMask, relaxedMask, strictBits, relaxedBits);
            }
            return;
        }

        BuildEagerTileScalar(ref src, ref tbl, tileStart, 0, tileLen, strictMask, relaxedMask, strictBits, relaxedBits);
    }

    private static void BuildEagerTileScalar(
        ref byte src, ref ulong tbl, int tileStart, int relStart, int tileLen,
        ulong strictMask, ulong relaxedMask, ulong[] strictBits, ulong[] relaxedBits)
    {
        int absStart = tileStart + relStart;
        ulong h = 0;
        int warmStart = Math.Max(0, absStart - 63);
        for (int i = warmStart; i < absStart; i++)
        {
            h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, i)));
        }

        for (int rel = relStart; rel < tileLen; rel++)
        {
            h = unchecked((h << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, tileStart + rel)));
            if ((h & strictMask) == 0) strictBits[rel >> 6] |= 1UL << (rel & 63);
            if ((h & relaxedMask) == 0) relaxedBits[rel >> 6] |= 1UL << (rel & 63);
        }
    }

    private static int FindFirstSetBit(ulong[] bits, int start, int end)
    {
        if (start >= end) return -1;
        int firstWord = start >> 6;
        int lastWord = (end - 1) >> 6;

        ulong w = bits[firstWord] & (~0UL << (start & 63));
        if (firstWord == lastWord)
        {
            int endMod = end & 63;
            if (endMod != 0) w &= (1UL << endMod) - 1;
            return w != 0 ? (firstWord << 6) + BitOperations.TrailingZeroCount(w) : -1;
        }

        if (w != 0) return (firstWord << 6) + BitOperations.TrailingZeroCount(w);

        for (int wi = firstWord + 1; wi < lastWord; wi++)
        {
            if (bits[wi] != 0) return (wi << 6) + BitOperations.TrailingZeroCount(bits[wi]);
        }

        w = bits[lastWord];
        int lastEndMod = end & 63;
        if (lastEndMod != 0) w &= (1UL << lastEndMod) - 1;
        return w != 0 ? (lastWord << 6) + BitOperations.TrailingZeroCount(w) : -1;
    }

    private static int FindCutSsCdcLazy4L1024(ReadOnlySpan<byte> source, FastCdcProfile profile)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanRegionSsCdcLazy4L(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }
        if (pos < remaining)
        {
            int hit = ScanRegionSsCdcLazy4L(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }
        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanRegionSsCdcLazy4L(ref byte src, ref ulong tbl, int pos, int end, ulong mask, ref ulong hash)
    {
        const int blockSize = 1024;
        const int wordsPerLane = blockSize / 64;
        const int stride = 4 * blockSize;
        Span<ulong> bitmap = stackalloc ulong[4 * wordsPerLane];
        ulong h0 = hash;

        while (pos + stride <= end)
        {
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ref byte p2 = ref Unsafe.Add(ref p1, blockSize);
            ref byte p3 = ref Unsafe.Add(ref p2, blockSize);

            ulong h1 = 0, h2 = 0, h3 = 0;
            for (int w = -63; w < 0; w++)
            {
                h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + blockSize + w)));
                h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + 2 * blockSize + w)));
                h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref src, pos + 3 * blockSize + w)));
            }

            ulong anyBlock = 0;
            for (int wi = 0; wi < wordsPerLane; wi++)
            {
                ulong m0 = 0, m1 = 0, m2 = 0, m3 = 0;
                int baseOff = wi * 64;
                for (int b = 0; b < 64; b++)
                {
                    int off = baseOff + b;
                    h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)));
                    h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)));
                    h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                    m0 |= (unchecked((h0 & mask) - 1) >> 63) << b;
                    m1 |= (unchecked((h1 & mask) - 1) >> 63) << b;
                    m2 |= (unchecked((h2 & mask) - 1) >> 63) << b;
                    m3 |= (unchecked((h3 & mask) - 1) >> 63) << b;
                }
                bitmap[wi] = m0;
                bitmap[wordsPerLane + wi] = m1;
                bitmap[2 * wordsPerLane + wi] = m2;
                bitmap[3 * wordsPerLane + wi] = m3;
                anyBlock |= m0 | m1 | m2 | m3;
            }

            if (anyBlock != 0)
            {
                for (int wi = 0; wi < 4 * wordsPerLane; wi++)
                {
                    if (bitmap[wi] != 0) return pos + (wi << 6) + BitOperations.TrailingZeroCount(bitmap[wi]);
                }
            }

            h0 = h3;
            pos += stride;
        }

        hash = h0;
        return ScanTailScalar(ref src, ref tbl, pos, end, mask, ref hash);
    }

    // =========================================================================
    // Helpers
    // =========================================================================

    private static int[] CollectCuts(byte[] data, FastCdcProfile profile, FindCutFn fn)
    {
        var cuts = new List<int>();
        int offset = 0;
        while (offset < data.Length)
        {
            int len = fn(data.AsSpan(offset), profile);
            if (len <= 0) throw new InvalidOperationException("Non-positive cut length.");
            cuts.Add(len);
            offset += len;
        }
        return [.. cuts];
    }

    private static long ComputeCutChecksum(int[] cuts)
    {
        long checksum = 0;
        foreach (int len in cuts) checksum = unchecked((checksum * 31) + len);
        return checksum;
    }

    private static long RunCutKernel(byte[] data, FastCdcProfile profile, FindCutFn fn)
    {
        long checksum = 0;
        int offset = 0;
        while (offset < data.Length)
        {
            int len = fn(data.AsSpan(offset), profile);
            checksum = unchecked((checksum * 31) + len);
            offset += len;
        }
        return checksum;
    }

    private static double Percentile(List<double> values, double p)
    {
        double[] sorted = [.. values];
        Array.Sort(sorted);
        if (sorted.Length == 1) return sorted[0];
        double rank = p * (sorted.Length - 1);
        int lo = (int)Math.Floor(rank);
        int hi = (int)Math.Ceiling(rank);
        return sorted[lo] + (sorted[hi] - sorted[lo]) * (rank - lo);
    }

    private static int GetIntArg(string[] args, string name, int fallback)
    {
        int idx = Array.IndexOf(args, name);
        return idx >= 0 && idx + 1 < args.Length
            ? int.Parse(args[idx + 1], CultureInfo.InvariantCulture)
            : fallback;
    }
}
