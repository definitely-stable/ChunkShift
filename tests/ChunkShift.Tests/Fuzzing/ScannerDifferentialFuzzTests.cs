using System.Buffers.Binary;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.X86;
using System.Runtime.Versioning;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Primitives;
using Xunit.Abstractions;

namespace ChunkShift.Tests.Fuzzing;

/// <summary>
/// CORE011-FUZZ-001 &amp; CORE011-FUZZ-002 (#137): deterministic property-based
/// differential fuzzing for the frozen ChunkScanner contract (P1-P9) and the
/// #153 scanner candidates (SCAN-002 boundary scanners &amp; SCAN-007 seekable
/// parallel segment scanners).
/// Supports env-driven expansion via CHUNKSHIFT_FUZZ_SEEDS,
/// CHUNKSHIFT_SCANNER_FUZZ_ITERATIONS, and CHUNKSHIFT_FUZZ_HEAVY=1.
/// </summary>
public sealed class ScannerDifferentialFuzzTests(ITestOutputHelper output) : IDisposable
{
    private const int Minimum = 16 * 1024;
    private const int Target = 64 * 1024;
    private const int Maximum = 256 * 1024;

    private static readonly FastCdcProfile StableFastCdc = FastCdcProfile.CreateStable64K();
    private static readonly FastCdcProfile CompactFastCdc = new(256, 1024, 4096);

    private static readonly ChunkingKernelProfile StableProfile =
        ChunkingKernelProfile.FastCdcGear(StableFastCdc);

    private static readonly HashSuiteId[] Suites = ScannerDifferentialOracle.AllHashSuites;

    // xUnit creates a separate instance per test. Count actual public invocations
    // (one suite, input and read schedule each), including expected failures.
    private readonly IncrementalHash _sequence = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
    private int _blake3Cases;
    private int _sha256Cases;

    public void Dispose() => _sequence.Dispose();

    private Task ProductionScanner(Stream source, ChunkScanHandler handler, ChunkScanOptions options, CancellationToken ct)
    {
        bool blake3 = options.HashSuite == HashSuiteIds.Blake3256V1;
        if (blake3)
        {
            _blake3Cases++;
        }
        else
        {
            Assert.Equal(HashSuiteIds.Sha256V1, options.HashSuite);
            _sha256Cases++;
        }

        // Delimit even empty scans. Hash actual ordered output, never the expected oracle.
        _sequence.AppendData(blake3 ? "B"u8 : "S"u8);
        return ChunkScanner.ScanAsync(source, (chunk, content, token) =>
        {
            Span<byte> record = stackalloc byte[53];
            record[0] = (byte)'C';
            BinaryPrimitives.WriteInt64LittleEndian(record[1..], chunk.Index);
            BinaryPrimitives.WriteInt64LittleEndian(record[9..], chunk.Offset);
            BinaryPrimitives.WriteInt32LittleEndian(record[17..], chunk.Length);
            chunk.Id.Value.CopyTo(record[21..]);
            _sequence.AppendData(record);
            return handler(chunk, content, token);
        }, options, ct);
    }

    private void Report(string group, int seed, int iterations = 0, int heavyBytes = 0)
    {
        byte[] digest = _sequence.GetHashAndReset();
        output.WriteLine("SCANNER_FUZZ " + JsonSerializer.Serialize(new
        {
            group,
            seed,
            iterations,
            heavyBytes,
            profile = FastCdcProfile.Stable64KProfileId.Value,
            tfm = typeof(ScannerDifferentialFuzzTests).Assembly.GetCustomAttribute<TargetFrameworkAttribute>()!.FrameworkName,
            arch = RuntimeInformation.ProcessArchitecture.ToString(),
            avx2 = Avx2.IsSupported,
            blake3 = _blake3Cases,
            sha256 = _sha256Cases,
            // P9 deliberately makes no claim about the exact stream position at failure.
            sequence = group == "terminal" ? null : Convert.ToHexString(digest),
        }));
        _blake3Cases = _sha256Cases = 0;
    }

    private static readonly int[] CanonicalPeriods =
    [
        1, 2, 3, 4, 7, 8, 16,
        31, 32, 33,
        63, 64, 65,
        127, 128, 256,
    ];

    private static readonly int[] AliasingPeriods =
    [
        4096,
        Minimum,
        Target,
    ];

    private static int[] ReadSeeds()
    {
        string? raw = Environment.GetEnvironmentVariable("CHUNKSHIFT_FUZZ_SEEDS");
        if (string.IsNullOrWhiteSpace(raw))
        {
            return [20261227, 20261228];
        }

        string[] parts = raw.Split(',', StringSplitOptions.TrimEntries);
        int[] seeds = new int[parts.Length];
        for (int i = 0; i < parts.Length; i++)
        {
            seeds[i] = int.Parse(parts[i], System.Globalization.CultureInfo.InvariantCulture);
        }

        return seeds;
    }

    private static int ReadIterations(int defaultCount)
    {
        string? raw = Environment.GetEnvironmentVariable("CHUNKSHIFT_SCANNER_FUZZ_ITERATIONS");
        if (string.IsNullOrWhiteSpace(raw))
        {
            return defaultCount;
        }

        int value = int.Parse(raw, System.Globalization.CultureInfo.InvariantCulture);
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(value);
        return value;
    }

