using System.Diagnostics;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics;
using System.Runtime.Intrinsics.Arm;
using System.Text.Json;
using ChunkShift.Benchmarks.Lab;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Primitives;

namespace ChunkShift.Benchmarks;

/// <summary>
/// Paired A/B benchmark harness for ARM64 <c>AdvSimd.Arm64</c> exact multi-lane FastCDC (#153).
/// Measures pure Gear chain probes, candidate scalar/NEON multi-lane boundary scanners,
/// in-process paired <c>ChunkBoundaryState.Scan</c> (production vs pure scalar clone), and
/// end-to-end cut + hash throughput (<c>BLAKE3-256</c> and <c>SHA-256</c>).
/// </summary>
internal static class AdvSimdBenchmarkHarness
{
    private const int DataLength = 16 * 1024 * 1024;
    private const ulong DataSeed = 0xF08_5CA2_2026UL;
    private static readonly ulong[] GearTable = FastCdcGearTable.Values.ToArray();
    private static readonly JsonSerializerOptions IndentedJson = new() { WriteIndented = true };

    private delegate int FindCutFn(ReadOnlySpan<byte> source, FastCdcProfile profile);

    private sealed record KernelEntry(string Name, string Family, FindCutFn Fn);

    private sealed record SummaryStats(
        string Name,
        string Family,
        int SampleCount,
        double MinNsPerByte,
        double P25NsPerByte,
        double P50NsPerByte,
        double MeanNsPerByte,
        double StdDevNsPerByte,
        double P95NsPerByte,
        double GiBPerSecond,
        double SpeedupVsScalarLocals,
        double SpeedupVsChainFloor,
        double[] SamplesNsPerByte);

    private sealed record PairedEndToEndResult(
        string Suite,
        string Mode,
        string BaselineName,
        string CandidateName,
        int Rounds,
        double BaselineP50Ms,
        double BaselineMeanMs,
        double BaselineStdDevMs,
        double BaselineP95Ms,
        double BaselineMiBPerSecond,
        double CandidateP50Ms,
        double CandidateMeanMs,
        double CandidateStdDevMs,
        double CandidateP95Ms,
        double CandidateMiBPerSecond,
        double P50Speedup,
        double P50GainPercent,
        double[] BaselineSamplesMs,
        double[] CandidateSamplesMs);

    public static int Run(string[] args)
    {
        int rounds = GetIntArg(args, "--rounds", 20);
        int warmupCalls = GetIntArg(args, "--warmup", 48);
        bool runEndToEnd = !args.Contains("--no-e2e");
        string? outputPath = GetStringArg(args, "--output");
        string runId = GetStringArg(args, "--run-id") ?? $"CORE011-SCAN-ADVSIMD/LOCAL-{DateTimeOffset.UtcNow:yyyyMMddTHHmmssZ}";

        string[] cpuInfoLines = ReadArmCpuInfoSummary();

        Console.WriteLine("=== CORE011-SCAN-ADVSIMD Environment & ISA ===");
        Console.WriteLine($"RunId: {runId}");
        Console.WriteLine($"Runtime: {RuntimeInformation.FrameworkDescription}");
        Console.WriteLine($"OS: {RuntimeInformation.OSDescription}");
        Console.WriteLine($"Arch: {RuntimeInformation.ProcessArchitecture}, Cores: {Environment.ProcessorCount}");
        Console.WriteLine($"AdvSimd={AdvSimd.IsSupported} AdvSimd.Arm64={AdvSimd.Arm64.IsSupported} Aes={System.Runtime.Intrinsics.Arm.Aes.IsSupported}");
        Console.WriteLine($"Vector128.IsHardwareAccelerated={Vector128.IsHardwareAccelerated} Vector256.IsHardwareAccelerated={Vector256.IsHardwareAccelerated}");
        foreach (string line in cpuInfoLines)
        {
            Console.WriteLine($"CPU: {line}");
        }

        Console.WriteLine();

        FastCdcProfile profile = FastCdcProfile.CreateStable64K();
        var kernelProfile = ChunkingKernelProfile.FastCdcGear(profile);
        byte[] data = new byte[DataLength];
        new DeterministicPrng(DataSeed).Fill(data);

        int[] referenceCuts = CollectCuts(data, profile, FastCdcScalar.FindCut);
        long refChecksum = ComputeCutChecksum(referenceCuts);
        Console.WriteLine($"Reference 16 MiB: chunks={referenceCuts.Length}, checksum={refChecksum}");

        var kernels = BuildKernels();

        Console.WriteLine("\n=== Step 1: Exactness Verification (16 MiB + adversarial/edge cases + compact profile) ===");
        VerifyAllKernels(kernels, data, profile, kernelProfile, referenceCuts);

        Console.WriteLine($"\n=== Step 2: Pure Gear Chain Throughput Probe ({rounds} alternating rounds, no predicate) ===");
        List<SummaryStats> chainResults = RunChainProbes(data, rounds, warmupCalls);

        Console.WriteLine($"\n=== Step 3: Boundary Scan Matrix ({rounds} alternating rounds, 16 MiB/sample) ===");
        var allVariants = new List<(string Name, string Family, Func<long> RunFn)>
        {
            ("ProdScan", "prod", () => BoundaryScanKernels.Scan(data, kernelProfile, null)),
            ("ScalarBoundaryScan", "baseline", () => RunScalarBoundaryStateScan(data, profile, null)),
            ("ScalarLocals", "baseline", () => BoundaryScanKernels.ScalarLocals(data, profile, null)),
            ("ChainFloor", "floor", () => (long)BoundaryScanKernels.ChainFloor(data, referenceCuts, profile)),
        };

        foreach (KernelEntry k in kernels)
        {
            FindCutFn fn = k.Fn;
            allVariants.Add((k.Name, k.Family, () => RunCutKernel(data, profile, fn)));
        }

        WarmupAll(allVariants.Select(v => v.RunFn).ToList(), warmupCalls);

        var samples = allVariants.ToDictionary(v => v.Name, _ => new List<double>(rounds));
        for (int r = 0; r < rounds; r++)
        {
            IEnumerable<(string Name, string Family, Func<long> RunFn)> order =
                (r & 1) == 0 ? allVariants : Enumerable.Reverse(allVariants);

            foreach (var v in order)
            {
                long t0 = Stopwatch.GetTimestamp();
                long check = v.RunFn();
                double elapsedNs = Stopwatch.GetElapsedTime(t0).TotalNanoseconds;
                if (v.Family != "floor" && check != refChecksum)
                {
                    throw new InvalidOperationException($"{v.Name} checksum mismatch: {check} != {refChecksum}");
                }

                samples[v.Name].Add(elapsedNs / data.Length);
            }
        }

        double scalarLocalsP50 = Percentile(samples["ScalarLocals"], 0.50);
        double floorP50 = Percentile(samples["ChainFloor"], 0.50);
        var scanResults = new List<SummaryStats>(allVariants.Count);

        Console.WriteLine($"{"Variant",-30} {"Family",-10} {"min",8} {"p50",8} {"mean",8} {"sd",7} {"p95",8} {"GiB/s",7} {"vs Scl",8} {"vs Flr",8}");
        Console.WriteLine(new string('-', 114));

        string bestSafeName = "ScalarLocals";
        double bestSafeP50 = double.MaxValue;
        FindCutFn? bestSafeFn = null;
        FindCutFn? bestLd1Fn = null;
        string bestLd1Name = string.Empty;
        double bestLd1P50 = double.MaxValue;

        foreach (var v in allVariants)
        {
            List<double> s = samples[v.Name];
            SummaryStats stats = BuildStats(v.Name, v.Family, s, scalarLocalsP50, floorP50);
            scanResults.Add(stats);

            Console.WriteLine(FormattableString.Invariant(
                $"{stats.Name,-30} {stats.Family,-10} {stats.MinNsPerByte,8:F4} {stats.P50NsPerByte,8:F4} {stats.MeanNsPerByte,8:F4} {stats.StdDevNsPerByte,7:F4} {stats.P95NsPerByte,8:F4} {stats.GiBPerSecond,7:F2} {stats.SpeedupVsScalarLocals,7:F2}x {stats.SpeedupVsChainFloor,7:F2}x"));

            KernelEntry? ke = kernels.FirstOrDefault(x => x.Name == v.Name && x.Family == "advsimd");
            if (ke is not null && stats.P50NsPerByte < bestSafeP50)
            {
                bestSafeP50 = stats.P50NsPerByte;
                bestSafeName = v.Name;
                bestSafeFn = ke.Fn;
            }

            KernelEntry? ld1 = kernels.FirstOrDefault(x => x.Name == v.Name && x.Family == "diag-ld1");
            if (ld1 is not null && stats.P50NsPerByte < bestLd1P50)
            {
                bestLd1P50 = stats.P50NsPerByte;
                bestLd1Name = v.Name;
                bestLd1Fn = ld1.Fn;
            }
        }

        var e2eResults = new List<PairedEndToEndResult>();
        if (runEndToEnd)
        {
            Console.WriteLine($"\n=== Step 4: Paired Alternating Boundary + Cut/Hash A/B ({rounds} rounds, 16 MiB) ===");
            // Streaming ChunkBoundaryState (production vs pure scalar clone)
            e2eResults.Add(RunPairedScanOnly(
                "boundary-256k-window",
                "ScalarBoundaryScan",
                () => RunScalarBoundaryStateScan(data, profile, null),
                "ProdScan",
                () => BoundaryScanKernels.Scan(data, kernelProfile, null),
                refChecksum,
                rounds,
                warmupCalls));

            if (AdvSimd.Arm64.IsSupported)
            {
                e2eResults.Add(RunPairedScanOnly(
                    "find-cut-only",
                    "ScalarLocals",
                    () => BoundaryScanKernels.ScalarLocals(data, profile, null),
                    "AdvSimd-8L4L-B1024",
                    () => RunCutKernel(data, profile, FindCutAdvSimd8L4L),
                    refChecksum,
                    rounds,
                    warmupCalls));
            }

            foreach (HashSuiteId suite in new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 })
            {
                ChunkKernelChunk[] expected = ChunkingReference.Chunk(data, kernelProfile, suite);
                VerifyStreamingE2E(data, profile, kernelProfile, suite, expected);

                e2eResults.Add(RunPairedE2E(
                    suite.Value,
                    "boundary-state-256k",
                    "ScalarBoundaryScan",
                    () => RunStreamingE2EScalar(data, profile, suite),
                    "ProdScan",
                    () => RunStreamingE2EProduction(data, kernelProfile, suite),
                    rounds,
                    warmupCalls));

                if (bestSafeFn is not null)
                {
                    VerifyE2E(data, profile, suite, bestSafeFn, expected);
                    e2eResults.Add(RunPairedE2E(
                        suite.Value,
                        "find-cut",
                        "ScalarLocals",
                        () => RunE2E(data, profile, suite, FastCdcScalar.FindCut),
                        bestSafeName,
                        () => RunE2E(data, profile, suite, bestSafeFn),
                        rounds,
                        warmupCalls));
                }

                if (bestLd1Fn is not null)
                {
                    VerifyE2E(data, profile, suite, bestLd1Fn, expected);
                    e2eResults.Add(RunPairedE2E(
                        suite.Value,
                        "find-cut-diag-ld1",
                        "ScalarLocals",
                        () => RunE2E(data, profile, suite, FastCdcScalar.FindCut),
                        bestLd1Name,
                        () => RunE2E(data, profile, suite, bestLd1Fn),
                        rounds,
                        warmupCalls));
                }
            }
        }