    internal static bool IsHeavyTierEnabled()
    {
        string? raw = Environment.GetEnvironmentVariable("CHUNKSHIFT_FUZZ_HEAVY");
        return string.Equals(raw, "1", StringComparison.Ordinal) ||
               string.Equals(raw, "true", StringComparison.OrdinalIgnoreCase);
    }

    private async Task VerifyBothSuitesAsync(
        byte[] input, int seed, string description, int[] schedule, bool includeOneByteReads, bool includeNonZeroPosition)
    {
        foreach (HashSuiteId suite in Suites)
        {
            ChunkKernelChunk[] verified = await ScannerDifferentialOracle.VerifyStreamPropertiesP1ToP6Async(
                ProductionScanner, "ChunkScanner.Production", input, StableFastCdc, suite,
                seed, description, schedule, includeOneByteReads, includeNonZeroPosition);

            // Non-gating diagnostics for the long periodic cases. The entire
            // sequence was just checked on every schedule. Count it once.
            if (suite == HashSuiteIds.Blake3256V1 && input.Length > 2 * Maximum &&
                (description.StartsWith("periodic-p", StringComparison.Ordinal) ||
                 description.StartsWith("heavy-", StringComparison.Ordinal)))
            {
                output.WriteLine("SCANNER_DISTRIBUTION " + JsonSerializer.Serialize(new
                {
                    description,
                    distribution = ScannerDifferentialOracle.ComputeDistribution(verified, input.Length, StableFastCdc),
                    histogram = verified.GroupBy(chunk => chunk.Length).ToDictionary(g => g.Key, g => g.Count()),
                }));
            }
        }
    }

    [Fact]
    public async Task P1ToP6_SeededRandomAndBoundaryLengths_MatchReferenceAcrossSchedules()
    {
        int[] seeds = ReadSeeds();
        int iterations = ReadIterations(defaultCount: 24);

        // Include exact boundary-adjacent lengths in addition to seeded random streams.
        int[] fixedLengths =
        [
            0, 1, 2,
            Minimum - 64, Minimum - 1, Minimum, Minimum + 1,
            Minimum + 62, Minimum + 63, Minimum + 64,
            Target - 1, Target, Target + 1,
            Maximum - 1, Maximum, Maximum + 1,
            2 * Maximum, 2 * Maximum + 1,
        ];

        foreach (int seed in seeds)
        {
            var rng = new XorShift64(unchecked((ulong)(uint)seed ^ 0xF022_0001_2026UL));
            var reads = new XorShift64(unchecked((ulong)(uint)seed ^ 0x5EED_5C4E_D001UL));
            foreach (int length in fixedLengths)
            {
                byte[] input = rng.NextBytes(length);
                await VerifyBothSuitesAsync(
                    input,
                    seed,
                    $"fixed-len-{length}",
                    BuildRandomSchedule(ref reads),
                    includeOneByteReads: length <= 4096,
                    includeNonZeroPosition: length > 0);
            }

            int completed = 0;
            for (int i = 0; i < iterations; i++)
            {
                // Span from tiny inputs up to multi-chunk (> 2.5x Max).
                int length = rng.NextInt(5) switch
                {
                    0 => rng.NextInt(1024),
                    1 => Minimum - 16 + rng.NextInt(64),
                    2 => Target - 32 + rng.NextInt(128),
                    3 => Maximum - 64 + rng.NextInt(256),
                    _ => Maximum + rng.NextInt(Maximum * 2),
                };
                byte[] input = rng.NextBytes(length);
                await VerifyBothSuitesAsync(
                    input,
                    seed,
                    $"random-{i}-len-{length}",
                    BuildRandomSchedule(ref reads),
                    includeOneByteReads: length <= 4096 || (i % 10 == 0 && length <= Target + 128),
                    includeNonZeroPosition: i % 3 == 0 && length > 0);
                completed++;
            }

            Report("seeded", seed, iterations: completed);
        }
    }

    [Fact]
    public async Task P1ToP6_BoundaryFocusedMutations_MatchReferenceAcrossSchedules()
    {
        int[] seeds = ReadSeeds();
        int baseCount = Math.Max(2, ReadIterations(defaultCount: 6) / 4);
        if (baseCount > 12)
        {
            baseCount = 12;
        }

        foreach (int seed in seeds)
        {
            var rng = new XorShift64(unchecked((ulong)(uint)seed ^ 0xB0AD_CAFE_137UL));
            var reads = new XorShift64(unchecked((ulong)(uint)seed ^ 0x5EED_5C4E_D002UL));
            for (int b = 0; b < baseCount; b++)
            {
                int length = Maximum + rng.NextInt(Maximum * 2);
                byte[] baseInput = rng.NextBytes(length);
                ChunkKernelChunk[] baseCuts = ChunkingReference.Chunk(baseInput, StableProfile, HashSuiteIds.Blake3256V1);
                if (baseCuts.Length < 2)
                {
                    continue;
                }

                // Pick a real discovered cut and mutate/insert/delete at cut-1, cut, and cut+1.
                int cutIndex = rng.NextInt(baseCuts.Length - 1);
                int cut = checked((int)baseCuts[cutIndex].Offset + baseCuts[cutIndex].Length);
                foreach (int delta in new[] { -1, 0, 1 })
                {
                    int pos = Math.Clamp(cut + delta, 0, baseInput.Length - 1);
                    foreach (int op in new[] { 0, 1, 2 })
                    {
                        byte[] mutated = ApplyEdit(baseInput, pos, op, (byte)rng.NextInt(256));
                        await VerifyBothSuitesAsync(
                            mutated,
                            seed,
                            $"boundary-mut-b{b}-d{delta}-op{op}",
                            BuildRandomSchedule(ref reads),
                            includeOneByteReads: false,
                            includeNonZeroPosition: op == 1);
                    }
                }
            }

            Report("edits", seed);
        }
    }

    [Fact]
    public async Task Fuzz002_PeriodicLowEntropyAndCompositeAdversarialMatrix_MatchesReference()
    {
        int[] lengths =
        [
            0, 1,
            Minimum - 1, Minimum, Minimum + 1,
            Target - 1, Target, Target + 1,
            Maximum - 1, Maximum, Maximum + 1,
            1024 * 1024,
        ];

        var rng = new XorShift64(0xAD7E_5A10_F022_0002UL);
        var reads = new XorShift64(0x5EED_5C4E_D003UL);
        foreach (int length in lengths)
        {
            byte[] zeros = new byte[length];
            byte[] ones = new byte[length];
            Array.Fill(ones, (byte)0xFF);

            await VerifyBothSuitesAsync(
                zeros,
                20261227,
                $"all-zero-len{length}",
                BuildRandomSchedule(ref reads),
                includeOneByteReads: length <= 256,
                includeNonZeroPosition: length > 0 && length <= Maximum);

            await VerifyBothSuitesAsync(
                ones,
                20261227,
                $"all-ff-len{length}",
                BuildRandomSchedule(ref reads),
                includeOneByteReads: length <= 256,
                includeNonZeroPosition: length > 0 && length <= Maximum);

            if (length >= Maximum)
            {
                ChunkKernelChunk[] zeroChunks = ChunkingReference.Chunk(zeros, StableProfile, HashSuiteIds.Blake3256V1);
                ChunkLengthDistribution dist = ScannerDifferentialOracle.ComputeDistribution(zeroChunks, length, StableFastCdc);
                Assert.True(dist.ForcedMaximumCount >= length / Maximum);
                Assert.Equal(Maximum, dist.MaxLength);
            }
        }

        // Full canonical period matrix from #137 (1, 2, 3, 4, 7, 8, 16, 31, 32, 33, 63, 64, 65, 127, 128, 256)
        // plus aliasing periods (4096, Minimum, Target).
        const int periodLength = 2 * Maximum + 19;
        int[] periodLengths = IsHeavyTierEnabled() ? [periodLength, .. lengths] : [periodLength];
        foreach (int period in CanonicalPeriods.Concat(AliasingPeriods))
        {
            foreach (int length in periodLengths)
            {
                byte[] data = ScannerDifferentialOracle.CreatePeriodicBuffer(length, period);
                await VerifyBothSuitesAsync(
                    data,
                    20261227,
                    $"periodic-p{period}-len{length}",
                    BuildRandomSchedule(ref reads),
                    includeOneByteReads: length <= 256,
                    includeNonZeroPosition: length > 0 && period is 31 or 64 or 4096);
            }
        }

        // Periodic base with insert/delete immediately before, at, and after a known boundary.
        {
            byte[] periodicBase = ScannerDifferentialOracle.CreatePeriodicBuffer(2 * Maximum + 33, 64);
            ChunkKernelChunk[] baseCuts = ChunkingReference.Chunk(periodicBase, StableProfile, HashSuiteIds.Blake3256V1);
            if (baseCuts.Length >= 2)
            {
                int cut = checked((int)baseCuts[0].Offset + baseCuts[0].Length);
                foreach (int delta in new[] { -1, 0, 1 })
                {
                    int pos = Math.Clamp(cut + delta, 0, periodicBase.Length - 1);
                    foreach (int op in new[] { 1, 2 })
                    {
                        byte[] mutated = ApplyEdit(periodicBase, pos, op, 0xA5);
                        await VerifyBothSuitesAsync(
                            mutated,
                            20261227,
                            $"periodic-mut-d{delta}-op{op}",
                            BuildRandomSchedule(ref reads),
                            includeOneByteReads: false,
                            includeNonZeroPosition: false);
                    }
                }
            }
        }

        // Composite 1: random -> periodic -> random.
        {
            int part = Maximum + 111;
            byte[] composite = new byte[part * 3];
            rng.Fill(composite.AsSpan(0, part));
            ScannerDifferentialOracle.CreatePeriodicBuffer(part, 33).CopyTo(composite.AsSpan(part, part));
            rng.Fill(composite.AsSpan(part * 2, part));
            await VerifyBothSuitesAsync(
                composite,
                20261227,
                "composite-random-periodic-random",
                BuildRandomSchedule(ref reads),
                includeOneByteReads: false,
                includeNonZeroPosition: true);
        }

        // Composite 2: alternating entropy bands.
        {
            byte[] banded = new byte[3 * Maximum + 77];
            for (int offset = 0; offset < banded.Length; offset += 24 * 1024)
            {
                int sliceLen = Math.Min(24 * 1024, banded.Length - offset);
                if (((offset / (24 * 1024)) & 1) == 0)
                {
                    rng.Fill(banded.AsSpan(offset, sliceLen));
                }
                else
                {
                    banded.AsSpan(offset, sliceLen).Fill((byte)((offset >> 12) & 0xFF));
                }
            }

            await VerifyBothSuitesAsync(
                banded,
                20261227,
                "composite-alternating-bands",
                BuildRandomSchedule(ref reads),
                includeOneByteReads: false,
                includeNonZeroPosition: false);
        }

        // Composite 3: long zero/sparse region embedded inside random content.
        {
            byte[] embeddedLowEntropy = rng.NextBytes(3 * Maximum + 55);
            embeddedLowEntropy.AsSpan(Target, Maximum + 123).Fill(0x42);
            await VerifyBothSuitesAsync(
                embeddedLowEntropy,
                20261227,
                "composite-embedded-low-entropy",
                BuildRandomSchedule(ref reads),
                includeOneByteReads: false,
                includeNonZeroPosition: false);
        }

        Report("patterns", 20261227);

        // Optional heavy tier: 64 MiB periodic/composite validation when CHUNKSHIFT_FUZZ_HEAVY=1.
        if (IsHeavyTierEnabled())
        {
            const int heavyLength = 64 * 1024 * 1024;
            byte[] heavyPeriodic = ScannerDifferentialOracle.CreatePeriodicBuffer(heavyLength, 65);
            await VerifyBothSuitesAsync(
                heavyPeriodic,
                20261227,
                "heavy-64mib-periodic-p65",
                [64 * 1024, 131072, 16384, 262144],
                includeOneByteReads: false,
                includeNonZeroPosition: false);
            Array.Clear(heavyPeriodic);
            await VerifyBothSuitesAsync(heavyPeriodic, 20261227, "heavy-64mib-forced-maximum",
                [1, Maximum, 4095, Maximum - 1], includeOneByteReads: false, includeNonZeroPosition: false);
            Report("heavy", 20261227, heavyBytes: heavyPeriodic.Length);
        }
    }