        if (!string.IsNullOrWhiteSpace(outputPath))
        {
            string? dir = Path.GetDirectoryName(outputPath);
            if (!string.IsNullOrEmpty(dir))
            {
                Directory.CreateDirectory(dir);
            }

            var payload = new
            {
                schema = "chunkshift.core011.scan-advsimd.v1",
                runId,
                timestampUtc = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture),
                gitSha = Environment.GetEnvironmentVariable("GITHUB_SHA"),
                environment = new
                {
                    framework = RuntimeInformation.FrameworkDescription,
                    os = RuntimeInformation.OSDescription,
                    architecture = RuntimeInformation.ProcessArchitecture.ToString(),
                    cores = Environment.ProcessorCount,
                    advSimd = AdvSimd.IsSupported,
                    advSimdArm64 = AdvSimd.Arm64.IsSupported,
                    armAes = System.Runtime.Intrinsics.Arm.Aes.IsSupported,
                    vector128Accelerated = Vector128.IsHardwareAccelerated,
                    vector256Accelerated = Vector256.IsHardwareAccelerated,
                    cpuInfo = cpuInfoLines,
                },
                workload = new
                {
                    dataLengthBytes = DataLength,
                    seed = $"0x{DataSeed:x16}",
                    profileId = FastCdcProfile.Stable64KProfileId.Value,
                    minimum = profile.Minimum,
                    target = profile.Target,
                    maximum = profile.Maximum,
                    chunkCount = referenceCuts.Length,
                    cutChecksum = refChecksum,
                    rounds,
                    warmupCalls,
                },
                bestSafeAdvSimdKernel = bestSafeName,
                chainProbes = chainResults,
                boundaryScan = scanResults,
                pairedComparisons = e2eResults,
            };