    [Fact]
    public async Task P1ToP6_FirstAdmissibleByteSeedsTheHashAndCutByteStartsNextChunk()
    {
        // No single table entry satisfies the stable strict mask from h=0.
        // B3 72 is the shortest possible hit, exactly at Minimum + 1.
        for (int value = 0; value <= byte.MaxValue; value++)
        {
            Assert.NotEqual(0UL, FastCdcGearTable.Get((byte)value) & StableFastCdc.StrictMask);
        }

        byte[] input = new byte[Minimum + 2];
        input[Minimum] = 0xB3;
        input[Minimum + 1] = 0x72;
        Assert.Equal(Minimum + 1, FastCdcScalar.FindCut(input, StableFastCdc));
        await VerifyBothSuitesAsync(input, 20261227, "first-candidate", [Minimum, 1, 1],
            includeOneByteReads: true, includeNonZeroPosition: true);
        Report("first", 20261227);
    }

    [Fact]
    public async Task P7AndP8_AsyncYieldHandler_IsOrderedNonConcurrentAndPreservesBorrowedMemory()
    {
        var rng = new XorShift64(0x7878_ABCD_137UL);
        byte[] input = rng.NextBytes(3 * Maximum + 111);

        foreach (HashSuiteId suite in Suites)
        {
            await ScannerDifferentialOracle.VerifyStreamOrderingAndBorrowLifetimeAsync(
                ProductionScanner,
                "ChunkScanner.Production",
                input,
                StableFastCdc,
                suite,
                seed: 20261227);
        }

        Report("borrow", 20261227);
    }

    [Fact]
    public async Task P9_CancellationFaultInjectionAndZeroByteEof_ObeyContracts()
    {
        var rng = new XorShift64(0x9999_C0DE_137UL);
        byte[] input = rng.NextBytes(3 * Maximum + 512);

        foreach (HashSuiteId suite in Suites)
        {
            await ScannerDifferentialOracle.VerifyStreamCancellationAndFaultsAsync(
                ProductionScanner, "ChunkScanner.Production", input, StableFastCdc, suite, seed: 20261227);

            // Zero-byte read signals EOF per Stream contract and must not loop.
            const int stopAfter = Minimum + 500;
            using var source = new ZeroByteEofStream(input, stopAfter);
            int chunks = 0;
            await ProductionScanner(
                source,
                (chunk, content, _) =>
                {
                    chunks++;
                    Assert.Equal(stopAfter, chunk.Length);
                    Assert.True(content.Span.SequenceEqual(input.AsSpan(0, stopAfter)));
                    Assert.Equal(new ChunkId(HashSuiteHasher.Hash(suite, content.Span)), chunk.Id);
                    return ValueTask.CompletedTask;
                },
                new ChunkScanOptions { HashSuite = suite },
                CancellationToken.None);
            Assert.Equal(1, chunks);
            Assert.False(source.Disposed);
        }

        Report("terminal", 20261227);
    }

    [Fact]
    public void Scan002Oracle_ProductionBoundaryState_PassesStableAndCompactProfiles()
    {
        // Exercise the same state and ISA dispatch used by ScanAsync. The oracle
        // independently uses FastCdcScalar.FindCut for the expected boundary.
        static int FindCut(ReadOnlySpan<byte> input, FastCdcProfile profile)
        {
            var state = new ChunkBoundaryState(ChunkingKernelProfile.FastCdcGear(profile));
            ChunkBoundaryScanResult result = state.Scan(input);
            return result.HasBoundary ? result.CompletedChunkLength : state.Finish();
        }

        ScannerDifferentialOracle.VerifyBoundaryFinder(
            FindCut,
            "ChunkBoundaryState.Production",
            StableFastCdc,
            seed: 20261227,
            randomInputs: 8);

        ScannerDifferentialOracle.VerifyBoundaryFinder(
            FindCut,
            "ChunkBoundaryState.Production",
            CompactFastCdc,
            seed: 20261227,
            blockSizes: [256, 512, 1024],
            randomInputs: 12);
    }

    [Fact]
    public async Task Scan007Oracle_ReferenceSpeculativeParallelScanner_PassesStableAndCompactProfiles()
    {
        ParallelSegmentScanner refParallel = ReferenceSpeculativeParallelScanAsync;

        await ScannerDifferentialOracle.VerifyParallelSegmentScannerAsync(
            refParallel,
            "ReferenceSpeculativeParallel",
            StableFastCdc,
            seed: 20261227,
            randomJitterTrials: 4,
            checkWastedWorkBound: true);

        await ScannerDifferentialOracle.VerifyParallelSegmentScannerAsync(
            refParallel,
            "ReferenceSpeculativeParallel",
            CompactFastCdc,
            seed: 20261227,
            randomJitterTrials: 6,
            checkWastedWorkBound: true);
    }