            File.WriteAllText(outputPath, JsonSerializer.Serialize(payload, IndentedJson));
            Console.WriteLine($"\nWrote JSON artifact: {outputPath}");
        }

        return 0;
    }

    private static List<KernelEntry> BuildKernels()
    {
        var list = new List<KernelEntry>
        {
            new("Scalar2L-B1024", "scalar-ml", (s, p) => FindCutScalar2L(s, p, 1024)),
            new("Scalar4L-B1024", "scalar-ml", (s, p) => FindCutScalar4L(s, p, 1024)),
            new("Scalar4L-B2048", "scalar-ml", (s, p) => FindCutScalar4L(s, p, 2048)),
            new("Scalar8L-B1024", "scalar-ml", (s, p) => FindCutScalar8L(s, p, 1024)),
        };

        if (AdvSimd.Arm64.IsSupported)
        {
            // Safe Vector128.Create scalar-L1-load variants (zero unsafe)
            list.Add(new("AdvSimd-2L-Cmtst-B1024", "advsimd", (s, p) => FindCutAdvSimd2L(s, p, 1024, groupSize: 32)));
            list.Add(new("AdvSimd-4L-Cmtst-B512", "advsimd", (s, p) => FindCutAdvSimd4L(s, p, 512, groupSize: 32, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-4L-Cmtst-B1024", "advsimd", (s, p) => FindCutAdvSimd4L(s, p, 1024, groupSize: 32, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-4L-Cmtst-B2048", "advsimd", (s, p) => FindCutAdvSimd4L(s, p, 2048, groupSize: 32, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-4L-Cmtst-B4096", "advsimd", (s, p) => FindCutAdvSimd4L(s, p, 4096, groupSize: 32, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-4L-Cmeq-B1024", "advsimd", (s, p) => FindCutAdvSimd4L(s, p, 1024, groupSize: 32, useCmtst: false, useAddSelf: false)));
            list.Add(new("AdvSimd-4L-AddSelf-B1024", "advsimd", (s, p) => FindCutAdvSimd4L(s, p, 1024, groupSize: 32, useCmtst: true, useAddSelf: true)));
            list.Add(new("AdvSimd-4L-G16-B1024", "advsimd", (s, p) => FindCutAdvSimd4L(s, p, 1024, groupSize: 16, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-4L-G64-B1024", "advsimd", (s, p) => FindCutAdvSimd4L(s, p, 1024, groupSize: 64, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-6L-Cmtst-B1024", "advsimd", (s, p) => FindCutAdvSimd6L(s, p, 1024, groupSize: 32)));
            list.Add(new("AdvSimd-8L-Cmtst-B512", "advsimd", (s, p) => FindCutAdvSimd8L(s, p, 512, groupSize: 32, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-8L-Cmtst-B1024", "advsimd", (s, p) => FindCutAdvSimd8L(s, p, 1024, groupSize: 32, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-8L-Cmtst-B2048", "advsimd", (s, p) => FindCutAdvSimd8L(s, p, 2048, groupSize: 32, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-8L-Cmeq-B1024", "advsimd", (s, p) => FindCutAdvSimd8L(s, p, 1024, groupSize: 32, useCmtst: false, useAddSelf: false)));
            list.Add(new("AdvSimd-8L-AddSelf-B1024", "advsimd", (s, p) => FindCutAdvSimd8L(s, p, 1024, groupSize: 32, useCmtst: true, useAddSelf: true)));
            list.Add(new("AdvSimd-8L-G16-B1024", "advsimd", (s, p) => FindCutAdvSimd8L(s, p, 1024, groupSize: 16, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-8L-G64-B1024", "advsimd", (s, p) => FindCutAdvSimd8L(s, p, 1024, groupSize: 64, useCmtst: true, useAddSelf: false)));
            list.Add(new("AdvSimd-8L4L-B1024", "advsimd", FindCutAdvSimd8L4L));
            list.Add(new("AdvSimd-8L-U64Bytes-B1024", "advsimd", (s, p) => FindCutAdvSimd8LU64(s, p, 1024)));

            // Diagnostic unsafe direct-NEON LD1 load probes
            list.Add(new("AdvSimdLd1-4L-Cmtst-B1024", "diag-ld1", (s, p) => FindCutAdvSimdLd14L(s, p, 1024)));
            list.Add(new("AdvSimdLd1-8L-Cmtst-B1024", "diag-ld1", (s, p) => FindCutAdvSimdLd18L(s, p, 1024)));
            list.Add(new("AdvSimdLd1-8L-Cmtst-B2048", "diag-ld1", (s, p) => FindCutAdvSimdLd18L(s, p, 2048)));
        }

        return list;
    }

    private static void VerifyAllKernels(
        List<KernelEntry> kernels,
        byte[] data,
        FastCdcProfile profile,
        ChunkingKernelProfile kernelProfile,
        int[] referenceCuts)
    {
        var prodCuts = new List<int>();
        _ = BoundaryScanKernels.Scan(data, kernelProfile, prodCuts);
        if (!prodCuts.SequenceEqual(referenceCuts))
        {
            throw new InvalidOperationException("EXACTNESS FAILURE in ProdScan (ChunkBoundaryState.Scan) on 16 MiB!");
        }

        var scalarStateCuts = new List<int>();
        _ = RunScalarBoundaryStateScan(data, profile, scalarStateCuts);
        if (!scalarStateCuts.SequenceEqual(referenceCuts))
        {
            throw new InvalidOperationException("EXACTNESS FAILURE in ScalarBoundaryScan on 16 MiB!");
        }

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

        var compactProfile = new FastCdcProfile(128, 512, 2048);
        byte[] compactData = data[..65536];
        int[] compactRef = CollectCuts(compactData, compactProfile, FastCdcScalar.FindCut);
        var extraRefs = extraCases.Select(c => (c.Name, c.Buf, Cuts: CollectCuts(c.Buf, profile, FastCdcScalar.FindCut))).ToList();

        foreach (KernelEntry k in kernels)
        {
            int[] cuts = CollectCuts(data, profile, k.Fn);
            if (!cuts.SequenceEqual(referenceCuts))
            {
                throw new InvalidOperationException($"EXACTNESS FAILURE in {k.Name} on 16 MiB data!");
            }

            foreach (var ec in extraRefs)
            {
                int[] ecCuts = CollectCuts(ec.Buf, profile, k.Fn);
                if (!ecCuts.SequenceEqual(ec.Cuts))
                {
                    throw new InvalidOperationException($"EXACTNESS FAILURE in {k.Name} on {ec.Name}!");
                }
            }

            int[] cCuts = CollectCuts(compactData, compactProfile, k.Fn);
            if (!cCuts.SequenceEqual(compactRef))
            {
                throw new InvalidOperationException($"EXACTNESS FAILURE in {k.Name} on compact profile!");
            }
        }

        Console.WriteLine($"ALL {kernels.Count} kernels + ProdScan + ScalarBoundaryScan passed 100% exact cut equivalence across 16 MiB + 7 edge/adversarial cases + compact profile.");
    }

    private static List<SummaryStats> RunChainProbes(byte[] data, int rounds, int warmupCalls)
    {
        var probes = new List<(string Name, string Family, Func<ulong> Fn)>
        {
            ("Chain-Scalar1L", "scalar", () => ProbeScalar1L(data)),
            ("Chain-Scalar2L", "scalar", () => ProbeScalar2L(data)),
            ("Chain-Scalar4L", "scalar", () => ProbeScalar4L(data)),
            ("Chain-Scalar8L", "scalar", () => ProbeScalar8L(data)),
        };

        if (AdvSimd.Arm64.IsSupported)
        {
            probes.Add(("Chain-AdvSimdLoad2L", "advsimd", () => ProbeAdvSimdLoad2L(data)));
            probes.Add(("Chain-AdvSimdLoad4L", "advsimd", () => ProbeAdvSimdLoad4L(data)));
            probes.Add(("Chain-AdvSimdLoad8L", "advsimd", () => ProbeAdvSimdLoad8L(data)));
            probes.Add(("Chain-AdvSimdAddSelf4L", "advsimd", () => ProbeAdvSimdAddSelf4L(data)));
            probes.Add(("Chain-AdvSimdAddSelf8L", "advsimd", () => ProbeAdvSimdAddSelf8L(data)));
            probes.Add(("Chain-AdvSimdLd1-4L", "diag-ld1", () => ProbeAdvSimdLd14L(data)));
            probes.Add(("Chain-AdvSimdLd1-8L", "diag-ld1", () => ProbeAdvSimdLd18L(data)));
        }

        WarmupAll(probes.Select(p => (Func<long>)(() => (long)p.Fn())).ToList(), warmupCalls);

        var timings = probes.ToDictionary(p => p.Name, _ => new List<double>(rounds));
        ulong sink = 0;
        for (int r = 0; r < rounds; r++)
        {
            IEnumerable<(string Name, string Family, Func<ulong> Fn)> order =
                (r & 1) == 0 ? probes : Enumerable.Reverse(probes);

            foreach (var p in order)
            {
                long t0 = Stopwatch.GetTimestamp();
                sink ^= p.Fn();
                double ns = Stopwatch.GetElapsedTime(t0).TotalNanoseconds;
                timings[p.Name].Add(ns / data.Length);
            }
        }

        double scalar1P50 = Percentile(timings["Chain-Scalar1L"], 0.50);
        var results = new List<SummaryStats>(probes.Count);
        Console.WriteLine($"{"Probe (no predicate)",-26} {"min",8} {"p50",8} {"mean",8} {"sd",7} {"p95",8} {"GiB/s",7} {"vs 1L",8}  (sink=0x{sink:x16})");
        foreach (var p in probes)
        {
            SummaryStats stats = BuildStats(p.Name, p.Family, timings[p.Name], scalar1P50, scalar1P50);
            results.Add(stats);
            Console.WriteLine(FormattableString.Invariant(
                $"{stats.Name,-26} {stats.MinNsPerByte,8:F4} {stats.P50NsPerByte,8:F4} {stats.MeanNsPerByte,8:F4} {stats.StdDevNsPerByte,7:F4} {stats.P95NsPerByte,8:F4} {stats.GiBPerSecond,7:F2} {stats.SpeedupVsScalarLocals,7:F2}x"));
        }

        return results;
    }

    private static PairedEndToEndResult RunPairedScanOnly(
        string mode,
        string baselineName,
        Func<long> baselineFn,
        string candidateName,
        Func<long> candidateFn,
        long expectedChecksum,
        int rounds,
        int warmupCalls)
    {
        WarmupAll([baselineFn, candidateFn], Math.Min(warmupCalls, 24));
        var baseMs = new List<double>(rounds);
        var candMs = new List<double>(rounds);

        for (int r = 0; r < rounds; r++)
        {
            if ((r & 1) == 0)
            {
                long t0 = Stopwatch.GetTimestamp();
                if (baselineFn() != expectedChecksum) throw new InvalidOperationException($"{baselineName} mismatch!");
                baseMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);

                t0 = Stopwatch.GetTimestamp();
                if (candidateFn() != expectedChecksum) throw new InvalidOperationException($"{candidateName} mismatch!");
                candMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);
            }
            else
            {
                long t0 = Stopwatch.GetTimestamp();
                if (candidateFn() != expectedChecksum) throw new InvalidOperationException($"{candidateName} mismatch!");
                candMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);

                t0 = Stopwatch.GetTimestamp();
                if (baselineFn() != expectedChecksum) throw new InvalidOperationException($"{baselineName} mismatch!");
                baseMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);
            }
        }

        return PrintAndBuildPairedResult("none", mode, baselineName, baseMs, candidateName, candMs);
    }

    private static PairedEndToEndResult RunPairedE2E(
        string suite,
        string mode,
        string baselineName,
        Func<ulong> baselineFn,
        string candidateName,
        Func<ulong> candidateFn,
        int rounds,
        int warmupCalls)
    {
        WarmupAll([() => (long)baselineFn(), () => (long)candidateFn()], Math.Min(warmupCalls, 16));
        var baseMs = new List<double>(rounds);
        var candMs = new List<double>(rounds);
        ulong baseCheck = baselineFn();
        ulong candCheck = candidateFn();
        if (baseCheck != candCheck)
        {
            throw new InvalidOperationException($"E2E checksum mismatch ({mode}, {suite}): {candCheck} != {baseCheck}");
        }

        for (int r = 0; r < rounds; r++)
        {
            if ((r & 1) == 0)
            {
                long t0 = Stopwatch.GetTimestamp();
                if (baselineFn() != baseCheck) throw new InvalidOperationException($"Non-deterministic {baselineName}!");
                baseMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);

                t0 = Stopwatch.GetTimestamp();
                if (candidateFn() != candCheck) throw new InvalidOperationException($"Non-deterministic {candidateName}!");
                candMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);
            }
            else
            {
                long t0 = Stopwatch.GetTimestamp();
                if (candidateFn() != candCheck) throw new InvalidOperationException($"Non-deterministic {candidateName}!");
                candMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);

                t0 = Stopwatch.GetTimestamp();
                if (baselineFn() != baseCheck) throw new InvalidOperationException($"Non-deterministic {baselineName}!");
                baseMs.Add(Stopwatch.GetElapsedTime(t0).TotalMilliseconds);
            }
        }

        return PrintAndBuildPairedResult(suite, mode, baselineName, baseMs, candidateName, candMs);
    }

    private static PairedEndToEndResult PrintAndBuildPairedResult(
        string suite,
        string mode,
        string baselineName,
        List<double> baseMs,
        string candidateName,
        List<double> candMs)
    {
        double bp50 = Percentile(baseMs, 0.50);
        double bMean = baseMs.Average();
        double bSd = StdDev(baseMs, bMean);
        double bp95 = Percentile(baseMs, 0.95);
        double cp50 = Percentile(candMs, 0.50);
        double cMean = candMs.Average();
        double cSd = StdDev(candMs, cMean);
        double cp95 = Percentile(candMs, 0.95);
        double bMiB = 16.0 / (bp50 / 1000.0);
        double cMiB = 16.0 / (cp50 / 1000.0);
        double speedup = bp50 / cp50;
        double gainPct = (speedup - 1.0) * 100.0;

        Console.WriteLine(FormattableString.Invariant(
            $"[{mode}] Suite={suite,-24} | {baselineName} p50={bp50:F3}ms ({bMiB:F1} MiB/s, sd={bSd:F3}, p95={bp95:F3}) | {candidateName} p50={cp50:F3}ms ({cMiB:F1} MiB/s, sd={cSd:F3}, p95={cp95:F3}) | gain={gainPct:+0.0;-0.0}% ({speedup:F3}x)"));

        return new PairedEndToEndResult(
            suite,
            mode,
            baselineName,
            candidateName,
            baseMs.Count,
            bp50,
            bMean,
            bSd,
            bp95,
            bMiB,
            cp50,
            cMean,
            cSd,
            cp95,
            cMiB,
            speedup,
            gainPct,
            [.. baseMs],
            [.. candMs]);
    }

    // =========================================================================
    // Chain Probes (no predicate)
    // =========================================================================

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeScalar1L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        ulong h = 0;
        for (int i = 0; i < data.Length; i++)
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
    private static ulong ProbeScalar8L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 8;
        ulong h0 = 0, h1 = 0, h2 = 0, h3 = 0, h4 = 0, h5 = 0, h6 = 0, h7 = 0;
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
            h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)));
            h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i)));
            h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, i)));
            h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, i)));
            h4 = unchecked((h4 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p4, i)));
            h5 = unchecked((h5 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p5, i)));
            h6 = unchecked((h6 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p6, i)));
            h7 = unchecked((h7 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p7, i)));
        }

        return h0 ^ h1 ^ h2 ^ h3 ^ h4 ^ h5 ^ h6 ^ h7;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeAdvSimdLoad2L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 2;
        Vector128<ulong> h = Vector128<ulong>.Zero;
        ref byte p0 = ref src;
        ref byte p1 = ref Unsafe.Add(ref src, q);
        for (int i = 0; i < q; i++)
        {
            Vector128<ulong> g = Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i)));
            h = AdvSimd.Add(AdvSimd.ShiftLeftLogical(h, 1), g);
        }

        return h.GetElement(0) ^ h.GetElement(1);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeAdvSimdLoad4L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 4;
        Vector128<ulong> hA = Vector128<ulong>.Zero;
        Vector128<ulong> hB = Vector128<ulong>.Zero;
        ref byte p0 = ref src;
        ref byte p1 = ref Unsafe.Add(ref src, q);
        ref byte p2 = ref Unsafe.Add(ref src, 2 * q);
        ref byte p3 = ref Unsafe.Add(ref src, 3 * q);
        for (int i = 0; i < q; i++)
        {
            hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i))));
            hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p2, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p3, i))));
        }

        Vector128<ulong> x = AdvSimd.Xor(hA, hB);
        return x.GetElement(0) ^ x.GetElement(1);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeAdvSimdLoad8L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 8;
        Vector128<ulong> hA = Vector128<ulong>.Zero;
        Vector128<ulong> hB = Vector128<ulong>.Zero;
        Vector128<ulong> hC = Vector128<ulong>.Zero;
        Vector128<ulong> hD = Vector128<ulong>.Zero;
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
            hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i))));
            hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p2, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p3, i))));
            hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p4, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p5, i))));
            hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p6, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p7, i))));
        }

        Vector128<ulong> x = AdvSimd.Xor(AdvSimd.Xor(hA, hB), AdvSimd.Xor(hC, hD));
        return x.GetElement(0) ^ x.GetElement(1);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeAdvSimdAddSelf4L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 4;
        Vector128<ulong> hA = Vector128<ulong>.Zero;
        Vector128<ulong> hB = Vector128<ulong>.Zero;
        ref byte p0 = ref src;
        ref byte p1 = ref Unsafe.Add(ref src, q);
        ref byte p2 = ref Unsafe.Add(ref src, 2 * q);
        ref byte p3 = ref Unsafe.Add(ref src, 3 * q);
        for (int i = 0; i < q; i++)
        {
            hA = AdvSimd.Add(AdvSimd.Add(hA, hA), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i))));
            hB = AdvSimd.Add(AdvSimd.Add(hB, hB), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p2, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p3, i))));
        }

        Vector128<ulong> x = AdvSimd.Xor(hA, hB);
        return x.GetElement(0) ^ x.GetElement(1);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static ulong ProbeAdvSimdAddSelf8L(byte[] data)
    {
        ref byte src = ref MemoryMarshal.GetArrayDataReference(data);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        int q = data.Length / 8;
        Vector128<ulong> hA = Vector128<ulong>.Zero;
        Vector128<ulong> hB = Vector128<ulong>.Zero;
        Vector128<ulong> hC = Vector128<ulong>.Zero;
        Vector128<ulong> hD = Vector128<ulong>.Zero;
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
            hA = AdvSimd.Add(AdvSimd.Add(hA, hA), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p0, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p1, i))));
            hB = AdvSimd.Add(AdvSimd.Add(hB, hB), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p2, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p3, i))));
            hC = AdvSimd.Add(AdvSimd.Add(hC, hC), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p4, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p5, i))));
            hD = AdvSimd.Add(AdvSimd.Add(hD, hD), Vector128.Create(
                Unsafe.Add(ref tbl, Unsafe.Add(ref p6, i)),
                Unsafe.Add(ref tbl, Unsafe.Add(ref p7, i))));
        }

        Vector128<ulong> x = AdvSimd.Xor(AdvSimd.Xor(hA, hB), AdvSimd.Xor(hC, hD));
        return x.GetElement(0) ^ x.GetElement(1);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe ulong ProbeAdvSimdLd14L(byte[] data)
    {
        int q = data.Length / 4;
        Vector128<ulong> hA = Vector128<ulong>.Zero;
        Vector128<ulong> hB = Vector128<ulong>.Zero;
        fixed (byte* pSrc = data)
        fixed (ulong* pTbl = GearTable)
        {
            byte* p0 = pSrc, p1 = pSrc + q, p2 = pSrc + 2 * q, p3 = pSrc + 3 * q;
            for (int i = 0; i < q; i++)
            {
                Vector128<ulong> gA = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p0[i]).ToVector128(), 1, pTbl + p1[i]);
                Vector128<ulong> gB = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p2[i]).ToVector128(), 1, pTbl + p3[i]);
                hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), gA);
                hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
            }
        }

        Vector128<ulong> x = AdvSimd.Xor(hA, hB);
        return x.GetElement(0) ^ x.GetElement(1);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe ulong ProbeAdvSimdLd18L(byte[] data)
    {
        int q = data.Length / 8;
        Vector128<ulong> hA = Vector128<ulong>.Zero;
        Vector128<ulong> hB = Vector128<ulong>.Zero;
        Vector128<ulong> hC = Vector128<ulong>.Zero;
        Vector128<ulong> hD = Vector128<ulong>.Zero;
        fixed (byte* pSrc = data)
        fixed (ulong* pTbl = GearTable)
        {
            byte* p0 = pSrc, p1 = pSrc + q, p2 = pSrc + 2 * q, p3 = pSrc + 3 * q;
            byte* p4 = pSrc + 4 * q, p5 = pSrc + 5 * q, p6 = pSrc + 6 * q, p7 = pSrc + 7 * q;
            for (int i = 0; i < q; i++)
            {
                Vector128<ulong> gA = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p0[i]).ToVector128(), 1, pTbl + p1[i]);
                Vector128<ulong> gB = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p2[i]).ToVector128(), 1, pTbl + p3[i]);
                Vector128<ulong> gC = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p4[i]).ToVector128(), 1, pTbl + p5[i]);
                Vector128<ulong> gD = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p6[i]).ToVector128(), 1, pTbl + p7[i]);
                hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), gA);
                hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), gC);
                hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), gD);
            }
        }

        Vector128<ulong> x = AdvSimd.Xor(AdvSimd.Xor(hA, hB), AdvSimd.Xor(hC, hD));
        return x.GetElement(0) ^ x.GetElement(1);
    }

    // =========================================================================
    // Shared Exact Prefix & Cold Hit Resolver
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
        {
            ulong h;
            int scanStart = pos + tStart;
            int scanEnd = pos + blockSize;
            if (tStart < 63)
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
                for (int w = scanStart - 63; w < scanStart; w++)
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

        for (int lane = 1; lane < lanes; lane++)
        {
            int scanStart = pos + (lane * blockSize) + tStart;
            int scanEnd = pos + ((lane + 1) * blockSize);
            ulong h = 0;
            for (int w = scanStart - 63; w < scanStart; w++)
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

    // =========================================================================
    // Standalone 8L+4L AdvSimd candidate & Scalar multi-lane references
    // =========================================================================

    private static int FindCutAdvSimd8L4L(ReadOnlySpan<byte> source, FastCdcProfile profile)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanAdvSimd8L(ref src, ref tbl, ref pos, center, profile.StrictMask, 1024, 32, useCmtst: true, useAddSelf: false, ref hash);
            if (hit >= 0) return hit;
            hit = ScanAdvSimd4L(ref src, ref tbl, ref pos, center, profile.StrictMask, 1024, 32, useCmtst: true, useAddSelf: false, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanAdvSimd8L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, 1024, 32, useCmtst: true, useAddSelf: false, ref hash);
            if (hit >= 0) return hit;
            hit = ScanAdvSimd4L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, 1024, 32, useCmtst: true, useAddSelf: false, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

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
            int hit = ScanScalar2L(ref src, ref tbl, ref pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanScalar2L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanScalar2L(ref byte src, ref ulong tbl, ref int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 2 * blockSize;
        ulong h0 = hash;
        while (pos + stride <= end)
        {
            ulong blockStartH0 = h0;
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ulong h1 = 0;
            for (nint w = -63; w < 0; w++)
            {
                h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
            }

            for (int t = 0; t < blockSize; t += 16)
            {
                ulong any = 0;
                nint offEnd = (nint)t + 16;
                for (nint off = t; off < offEnd; off++)
                {
                    h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)));
                    h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    any |= unchecked(((h0 & mask) - 1) | ((h1 & mask) - 1));
                }

                if ((long)any < 0)
                {
                    return ResolveEarliestHit(ref src, ref tbl, pos, 2, blockSize, t, mask, blockStartH0);
                }
            }

            h0 = h1;
            pos += stride;
        }

        hash = h0;
        return -1;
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
            int hit = ScanScalar4L(ref src, ref tbl, ref pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanScalar4L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanScalar4L(ref byte src, ref ulong tbl, ref int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 4 * blockSize;
        ulong h0 = hash;
        while (pos + stride <= end)
        {
            ulong blockStartH0 = h0;
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ref byte p2 = ref Unsafe.Add(ref p1, blockSize);
            ref byte p3 = ref Unsafe.Add(ref p2, blockSize);
            ulong h1 = 0, h2 = 0, h3 = 0;
            for (nint w = -63; w < 0; w++)
            {
                h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
                h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, w)));
                h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, w)));
            }

            for (int t = 0; t < blockSize; t += 16)
            {
                ulong any = 0;
                nint offEnd = (nint)t + 16;
                for (nint off = t; off < offEnd; off++)
                {
                    h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)));
                    h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)));
                    h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                    any |= unchecked(((h0 & mask) - 1) | ((h1 & mask) - 1) | ((h2 & mask) - 1) | ((h3 & mask) - 1));
                }

                if ((long)any < 0)
                {
                    return ResolveEarliestHit(ref src, ref tbl, pos, 4, blockSize, t, mask, blockStartH0);
                }
            }

            h0 = h3;
            pos += stride;
        }

        hash = h0;
        return -1;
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
            int hit = ScanScalar8L(ref src, ref tbl, ref pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanScalar8L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanScalar8L(ref byte src, ref ulong tbl, ref int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 8 * blockSize;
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
            ulong h1 = 0, h2 = 0, h3 = 0, h4 = 0, h5 = 0, h6 = 0, h7 = 0;
            for (nint w = -63; w < 0; w++)
            {
                h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
                h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, w)));
                h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, w)));
                h4 = unchecked((h4 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p4, w)));
                h5 = unchecked((h5 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p5, w)));
                h6 = unchecked((h6 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p6, w)));
                h7 = unchecked((h7 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p7, w)));
            }

            for (int t = 0; t < blockSize; t += 16)
            {
                ulong any = 0;
                nint offEnd = (nint)t + 16;
                for (nint off = t; off < offEnd; off++)
                {
                    h0 = unchecked((h0 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)));
                    h1 = unchecked((h1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    h2 = unchecked((h2 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)));
                    h3 = unchecked((h3 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                    h4 = unchecked((h4 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p4, off)));
                    h5 = unchecked((h5 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p5, off)));
                    h6 = unchecked((h6 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p6, off)));
                    h7 = unchecked((h7 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p7, off)));
                    ulong a = unchecked(((h0 & mask) - 1) | ((h1 & mask) - 1) | ((h2 & mask) - 1) | ((h3 & mask) - 1));
                    ulong b = unchecked(((h4 & mask) - 1) | ((h5 & mask) - 1) | ((h6 & mask) - 1) | ((h7 & mask) - 1));
                    any |= a | b;
                }

                if ((long)any < 0)
                {
                    return ResolveEarliestHit(ref src, ref tbl, pos, 8, blockSize, t, mask, blockStartH0);
                }
            }

            h0 = h7;
            pos += stride;
        }

        hash = h0;
        return -1;
    }

    // =========================================================================
    // AdvSimd.Arm64 Candidate Variants
    // =========================================================================

    private static int FindCutAdvSimd2L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize, int groupSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanAdvSimd2L(ref src, ref tbl, ref pos, center, profile.StrictMask, blockSize, groupSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanAdvSimd2L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, blockSize, groupSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanAdvSimd2L(ref byte src, ref ulong tbl, ref int pos, int end, ulong mask, int blockSize, int groupSize, ref ulong hash)
    {
        int stride = 2 * blockSize;
        Vector128<ulong> vMask = Vector128.Create(mask);
        Vector128<ulong> vAllOnes = Vector128<ulong>.AllBitsSet;
        ulong h0 = hash;
        while (pos + stride <= end)
        {
            ulong blockStartH0 = h0;
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ulong w1 = 0;
            for (nint w = -63; w < 0; w++)
            {
                w1 = unchecked((w1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
            }

            Vector128<ulong> h = Vector128.Create(h0, w1);
            for (int t = 0; t < blockSize; t += groupSize)
            {
                Vector128<ulong> acc = vAllOnes;
                nint offEnd = (nint)t + groupSize;
                for (nint off = t; off < offEnd; off++)
                {
                    Vector128<ulong> g = Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                    h = AdvSimd.Add(AdvSimd.ShiftLeftLogical(h, 1), g);
                    acc = AdvSimd.And(acc, AdvSimd.Arm64.CompareTest(h, vMask));
                }

                if (AdvSimd.Arm64.MinAcross(acc.AsUInt32()).ToScalar() == 0)
                {
                    return ResolveEarliestHit(ref src, ref tbl, pos, 2, blockSize, t, mask, blockStartH0);
                }
            }

            h0 = h.GetElement(1);
            pos += stride;
        }

        hash = h0;
        return -1;
    }

    private static int FindCutAdvSimd4L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize, int groupSize, bool useCmtst, bool useAddSelf)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanAdvSimd4L(ref src, ref tbl, ref pos, center, profile.StrictMask, blockSize, groupSize, useCmtst, useAddSelf, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanAdvSimd4L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, blockSize, groupSize, useCmtst, useAddSelf, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanAdvSimd4L(
        ref byte src,
        ref ulong tbl,
        ref int pos,
        int end,
        ulong mask,
        int blockSize,
        int groupSize,
        bool useCmtst,
        bool useAddSelf,
        ref ulong hash)
    {
        int stride = 4 * blockSize;
        Vector128<ulong> vMask = Vector128.Create(mask);
        Vector128<ulong> vZero = Vector128<ulong>.Zero;
        Vector128<ulong> vAllOnes = Vector128<ulong>.AllBitsSet;
        ulong h0 = hash;
        while (pos + stride <= end)
        {
            ulong blockStartH0 = h0;
            ref byte p0 = ref Unsafe.Add(ref src, pos);
            ref byte p1 = ref Unsafe.Add(ref p0, blockSize);
            ref byte p2 = ref Unsafe.Add(ref p1, blockSize);
            ref byte p3 = ref Unsafe.Add(ref p2, blockSize);
            ulong w1 = 0;
            Vector128<ulong> hB = vZero;
            for (nint w = -63; w < 0; w++)
            {
                w1 = unchecked((w1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
                hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p2, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p3, w))));
            }

            Vector128<ulong> hA = Vector128.Create(h0, w1);
            for (int t = 0; t < blockSize; t += groupSize)
            {
                nint offEnd = (nint)t + groupSize;
                if (useCmtst)
                {
                    Vector128<ulong> accA = vAllOnes;
                    Vector128<ulong> accB = vAllOnes;
                    for (nint off = t; off < offEnd; off++)
                    {
                        Vector128<ulong> gA = Vector128.Create(
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)),
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off)));
                        Vector128<ulong> gB = Vector128.Create(
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)),
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off)));
                        if (useAddSelf)
                        {
                            hA = AdvSimd.Add(AdvSimd.Add(hA, hA), gA);
                            hB = AdvSimd.Add(AdvSimd.Add(hB, hB), gB);
                        }
                        else
                        {
                            hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), gA);
                            hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                        }

                        accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hA, vMask));
                        accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hB, vMask));
                    }

                    if (AdvSimd.Arm64.MinAcross(AdvSimd.And(accA, accB).AsUInt32()).ToScalar() == 0)
                    {
                        return ResolveEarliestHit(ref src, ref tbl, pos, 4, blockSize, t, mask, blockStartH0);
                    }
                }
                else
                {
                    Vector128<ulong> accA = vZero;
                    Vector128<ulong> accB = vZero;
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
                        accA = AdvSimd.Or(accA, AdvSimd.Arm64.CompareEqual(AdvSimd.And(hA, vMask), vZero));
                        accB = AdvSimd.Or(accB, AdvSimd.Arm64.CompareEqual(AdvSimd.And(hB, vMask), vZero));
                    }

                    if (AdvSimd.Arm64.MaxAcross(AdvSimd.Or(accA, accB).AsUInt32()).ToScalar() != 0)
                    {
                        return ResolveEarliestHit(ref src, ref tbl, pos, 4, blockSize, t, mask, blockStartH0);
                    }
                }
            }

            h0 = hB.GetElement(1);
            pos += stride;
        }

        hash = h0;
        return -1;
    }

    private static int FindCutAdvSimd6L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize, int groupSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanAdvSimd6L(ref src, ref tbl, ref pos, center, profile.StrictMask, blockSize, groupSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanAdvSimd6L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, blockSize, groupSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanAdvSimd6L(ref byte src, ref ulong tbl, ref int pos, int end, ulong mask, int blockSize, int groupSize, ref ulong hash)
    {
        int stride = 6 * blockSize;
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
            ulong w1 = 0;
            Vector128<ulong> hB = Vector128<ulong>.Zero;
            Vector128<ulong> hC = Vector128<ulong>.Zero;
            for (nint w = -63; w < 0; w++)
            {
                w1 = unchecked((w1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
                hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p2, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p3, w))));
                hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p4, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p5, w))));
            }

            Vector128<ulong> hA = Vector128.Create(h0, w1);
            for (int t = 0; t < blockSize; t += groupSize)
            {
                Vector128<ulong> accA = vAllOnes;
                Vector128<ulong> accB = vAllOnes;
                nint offEnd = (nint)t + groupSize;
                for (nint off = t; off < offEnd; off++)
                {
                    hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off))));
                    hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off))));
                    hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), Vector128.Create(
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p4, off)),
                        Unsafe.Add(ref tbl, Unsafe.Add(ref p5, off))));
                    accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hA, vMask));
                    accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hB, vMask));
                    accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hC, vMask));
                }

                if (AdvSimd.Arm64.MinAcross(AdvSimd.And(accA, accB).AsUInt32()).ToScalar() == 0)
                {
                    return ResolveEarliestHit(ref src, ref tbl, pos, 6, blockSize, t, mask, blockStartH0);
                }
            }

            h0 = hC.GetElement(1);
            pos += stride;
        }

        hash = h0;
        return -1;
    }

    private static int FindCutAdvSimd8L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize, int groupSize, bool useCmtst, bool useAddSelf)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanAdvSimd8L(ref src, ref tbl, ref pos, center, profile.StrictMask, blockSize, groupSize, useCmtst, useAddSelf, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanAdvSimd8L(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, blockSize, groupSize, useCmtst, useAddSelf, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanAdvSimd8L(
        ref byte src,
        ref ulong tbl,
        ref int pos,
        int end,
        ulong mask,
        int blockSize,
        int groupSize,
        bool useCmtst,
        bool useAddSelf,
        ref ulong hash)
    {
        int stride = 8 * blockSize;
        Vector128<ulong> vMask = Vector128.Create(mask);
        Vector128<ulong> vZero = Vector128<ulong>.Zero;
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
            ulong w1 = 0;
            Vector128<ulong> hB = vZero, hC = vZero, hD = vZero;
            for (nint w = -63; w < 0; w++)
            {
                w1 = unchecked((w1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
                hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p2, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p3, w))));
                hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p4, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p5, w))));
                hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p6, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p7, w))));
            }

            Vector128<ulong> hA = Vector128.Create(h0, w1);
            for (int t = 0; t < blockSize; t += groupSize)
            {
                nint offEnd = (nint)t + groupSize;
                if (useCmtst)
                {
                    Vector128<ulong> accA = vAllOnes, accB = vAllOnes;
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
                        if (useAddSelf)
                        {
                            hA = AdvSimd.Add(AdvSimd.Add(hA, hA), gA);
                            hB = AdvSimd.Add(AdvSimd.Add(hB, hB), gB);
                            hC = AdvSimd.Add(AdvSimd.Add(hC, hC), gC);
                            hD = AdvSimd.Add(AdvSimd.Add(hD, hD), gD);
                        }
                        else
                        {
                            hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), gA);
                            hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                            hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), gC);
                            hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), gD);
                        }

                        accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hA, vMask));
                        accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hB, vMask));
                        accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hC, vMask));
                        accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hD, vMask));
                    }

                    if (AdvSimd.Arm64.MinAcross(AdvSimd.And(accA, accB).AsUInt32()).ToScalar() == 0)
                    {
                        return ResolveEarliestHit(ref src, ref tbl, pos, 8, blockSize, t, mask, blockStartH0);
                    }
                }
                else
                {
                    Vector128<ulong> accA = vZero, accB = vZero;
                    for (nint off = t; off < offEnd; off++)
                    {
                        hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), Vector128.Create(
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p0, off)),
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p1, off))));
                        hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p2, off)),
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p3, off))));
                        hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), Vector128.Create(
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p4, off)),
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p5, off))));
                        hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), Vector128.Create(
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p6, off)),
                            Unsafe.Add(ref tbl, Unsafe.Add(ref p7, off))));
                        accA = AdvSimd.Or(accA, AdvSimd.Arm64.CompareEqual(AdvSimd.And(hA, vMask), vZero));
                        accB = AdvSimd.Or(accB, AdvSimd.Arm64.CompareEqual(AdvSimd.And(hB, vMask), vZero));
                        accA = AdvSimd.Or(accA, AdvSimd.Arm64.CompareEqual(AdvSimd.And(hC, vMask), vZero));
                        accB = AdvSimd.Or(accB, AdvSimd.Arm64.CompareEqual(AdvSimd.And(hD, vMask), vZero));
                    }

                    if (AdvSimd.Arm64.MaxAcross(AdvSimd.Or(accA, accB).AsUInt32()).ToScalar() != 0)
                    {
                        return ResolveEarliestHit(ref src, ref tbl, pos, 8, blockSize, t, mask, blockStartH0);
                    }
                }
            }

            h0 = hD.GetElement(1);
            pos += stride;
        }

        hash = h0;
        return -1;
    }

    private static int FindCutAdvSimd8LU64(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanAdvSimd8LU64(ref src, ref tbl, ref pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanAdvSimd8LU64(ref src, ref tbl, ref pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static int ScanAdvSimd8LU64(ref byte src, ref ulong tbl, ref int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 8 * blockSize;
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
            ulong w1 = 0;
            Vector128<ulong> hB = Vector128<ulong>.Zero, hC = Vector128<ulong>.Zero, hD = Vector128<ulong>.Zero;
            for (nint w = -63; w < 0; w++)
            {
                w1 = unchecked((w1 << 1) + Unsafe.Add(ref tbl, Unsafe.Add(ref p1, w)));
                hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p2, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p3, w))));
                hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p4, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p5, w))));
                hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), Vector128.Create(
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p6, w)),
                    Unsafe.Add(ref tbl, Unsafe.Add(ref p7, w))));
            }

            Vector128<ulong> hA = Vector128.Create(h0, w1);
            for (int t = 0; t < blockSize; t += 32)
            {
                Vector128<ulong> accA = vAllOnes, accB = vAllOnes;
                for (int off = t; off < t + 32; off += 8)
                {
                    ulong u0 = Unsafe.ReadUnaligned<ulong>(ref Unsafe.Add(ref p0, off));
                    ulong u1 = Unsafe.ReadUnaligned<ulong>(ref Unsafe.Add(ref p1, off));
                    ulong u2 = Unsafe.ReadUnaligned<ulong>(ref Unsafe.Add(ref p2, off));
                    ulong u3 = Unsafe.ReadUnaligned<ulong>(ref Unsafe.Add(ref p3, off));
                    ulong u4 = Unsafe.ReadUnaligned<ulong>(ref Unsafe.Add(ref p4, off));
                    ulong u5 = Unsafe.ReadUnaligned<ulong>(ref Unsafe.Add(ref p5, off));
                    ulong u6 = Unsafe.ReadUnaligned<ulong>(ref Unsafe.Add(ref p6, off));
                    ulong u7 = Unsafe.ReadUnaligned<ulong>(ref Unsafe.Add(ref p7, off));

                    for (int b = 0; b < 8; b++)
                    {
                        hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), Vector128.Create(
                            Unsafe.Add(ref tbl, (byte)u0),
                            Unsafe.Add(ref tbl, (byte)u1)));
                        hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), Vector128.Create(
                            Unsafe.Add(ref tbl, (byte)u2),
                            Unsafe.Add(ref tbl, (byte)u3)));
                        hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), Vector128.Create(
                            Unsafe.Add(ref tbl, (byte)u4),
                            Unsafe.Add(ref tbl, (byte)u5)));
                        hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), Vector128.Create(
                            Unsafe.Add(ref tbl, (byte)u6),
                            Unsafe.Add(ref tbl, (byte)u7)));
                        u0 >>= 8; u1 >>= 8; u2 >>= 8; u3 >>= 8;
                        u4 >>= 8; u5 >>= 8; u6 >>= 8; u7 >>= 8;

                        accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hA, vMask));
                        accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hB, vMask));
                        accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hC, vMask));
                        accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hD, vMask));
                    }
                }

                if (AdvSimd.Arm64.MinAcross(AdvSimd.And(accA, accB).AsUInt32()).ToScalar() == 0)
                {
                    return ResolveEarliestHit(ref src, ref tbl, pos, 8, blockSize, t, mask, blockStartH0);
                }
            }

            h0 = hD.GetElement(1);
            pos += stride;
        }

        hash = h0;
        return -1;
    }

    private static int FindCutAdvSimdLd14L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanAdvSimdLd14L(source, ref pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanAdvSimdLd14L(source, ref pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe int ScanAdvSimdLd14L(ReadOnlySpan<byte> source, ref int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 4 * blockSize;
        if (end - pos < stride) return -1;
        Vector128<ulong> vMask = Vector128.Create(mask);
        Vector128<ulong> vAllOnes = Vector128<ulong>.AllBitsSet;
        ulong h0 = hash;
        fixed (byte* pSrc = source)
        fixed (ulong* pTbl = GearTable)
        {
            while (pos + stride <= end)
            {
                ulong blockStartH0 = h0;
                byte* p0 = pSrc + pos;
                byte* p1 = p0 + blockSize;
                byte* p2 = p1 + blockSize;
                byte* p3 = p2 + blockSize;
                ulong w1 = 0;
                Vector128<ulong> hB = Vector128<ulong>.Zero;
                for (nint w = -63; w < 0; w++)
                {
                    w1 = unchecked((w1 << 1) + pTbl[p1[w]]);
                    Vector128<ulong> gB = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p2[w]).ToVector128(), 1, pTbl + p3[w]);
                    hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                }

                Vector128<ulong> hA = Vector128.Create(h0, w1);
                for (int t = 0; t < blockSize; t += 32)
                {
                    Vector128<ulong> accA = vAllOnes, accB = vAllOnes;
                    for (nint off = t; off < (nint)t + 32; off++)
                    {
                        Vector128<ulong> gA = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p0[off]).ToVector128(), 1, pTbl + p1[off]);
                        Vector128<ulong> gB = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p2[off]).ToVector128(), 1, pTbl + p3[off]);
                        hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), gA);
                        hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                        accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hA, vMask));
                        accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hB, vMask));
                    }

                    if (AdvSimd.Arm64.MinAcross(AdvSimd.And(accA, accB).AsUInt32()).ToScalar() == 0)
                    {
                        return ResolveEarliestHit(ref *pSrc, ref *pTbl, pos, 4, blockSize, t, mask, blockStartH0);
                    }
                }

                h0 = hB.GetElement(1);
                pos += stride;
            }
        }

        hash = h0;
        return -1;
    }

    private static int FindCutAdvSimdLd18L(ReadOnlySpan<byte> source, FastCdcProfile profile, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum) return remaining;
        int center = Math.Min(profile.Target, remaining);
        if (ScanPrefix63(source, profile, remaining, center, out int pos, out ulong hash, out int cut)) return cut;

        ref byte src = ref MemoryMarshal.GetReference(source);
        ref ulong tbl = ref MemoryMarshal.GetArrayDataReference(GearTable);
        if (pos < center)
        {
            int hit = ScanAdvSimdLd18L(source, ref pos, center, profile.StrictMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, center, profile.StrictMask, ref hash);
            if (hit >= 0) return hit;
            pos = center;
        }

        if (pos < remaining)
        {
            int hit = ScanAdvSimdLd18L(source, ref pos, remaining, profile.RelaxedMask, blockSize, ref hash);
            if (hit >= 0) return hit;
            hit = ScanTailScalar(ref src, ref tbl, pos, remaining, profile.RelaxedMask, ref hash);
            if (hit >= 0) return hit;
        }

        return remaining;
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    private static unsafe int ScanAdvSimdLd18L(ReadOnlySpan<byte> source, ref int pos, int end, ulong mask, int blockSize, ref ulong hash)
    {
        int stride = 8 * blockSize;
        if (end - pos < stride) return -1;
        Vector128<ulong> vMask = Vector128.Create(mask);
        Vector128<ulong> vAllOnes = Vector128<ulong>.AllBitsSet;
        ulong h0 = hash;
        fixed (byte* pSrc = source)
        fixed (ulong* pTbl = GearTable)
        {
            while (pos + stride <= end)
            {
                ulong blockStartH0 = h0;
                byte* p0 = pSrc + pos;
                byte* p1 = p0 + blockSize;
                byte* p2 = p1 + blockSize;
                byte* p3 = p2 + blockSize;
                byte* p4 = p3 + blockSize;
                byte* p5 = p4 + blockSize;
                byte* p6 = p5 + blockSize;
                byte* p7 = p6 + blockSize;
                ulong w1 = 0;
                Vector128<ulong> hB = Vector128<ulong>.Zero, hC = Vector128<ulong>.Zero, hD = Vector128<ulong>.Zero;
                for (nint w = -63; w < 0; w++)
                {
                    w1 = unchecked((w1 << 1) + pTbl[p1[w]]);
                    hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p2[w]).ToVector128(), 1, pTbl + p3[w]));
                    hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p4[w]).ToVector128(), 1, pTbl + p5[w]));
                    hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p6[w]).ToVector128(), 1, pTbl + p7[w]));
                }

                Vector128<ulong> hA = Vector128.Create(h0, w1);
                for (int t = 0; t < blockSize; t += 32)
                {
                    Vector128<ulong> accA = vAllOnes, accB = vAllOnes;
                    for (nint off = t; off < (nint)t + 32; off++)
                    {
                        Vector128<ulong> gA = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p0[off]).ToVector128(), 1, pTbl + p1[off]);
                        Vector128<ulong> gB = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p2[off]).ToVector128(), 1, pTbl + p3[off]);
                        Vector128<ulong> gC = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p4[off]).ToVector128(), 1, pTbl + p5[off]);
                        Vector128<ulong> gD = AdvSimd.LoadAndInsertScalar(AdvSimd.LoadVector64(pTbl + p6[off]).ToVector128(), 1, pTbl + p7[off]);
                        hA = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hA, 1), gA);
                        hB = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hB, 1), gB);
                        hC = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hC, 1), gC);
                        hD = AdvSimd.Add(AdvSimd.ShiftLeftLogical(hD, 1), gD);
                        accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hA, vMask));
                        accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hB, vMask));
                        accA = AdvSimd.And(accA, AdvSimd.Arm64.CompareTest(hC, vMask));
                        accB = AdvSimd.And(accB, AdvSimd.Arm64.CompareTest(hD, vMask));
                    }

                    if (AdvSimd.Arm64.MinAcross(AdvSimd.And(accA, accB).AsUInt32()).ToScalar() == 0)
                    {
                        return ResolveEarliestHit(ref *pSrc, ref *pTbl, pos, 8, blockSize, t, mask, blockStartH0);
                    }
                }

                h0 = hD.GetElement(1);
                pos += stride;
            }
        }

        hash = h0;
        return -1;
    }

    // =========================================================================
    // Pure Scalar Clone of ChunkBoundaryState (for exact in-process paired A/B)
    // =========================================================================

    private sealed class ScalarStateBox
    {
        internal ScalarBoundaryState State;
    }

    private struct ScalarBoundaryState(FastCdcProfile profile)
    {
        private readonly FastCdcProfile _profile = profile;
        private int _chunkLength;
        private ulong _gearHash;

        internal ChunkBoundaryScanResult Scan(ReadOnlySpan<byte> source)
        {
            FastCdcProfile fastCdc = _profile;
            int chunkLength = _chunkLength;
            ulong gearHash = _gearHash;
            int index = 0;

            if (chunkLength < fastCdc.Minimum)
            {
                int skipped = Math.Min(fastCdc.Minimum - chunkLength, source.Length);
                chunkLength += skipped;
                index = skipped;
            }

            if (chunkLength < fastCdc.Target)
            {
                int end = index + Math.Min(fastCdc.Target - chunkLength, source.Length - index);
                ulong strictMask = fastCdc.StrictMask;
                for (int i = index; i < end; i++)
                {
                    gearHash = unchecked((gearHash << 1) + FastCdcGearTable.Get(source[i]));
                    if ((gearHash & strictMask) == 0)
                    {
                        _chunkLength = 0;
                        _gearHash = 0;
                        return new ChunkBoundaryScanResult(i, chunkLength + (i - index));
                    }
                }

                chunkLength += end - index;
                index = end;
            }

            if (chunkLength >= fastCdc.Target)
            {
                int end = index + Math.Min(fastCdc.Maximum - chunkLength, source.Length - index);
                ulong relaxedMask = fastCdc.RelaxedMask;
                for (int i = index; i < end; i++)
                {
                    gearHash = unchecked((gearHash << 1) + FastCdcGearTable.Get(source[i]));
                    if ((gearHash & relaxedMask) == 0)
                    {
                        _chunkLength = 0;
                        _gearHash = 0;
                        return new ChunkBoundaryScanResult(i, chunkLength + (i - index));
                    }
                }

                chunkLength += end - index;
                index = end;

                if (chunkLength == fastCdc.Maximum)
                {
                    _chunkLength = 0;
                    _gearHash = 0;
                    return new ChunkBoundaryScanResult(index, chunkLength);
                }
            }

            _chunkLength = chunkLength;
            _gearHash = gearHash;
            return new ChunkBoundaryScanResult(index, 0);
        }

        internal int Finish()
        {
            int completed = _chunkLength;
            _chunkLength = 0;
            _gearHash = 0;
            return completed;
        }
    }

    private sealed class ProdStateBox
    {
        internal ChunkBoundaryState State;
    }

    private static long RunScalarBoundaryStateScan(ReadOnlySpan<byte> data, FastCdcProfile profile, List<int>? cuts)
    {
        var box = new ScalarStateBox { State = new ScalarBoundaryState(profile) };
        long checksum = 0;
        for (int offset = 0; offset < data.Length; offset += ChunkingKernel.IoBufferSize)
        {
            ReadOnlySpan<byte> window = data.Slice(offset, Math.Min(ChunkingKernel.IoBufferSize, data.Length - offset));
            int index = 0;
            while (index < window.Length)
            {
                ChunkBoundaryScanResult result = box.State.Scan(window[index..]);
                index += result.Consumed;
                if (result.HasBoundary)
                {
                    checksum = unchecked((checksum * 31) + result.CompletedChunkLength);
                    cuts?.Add(result.CompletedChunkLength);
                }
            }
        }

        int last = box.State.Finish();
        if (last != 0)
        {
            checksum = unchecked((checksum * 31) + last);
            cuts?.Add(last);
        }

        return checksum;
    }

    private static ulong RunStreamingE2EScalar(ReadOnlySpan<byte> data, FastCdcProfile profile, HashSuiteId suite)
    {
        var box = new ScalarStateBox { State = new ScalarBoundaryState(profile) };
        ulong acc = 0;
        int chunkStart = 0;
        for (int offset = 0; offset < data.Length; offset += ChunkingKernel.IoBufferSize)
        {
            ReadOnlySpan<byte> window = data.Slice(offset, Math.Min(ChunkingKernel.IoBufferSize, data.Length - offset));
            int index = 0;
            while (index < window.Length)
            {
                ChunkBoundaryScanResult result = box.State.Scan(window[index..]);
                index += result.Consumed;
                if (result.HasBoundary)
                {
                    Hash256 h = HashSuiteHasher.Hash(suite, data.Slice(chunkStart, result.CompletedChunkLength));
                    acc = unchecked((acc * 31) + (uint)h.GetHashCode());
                    chunkStart += result.CompletedChunkLength;
                }
            }
        }

        int last = box.State.Finish();
        if (last != 0)
        {
            Hash256 h = HashSuiteHasher.Hash(suite, data.Slice(chunkStart, last));
            acc = unchecked((acc * 31) + (uint)h.GetHashCode());
        }

        return acc;
    }

    private static ulong RunStreamingE2EProduction(ReadOnlySpan<byte> data, ChunkingKernelProfile profile, HashSuiteId suite)
    {
        var box = new ProdStateBox { State = new ChunkBoundaryState(profile) };
        ulong acc = 0;
        int chunkStart = 0;
        for (int offset = 0; offset < data.Length; offset += ChunkingKernel.IoBufferSize)
        {
            ReadOnlySpan<byte> window = data.Slice(offset, Math.Min(ChunkingKernel.IoBufferSize, data.Length - offset));
            int index = 0;
            while (index < window.Length)
            {
                ChunkBoundaryScanResult result = box.State.Scan(window[index..]);
                index += result.Consumed;
                if (result.HasBoundary)
                {
                    Hash256 h = HashSuiteHasher.Hash(suite, data.Slice(chunkStart, result.CompletedChunkLength));
                    acc = unchecked((acc * 31) + (uint)h.GetHashCode());
                    chunkStart += result.CompletedChunkLength;
                }
            }
        }

        int last = box.State.Finish();
        if (last != 0)
        {
            Hash256 h = HashSuiteHasher.Hash(suite, data.Slice(chunkStart, last));
            acc = unchecked((acc * 31) + (uint)h.GetHashCode());
        }

        return acc;
    }

    private static void VerifyStreamingE2E(
        ReadOnlySpan<byte> data,
        FastCdcProfile profile,
        ChunkingKernelProfile kernelProfile,
        HashSuiteId suite,
        ChunkKernelChunk[] expected)
    {
        ulong refAcc = 0;
        foreach (ChunkKernelChunk c in expected)
        {
            refAcc = unchecked((refAcc * 31) + (uint)c.Id.Value.GetHashCode());
        }

        ulong scalarAcc = RunStreamingE2EScalar(data, profile, suite);
        ulong prodAcc = RunStreamingE2EProduction(data, kernelProfile, suite);
        if (scalarAcc != refAcc || prodAcc != refAcc)
        {
            throw new InvalidOperationException($"Streaming E2E hash mismatch for {suite.Value}!");
        }
    }

    private static void VerifyE2E(ReadOnlySpan<byte> data, FastCdcProfile profile, HashSuiteId suite, FindCutFn fn, ChunkKernelChunk[] expected)
    {
        int offset = 0;
        int idx = 0;
        while (offset < data.Length)
        {
            int len = fn(data[offset..], profile);
            Hash256 h = HashSuiteHasher.Hash(suite, data.Slice(offset, len));
            if (idx >= expected.Length || expected[idx].Offset != offset || expected[idx].Length != len || expected[idx].Id != new ChunkId(h))
            {
                throw new InvalidOperationException($"E2E ChunkId mismatch at chunk {idx} for {suite.Value}!");
            }

            offset += len;
            idx++;
        }

        if (idx != expected.Length)
        {
            throw new InvalidOperationException("E2E chunk count mismatch!");
        }
    }

    private static ulong RunE2E(ReadOnlySpan<byte> data, FastCdcProfile profile, HashSuiteId suite, FindCutFn fn)
    {
        int offset = 0;
        ulong acc = 0;
        while (offset < data.Length)
        {
            int len = fn(data[offset..], profile);
            Hash256 h = HashSuiteHasher.Hash(suite, data.Slice(offset, len));
            acc = unchecked((acc * 31) + (uint)h.GetHashCode());
            offset += len;
        }

        return acc;
    }

    // =========================================================================
    // Helpers
    // =========================================================================

    private static void WarmupAll(List<Func<long>> fns, int warmupCalls)
    {
        foreach (Func<long> fn in fns)
        {
            long expected = fn();
            for (int w = 1; w <= warmupCalls; w++)
            {
                long actual = fn();
                if (actual != expected)
                {
                    throw new InvalidOperationException("Non-deterministic result during warmup.");
                }

                if (w % 16 == 0)
                {
                    Thread.Sleep(30);
                }
            }
        }

        Thread.Sleep(150);
    }

    private static long RunCutKernel(ReadOnlySpan<byte> data, FastCdcProfile profile, FindCutFn fn)
    {
        long checksum = 0;
        int offset = 0;
        while (offset < data.Length)
        {
            int len = fn(data[offset..], profile);
            checksum = unchecked((checksum * 31) + len);
            offset += len;
        }

        return checksum;
    }

    private static int[] CollectCuts(ReadOnlySpan<byte> data, FastCdcProfile profile, FindCutFn fn)
    {
        var cuts = new List<int>();
        int offset = 0;
        while (offset < data.Length)
        {
            int len = fn(data[offset..], profile);
            cuts.Add(len);
            offset += len;
        }

        return [.. cuts];
    }

    private static long ComputeCutChecksum(int[] cuts)
    {
        long checksum = 0;
        foreach (int len in cuts)
        {
            checksum = unchecked((checksum * 31) + len);
        }

        return checksum;
    }

    private static SummaryStats BuildStats(string name, string family, List<double> samples, double baselineP50, double floorP50)
    {
        double min = samples.Min();
        double p25 = Percentile(samples, 0.25);
        double p50 = Percentile(samples, 0.50);
        double mean = samples.Average();
        double sd = StdDev(samples, mean);
        double p95 = Percentile(samples, 0.95);
        double gibPerSec = (1e9 / p50) / (1024.0 * 1024.0 * 1024.0);
        return new SummaryStats(
            name,
            family,
            samples.Count,
            min,
            p25,
            p50,
            mean,
            sd,
            p95,
            gibPerSec,
            baselineP50 / p50,
            floorP50 / p50,
            [.. samples]);
    }

    private static double Percentile(List<double> values, double p)
    {
        double[] sorted = [.. values];
        Array.Sort(sorted);
        double index = p * (sorted.Length - 1);
        int lo = (int)Math.Floor(index);
        int hi = (int)Math.Ceiling(index);
        if (lo == hi)
        {
            return sorted[lo];
        }

        return sorted[lo] + ((sorted[hi] - sorted[lo]) * (index - lo));
    }

    private static double StdDev(List<double> values, double mean)
    {
        if (values.Count < 2)
        {
            return 0;
        }

        double sum = 0;
        foreach (double v in values)
        {
            double d = v - mean;
            sum += d * d;
        }

        return Math.Sqrt(sum / (values.Count - 1));
    }

    private static string[] ReadArmCpuInfoSummary()
    {
        if (!OperatingSystem.IsLinux() || !File.Exists("/proc/cpuinfo"))
        {
            return [];
        }

        var result = new HashSet<string>(StringComparer.Ordinal);
        foreach (string line in File.ReadLines("/proc/cpuinfo"))
        {
            if (line.StartsWith("CPU implementer", StringComparison.Ordinal) ||
                line.StartsWith("CPU part", StringComparison.Ordinal) ||
                line.StartsWith("CPU architecture", StringComparison.Ordinal) ||
                line.StartsWith("CPU variant", StringComparison.Ordinal) ||
                line.StartsWith("Model name", StringComparison.Ordinal) ||
                line.StartsWith("Features", StringComparison.Ordinal))
            {
                result.Add(line.Trim());
                if (result.Count >= 12)
                {
                    break;
                }
            }
        }

        return [.. result];
    }

    private static int GetIntArg(string[] args, string name, int fallback)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (string.Equals(args[i], name, StringComparison.OrdinalIgnoreCase) &&
                int.TryParse(args[i + 1], NumberStyles.Integer, CultureInfo.InvariantCulture, out int parsed))
            {
                return parsed;
            }
        }

        return fallback;
    }

    private static string? GetStringArg(string[] args, string name)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (string.Equals(args[i], name, StringComparison.OrdinalIgnoreCase))
            {
                return args[i + 1];
            }
        }

        return null;
    }
}