    [Fact]
    public void Scan002Oracle_DetectsInjectedBugsAndEmitsReplayDiagnostics()
    {
        // Mutant 1: stops prefix / drops candidate at Minimum + 63.
        ScannerOracleException ex1 = Assert.Throws<ScannerOracleException>(() =>
            ScannerDifferentialOracle.VerifyBoundaryFinder(
                (src, prof) =>
                {
                    int cut = FastCdcScalar.FindCut(src, prof);
                    return cut == prof.Minimum + 63 ? Math.Min(src.Length, prof.Maximum) : cut;
                },
                "Mutant.DropMinPlus63",
                StableFastCdc,
                seed: 20261227,
                laneCounts: [2],
                blockSizes: [256],
                randomInputs: 0));
        Assert.Equal("Mutant.DropMinPlus63", ex1.Report.BackendName);
        Assert.Equal(20261227, ex1.Report.Seed);
        Assert.Equal(FastCdcProfile.Stable64KProfileId.Value, ex1.Report.ProfileId);
        Assert.Contains("CHUNKSHIFT_FUZZ_SEEDS=20261227", ex1.Message, StringComparison.Ordinal);
        Assert.False(string.IsNullOrWhiteSpace(ex1.Report.SourceSha256));
        Assert.False(string.IsNullOrWhiteSpace(ex1.Report.ProfileFingerprint));
        Assert.True(
            ex1.Report.CaseDescription.Contains("min+63", StringComparison.Ordinal) ||
            ex1.Report.ExpectedPreview.Contains($"+{StableFastCdc.Minimum + 63}", StringComparison.Ordinal),
            $"Unexpected failure report for DropMinPlus63: {ex1.Report}");

        // Mutant 2: uses StrictMask across the entire chunk (breaks Target switch).
        ScannerOracleException ex2 = Assert.Throws<ScannerOracleException>(() =>
            ScannerDifferentialOracle.VerifyBoundaryFinder(
                (src, prof) =>
                {
                    int remaining = Math.Min(src.Length, prof.Maximum);
                    if (remaining <= prof.Minimum)
                    {
                        return remaining;
                    }

                    ulong hash = 0;
                    for (int i = prof.Minimum; i < remaining; i++)
                    {
                        hash = unchecked((hash << 1) + FastCdcGearTable.Get(src[i]));
                        if ((hash & prof.StrictMask) == 0)
                        {
                            return i;
                        }
                    }

                    return remaining;
                },
                "Mutant.StrictMaskEverywhere",
                CompactFastCdc,
                seed: 20261227,
                laneCounts: [2],
                blockSizes: [256],
                randomInputs: 0));
        Assert.Equal("Mutant.StrictMaskEverywhere", ex2.Report.BackendName);
        Assert.NotEqual(ex2.Report.ExpectedPreview, ex2.Report.ActualPreview);

        // Mutant 3: uses RelaxedMask across the entire chunk (cuts at Target - 1 shadow).
        ScannerOracleException ex3 = Assert.Throws<ScannerOracleException>(() =>
            ScannerDifferentialOracle.VerifyBoundaryFinder(
                (src, prof) =>
                {
                    int remaining = Math.Min(src.Length, prof.Maximum);
                    if (remaining <= prof.Minimum)
                    {
                        return remaining;
                    }

                    ulong hash = 0;
                    for (int i = prof.Minimum; i < remaining; i++)
                    {
                        hash = unchecked((hash << 1) + FastCdcGearTable.Get(src[i]));
                        if ((hash & prof.RelaxedMask) == 0)
                        {
                            return i;
                        }
                    }

                    return remaining;
                },
                "Mutant.RelaxedMaskEverywhere",
                CompactFastCdc,
                seed: 20261227,
                laneCounts: [2],
                blockSizes: [256],
                randomInputs: 0));
        Assert.Equal("Mutant.RelaxedMaskEverywhere", ex3.Report.BackendName);
        Assert.NotEqual(ex3.Report.ExpectedPreview, ex3.Report.ActualPreview);

        // Mutant 4: skips candidate inside OR-reduced group (returns second hit instead of first).
        ScannerOracleException ex4 = Assert.Throws<ScannerOracleException>(() =>
            ScannerDifferentialOracle.VerifyBoundaryFinder(
                (src, prof) =>
                {
                    int remaining = Math.Min(src.Length, prof.Maximum);
                    if (remaining <= prof.Minimum)
                    {
                        return remaining;
                    }

                    int center = Math.Min(prof.Target, remaining);
                    ulong hash = 0;
                    int firstHit = -1;
                    for (int i = prof.Minimum; i < remaining; i++)
                    {
                        hash = unchecked((hash << 1) + FastCdcGearTable.Get(src[i]));
                        ulong mask = i < center ? prof.StrictMask : prof.RelaxedMask;
                        if ((hash & mask) == 0)
                        {
                            if (firstHit < 0)
                            {
                                firstHit = i;
                                continue;
                            }

                            return i;
                        }
                    }

                    return firstHit >= 0 ? firstHit : remaining;
                },
                "Mutant.PickSecondHit",
                CompactFastCdc,
                seed: 20261227,
                laneCounts: [2],
                blockSizes: [256],
                randomInputs: 0));
        Assert.Equal("Mutant.PickSecondHit", ex4.Report.BackendName);
        Assert.NotEqual(ex4.Report.ExpectedPreview, ex4.Report.ActualPreview);

        // Also assert exact synthesized edge invariants directly (independent of tail bytes).
        var rng = new XorShift64(0x1370_5CA2_0002UL);
        byte[] adjTarget = FastCdcCandidateSynthesizer.BuildAdjacentPairBuffer(
            CompactFastCdc.Maximum + 128,
            CompactFastCdc.Target - 1,
            CutCandidateKind.RelaxedOnly,
            CompactFastCdc.Target,
            CutCandidateKind.RelaxedOnly,
            CompactFastCdc,
            ref rng);
        Assert.Equal(CompactFastCdc.Target, FastCdcScalar.FindCut(adjTarget, CompactFastCdc));
        ulong hBeforeTarget = FastCdcCandidateSynthesizer.ComputeZeroStartedHash(adjTarget, CompactFastCdc.Target - 1, CompactFastCdc);
        Assert.Equal(0UL, hBeforeTarget & CompactFastCdc.RelaxedMask);
        Assert.NotEqual(0UL, hBeforeTarget & CompactFastCdc.StrictMask);

        byte[] multiHit = FastCdcCandidateSynthesizer.BuildMultiCandidateBuffer(
            CompactFastCdc.Maximum + 128,
            [(CompactFastCdc.Minimum + 256, CutCandidateKind.Natural), (CompactFastCdc.Minimum + 260, CutCandidateKind.Natural), (CompactFastCdc.Minimum + 267, CutCandidateKind.Natural)],
            CompactFastCdc,
            ref rng);
        Assert.Equal(CompactFastCdc.Minimum + 256, FastCdcScalar.FindCut(multiHit, CompactFastCdc));
        foreach (int hitPos in new[] { CompactFastCdc.Minimum + 256, CompactFastCdc.Minimum + 260, CompactFastCdc.Minimum + 267 })
        {
            ulong h = FastCdcCandidateSynthesizer.ComputeZeroStartedHash(multiHit, hitPos, CompactFastCdc);
            Assert.Equal(0UL, h & FastCdcCandidateSynthesizer.MaskForOffset(hitPos, CompactFastCdc));
        }
    }

    [Fact]
    public async Task Scan007Oracle_DetectsCutMismatchAndUnboundedWastedWork()
    {
        // Mutant 1: blindly cuts each segment independently without converging.
        ScannerOracleException ex1 = await Assert.ThrowsAsync<ScannerOracleException>(() =>
            ScannerDifferentialOracle.VerifyParallelSegmentScannerAsync(
                (source, profile, suite, splits, _) =>
                {
                    var kp = ChunkingKernelProfile.FastCdcGear(profile);
                    var chunks = new List<ChunkKernelChunk>();
                    int start = 0;
                    for (int s = 0; s <= splits.Length; s++)
                    {
                        int end = s < splits.Length ? splits[s] : source.Length;
                        ChunkKernelChunk[] segChunks = ChunkingReference.Chunk(source.Span[start..end], kp, suite);
                        foreach (ChunkKernelChunk c in segChunks)
                        {
                            chunks.Add(new ChunkKernelChunk(start + c.Offset, c.Length, c.Id));
                        }

                        start = end;
                    }

                    return ValueTask.FromResult(new ParallelScanOutput([.. chunks]));
                },
                "Mutant.NoConvergence",
                CompactFastCdc,
                seed: 20261227,
                segmentCounts: [2],
                randomJitterTrials: 1));
        Assert.Equal(2, ex1.Report.SegmentCountK);
        Assert.NotNull(ex1.Report.SplitOffsets);
        Assert.NotEmpty(ex1.Report.SplitOffsets);

        // Mutant 2: exact cuts, but reports runaway WastedSpeculativeBytes.
        ScannerOracleException ex2 = await Assert.ThrowsAsync<ScannerOracleException>(() =>
            ScannerDifferentialOracle.VerifyParallelSegmentScannerAsync(
                (source, profile, suite, splits, _) =>
                {
                    ChunkKernelChunk[] exact = ChunkingReference.Chunk(source.Span, ChunkingKernelProfile.FastCdcGear(profile), suite);
                    long bogusWasted = source.Length * 100L + profile.Maximum * 100L;
                    return ValueTask.FromResult(new ParallelScanOutput(exact, new ScanDiagnosticTelemetry(bogusWasted, 0)));
                },
                "Mutant.RunawayWastedWork",
                CompactFastCdc,
                seed: 20261227,
                segmentCounts: [2],
                randomJitterTrials: 1,
                checkWastedWorkBound: true));
        Assert.Contains("WastedSpeculativeBytes", ex2.Report.FailureDetail, StringComparison.Ordinal);
    }

    [Fact]
    public void RetainedSeedReplay_ProducesIdenticalDigestAndChunkSequence()
    {
        const int retainedSeed = 20261227;
        var rng = new XorShift64(unchecked((ulong)(uint)retainedSeed ^ 0x1370_BEEF_CAFEUL));
        byte[] sample = rng.NextBytes(2 * Maximum + 777);

        ChunkKernelChunk[] first = ChunkingReference.Chunk(sample, StableProfile, HashSuiteIds.Blake3256V1);
        ChunkKernelChunk[] second = ChunkingReference.Chunk(sample, StableProfile, HashSuiteIds.Blake3256V1);
        Assert.Equal(first, second);

        ChunkLengthDistribution dist = ScannerDifferentialOracle.ComputeDistribution(first, sample.Length, StableFastCdc);
        Assert.Equal(first.Length, dist.ChunkCount);
        Assert.InRange(dist.MinLength, 1, Maximum);
        Assert.InRange(dist.MaxLength, dist.MinLength, Maximum);
        Assert.True(dist.BoundaryDensityPerMiB > 0);
    }

    /// <summary>
    /// Test-only reference exact speculative parallel segment scanner implementing the
    /// SCAN-007 theorem (same coordinates => shared cut position resynchronizes the stream)
    /// and tracking wasted speculative bytes + stitch-buffer bytes copied.
    /// </summary>
    private static async ValueTask<ParallelScanOutput> ReferenceSpeculativeParallelScanAsync(
        ReadOnlyMemory<byte> source,
        FastCdcProfile profile,
        HashSuiteId suite,
        int[] splitOffsets,
        CancellationToken cancellationToken)
    {
        int totalLength = source.Length;
        if (totalLength == 0)
        {
            return new ParallelScanOutput([], default);
        }

        int[] normalized = ScannerDifferentialOracle.NormalizeSplits(totalLength, splitOffsets);
        int segmentCount = normalized.Length + 1;
        int[] segStarts = new int[segmentCount];
        int[] segEnds = new int[segmentCount];
        for (int i = 0; i < segmentCount; i++)
        {
            segStarts[i] = i == 0 ? 0 : normalized[i - 1];
            segEnds[i] = i < normalized.Length ? normalized[i] : totalLength;
        }

        // Phase 1: speculatively cut segments 1..K-1 from their segment starts in parallel.
        List<int>[] speculativeCuts = new List<int>[segmentCount];
        if (segmentCount > 1)
        {
            Task[] tasks = new Task[segmentCount - 1];
            for (int seg = 1; seg < segmentCount; seg++)
            {
                int localSeg = seg;
                tasks[seg - 1] = Task.Run(() =>
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    int start = segStarts[localSeg];
                    int end = segEnds[localSeg];
                    var cuts = new List<int>();
                    int pos = start;
                    while (pos < end)
                    {
                        int cutLen = FastCdcScalar.FindCut(source.Span[pos..end], profile);
                        pos += cutLen;
                        // Record only interior cuts (excluding segment EOF forced cut).
                        if (pos < end)
                        {
                            cuts.Add(pos);
                        }
                    }

                    speculativeCuts[localSeg] = cuts;
                }, cancellationToken);
            }

            await Task.WhenAll(tasks);
        }

        // Phase 2: walk true cuts sequentially, adopting a segment's speculative tail as soon as
        // a true cut coincides with one of its interior speculative cut positions.
        var result = new List<ChunkKernelChunk>();
        long wastedBytes = 0;
        long bytesCopied = 0;
        int current = 0;

        for (int seg = 0; seg < segmentCount && current < totalLength; seg++)
        {
            int segStart = segStarts[seg];
            int segEnd = segEnds[seg];
            if (current >= segEnd)
            {
                // This segment was completely spanned by a chunk straddling from an earlier segment.
                if (seg > 0)
                {
                    wastedBytes += segEnd - segStart;
                }

                continue;
            }

            HashSet<int>? specSet = null;
            List<int>? specList = seg > 0 ? speculativeCuts[seg] : null;
            if (specList is { Count: > 0 })
            {
                specSet = new HashSet<int>(specList);
            }

            bool converged = false;
            while (current < segEnd)
            {
                if (seg > 0 && specSet is not null && specSet.Contains(current))
                {
                    // Exact convergence: adopt speculative interior cuts from this position onward!
                    wastedBytes += current - segStart;
                    converged = true;

                    int startIdx = specList!.BinarySearch(current);
                    int nextPos = current;
                    for (int idx = startIdx + 1; idx < specList.Count; idx++)
                    {
                        int cutPos = specList[idx];
                        Hash256 h = HashSuiteHasher.Hash(suite, source.Span[nextPos..cutPos]);
                        result.Add(new ChunkKernelChunk(nextPos, cutPos - nextPos, new ChunkId(h)));
                        nextPos = cutPos;
                    }

                    current = nextPos;
                    break;
                }

                // True sequential step (also handles chunks straddling into later segments).
                int len = FastCdcScalar.FindCut(source.Span[current..], profile);
                int nextCut = current + len;
                if (nextCut > segEnd && seg < segmentCount - 1)
                {
                    bytesCopied += len;
                }

                Hash256 hash = HashSuiteHasher.Hash(suite, source.Span[current..nextCut]);
                result.Add(new ChunkKernelChunk(current, len, new ChunkId(hash)));
                current = nextCut;
            }

            if (seg > 0 && !converged)
            {
                // Speculative cuts in this segment never coincided with true cuts.
                wastedBytes += segEnd - segStart;
            }
        }

        // If a tail chunk remains inside the final segment after convergence adopted interior cuts:
        while (current < totalLength)
        {
            int len = FastCdcScalar.FindCut(source.Span[current..], profile);
            Hash256 hash = HashSuiteHasher.Hash(suite, source.Span[current..(current + len)]);
            result.Add(new ChunkKernelChunk(current, len, new ChunkId(hash)));
            current += len;
        }

        return new ParallelScanOutput([.. result], new ScanDiagnosticTelemetry(wastedBytes, bytesCopied));
    }

    private static int[] BuildRandomSchedule(ref XorShift64 rng)
    {
        int count = 4 + rng.NextInt(9);
        int[] schedule = new int[count];
        for (int i = 0; i < count; i++)
        {
            schedule[i] = rng.NextInt(4) switch
            {
                0 => 1 + rng.NextInt(32),
                1 => 33 + rng.NextInt(2048),
                2 => 2049 + rng.NextInt(65536),
                _ => 65537 + rng.NextInt(Maximum),
            };
        }

        return schedule;
    }

    private static byte[] ApplyEdit(byte[] source, int offset, int op, byte value)
    {
        if (op == 0)
        {
            byte[] copy = (byte[])source.Clone();
            copy[offset] ^= (byte)(value == 0 ? 0xA5 : value);
            return copy;
        }

        if (op == 1)
        {
            byte[] inserted = new byte[source.Length + 1];
            source.AsSpan(0, offset).CopyTo(inserted);
            inserted[offset] = value;
            source.AsSpan(offset).CopyTo(inserted.AsSpan(offset + 1));
            return inserted;
        }

        byte[] removed = new byte[source.Length - 1];
        source.AsSpan(0, offset).CopyTo(removed);
        source.AsSpan(offset + 1).CopyTo(removed.AsSpan(offset));
        return removed;
    }

    private sealed class ZeroByteEofStream(byte[] data, int stopAfterBytes) : Stream
    {
        private int _position;
        public bool Disposed { get; private set; }

        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override int Read(byte[] buffer, int offset, int count) => ReadCore(buffer.AsSpan(offset, count));

        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            cancellationToken.ThrowIfCancellationRequested();
            return ValueTask.FromResult(ReadCore(buffer.Span));
        }

        private int ReadCore(Span<byte> destination)
        {
            if (destination.IsEmpty || _position >= stopAfterBytes)
            {
                return 0;
            }

            int count = Math.Min(destination.Length, stopAfterBytes - _position);
            data.AsSpan(_position, count).CopyTo(destination);
            _position += count;
            return count;
        }

        protected override void Dispose(bool disposing)
        {
            Disposed = true;
            base.Dispose(disposing);
        }

        public override void Flush() => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
