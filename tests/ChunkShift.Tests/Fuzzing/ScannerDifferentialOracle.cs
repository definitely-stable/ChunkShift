using System.Globalization;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.Arm;
using System.Security.Cryptography;
using System.Text;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Primitives;

namespace ChunkShift.Tests.Fuzzing;

/// <summary>
/// Delegate matching <see cref="FastCdcScalar.FindCut"/> for verifying SCAN-002 boundary candidates.
/// </summary>
internal delegate int FastCdcBoundaryFinder(ReadOnlySpan<byte> source, FastCdcProfile profile);

/// <summary>
/// Delegate for verifying SCAN-007 seekable parallel segment-cutting candidates.
/// <paramref name="splitOffsets"/> holds strictly increasing interior split positions inside
/// (0, <paramref name="source"/>.Length), defining <c>splitOffsets.Length + 1</c> segments.
/// </summary>
internal delegate ValueTask<ParallelScanOutput> ParallelSegmentScanner(
    ReadOnlyMemory<byte> source,
    FastCdcProfile profile,
    HashSuiteId hashSuite,
    int[] splitOffsets,
    CancellationToken cancellationToken);

/// <summary>
/// Delegate matching <see cref="ChunkScanner.ScanAsync"/> for verifying full P1-P9 stream contracts.
/// </summary>
internal delegate Task StreamScannerAsync(
    Stream source,
    ChunkScanHandler handler,
    ChunkScanOptions options,
    CancellationToken cancellationToken);

/// <summary>
/// Diagnostic identity attached to a candidate verification run.
/// </summary>
internal readonly record struct ScanCandidateContext(
    string BackendName,
    int? LanesK = null,
    int? BlockSizeB = null,
    int? SegmentCountK = null,
    int[]? SplitOffsets = null);

/// <summary>
/// Optional work/copy telemetry returned by a parallel segment scanner candidate.
/// </summary>
internal readonly record struct ScanDiagnosticTelemetry(
    long WastedSpeculativeBytes = 0,
    long BytesCopied = 0);

/// <summary>
/// Output of a <see cref="ParallelSegmentScanner"/> invocation.
/// </summary>
internal readonly record struct ParallelScanOutput(
    ChunkKernelChunk[] Chunks,
    ScanDiagnosticTelemetry Telemetry = default);

/// <summary>
/// Non-gating diagnostic distribution summary for adversarial corpora (#137).
/// </summary>
internal readonly record struct ChunkLengthDistribution(
    int ChunkCount,
    int MinLength,
    double MeanLength,
    double CoefficientOfVariation,
    int P95Length,
    int P99Length,
    int MaxLength,
    int ForcedMaximumCount,
    double BoundaryDensityPerMiB);

/// <summary>
/// Structured replay artifact emitted whenever an oracle property fails.
/// </summary>
internal sealed record ScanFailureReport(
    string BackendName,
    string CaseDescription,
    int? Seed,
    int? LanesK,
    int? BlockSizeB,
    int? SegmentCountK,
    int[]? SplitOffsets,
    int[]? ReadSchedule,
    string? InjectionPoint,
    long SourceLength,
    string SourceSha256,
    string ProfileId,
    string ProfileFingerprint,
    string HashSuiteId,
    string Architecture,
    string Runtime,
    string FailureDetail,
    string ExpectedPreview,
    string ActualPreview)
{
    public override string ToString()
    {
        var sb = new StringBuilder();
        sb.AppendLine(CultureInfo.InvariantCulture, $"[ScannerOracleFailure] backend={BackendName} case={CaseDescription}");
        sb.AppendLine(CultureInfo.InvariantCulture, $"  env: arch={Architecture} runtime={Runtime}");
        sb.AppendLine(CultureInfo.InvariantCulture, $"  profile: {ProfileId} (fp={ProfileFingerprint}) hash={HashSuiteId}");
        sb.AppendLine(CultureInfo.InvariantCulture, $"  source: length={SourceLength} sha256={SourceSha256}");
        if (Seed.HasValue)
        {
            sb.AppendLine(CultureInfo.InvariantCulture, $"  seed={Seed.Value}");
        }

        if (LanesK.HasValue || BlockSizeB.HasValue || SegmentCountK.HasValue)
        {
            sb.AppendLine(CultureInfo.InvariantCulture, $"  params: k={LanesK?.ToString(CultureInfo.InvariantCulture) ?? "-"} B={BlockSizeB?.ToString(CultureInfo.InvariantCulture) ?? "-"} K={SegmentCountK?.ToString(CultureInfo.InvariantCulture) ?? "-"}");
        }

        if (SplitOffsets is not null)
        {
            sb.AppendLine(CultureInfo.InvariantCulture, $"  splitOffsets=[{string.Join(',', SplitOffsets)}]");
        }

        if (ReadSchedule is not null)
        {
            sb.AppendLine(CultureInfo.InvariantCulture, $"  readSchedule=[{string.Join(',', ReadSchedule)}]");
        }

        if (InjectionPoint is not null)
        {
            sb.AppendLine(CultureInfo.InvariantCulture, $"  injection={InjectionPoint}");
        }

        sb.AppendLine(CultureInfo.InvariantCulture, $"  detail: {FailureDetail}");
        sb.AppendLine(CultureInfo.InvariantCulture, $"  expected: {ExpectedPreview}");
        sb.AppendLine(CultureInfo.InvariantCulture, $"  actual: {ActualPreview}");
        return sb.ToString();
    }
}

/// <summary>
/// Exception raised by <see cref="ScannerDifferentialOracle"/> with a full replay report.
/// </summary>
internal sealed class ScannerOracleException(ScanFailureReport report, Exception? innerException = null)
    : Exception(report.ToString(), innerException)
{
    internal ScanFailureReport Report { get; } = report;
}

/// <summary>
/// Reusable #137 differential oracle harness for existing Core scanner contracts (P1-P9),
/// SCAN-002 boundary finder candidates (002a/002b/002c), and SCAN-007 seekable parallel
/// segment-cutting candidates.
/// </summary>
internal static class ScannerDifferentialOracle
{
    internal static readonly int[] DefaultLaneCounts = [2, 4, 8];
    internal static readonly int[] DefaultBlockSizes = [256, 512, 1024, 4096];
    internal static readonly int[] DefaultSegmentCounts = [1, 2, 4, 8];

    internal static readonly HashSuiteId[] AllHashSuites =
    [
        HashSuiteIds.Blake3256V1,
        HashSuiteIds.Sha256V1,
    ];

    /// <summary>
    /// Runs the complete SCAN-002 differential oracle suite against a boundary finder candidate,
    /// covering:
    /// - Minimum + 62 / 63 / 64 exact prefix -> 64-byte window hash switchover;
    /// - lane/block edges and 63-byte warm-up interiors for k=2/4/8 and B=256/512/1024/4096;
    /// - multiple candidates inside one OR-reduced group (first-hit precedence &amp; lane precedence);
    /// - strict/relaxed mask switch at Target within one group;
    /// - forced Maximum edge cases and non-aligned subsequent chunks;
    /// - seeded random/periodic/adversarial multi-chunk inputs across both hash suites.
    /// </summary>
    internal static void VerifyBoundaryFinder(
        FastCdcBoundaryFinder candidate,
        string backendName,
        FastCdcProfile profile,
        int seed = 20261227,
        int[]? laneCounts = null,
        int[]? blockSizes = null,
        int randomInputs = 12)
    {
        ArgumentNullException.ThrowIfNull(candidate);
        ArgumentException.ThrowIfNullOrWhiteSpace(backendName);

        int[] ks = laneCounts ?? DefaultLaneCounts;
        int[] bs = blockSizes ?? DefaultBlockSizes;
        var rng = new XorShift64(unchecked((ulong)(uint)seed ^ 0x5CA2_0002_0137UL));
        int min = profile.Minimum;
        int target = profile.Target;
        int max = profile.Maximum;
        int fullLen = max + 512;

        // 1. Exact prefix -> 64-byte window hash switchover: Minimum + 62, Minimum + 63, Minimum + 64.
        foreach (int rel in new[] { min + 62, min + 63, min + 64 })
        {
            if (rel >= max)
            {
                continue;
            }

            byte[] data = FastCdcCandidateSynthesizer.BuildSingleCutBuffer(fullLen, rel, profile, ref rng);
            // Ensure Minimum - 1 is non-zero so a buggy window warm-up starting at Minimum - 1 differs.
            if (data[min - 1] == 0)
            {
                data[min - 1] = 0x5A;
            }

            AssertSingleCutAndMultiChunk(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                data,
                seed,
                $"scan002-prefix-window-switch-min+{rel - min}");

            // Also test with buffer ending right at rel, rel + 1, and rel + 2.
            foreach (int trimLen in new[] { rel, rel + 1, Math.Min(fullLen, rel + 65) })
            {
                AssertSingleCutMatch(
                    candidate,
                    new ScanCandidateContext(backendName),
                    profile,
                    data.AsSpan(0, trimLen),
                    seed,
                    $"scan002-prefix-window-trim-min+{rel - min}-len{trimLen}");
            }

            // Also test a 2-chunk stream where chunk 0 cuts at rel (non-aligned chunk start for chunk 1).
            int twoChunkLen = rel + target + 2048;
            byte[] twoChunk = rng.NextBytes(twoChunkLen);
            FastCdcCandidateSynthesizer.PlaceMultiCandidateChunk(
                twoChunk.AsSpan(0, rel + 1),
                [(rel, CutCandidateKind.Natural)],
                profile,
                ref rng);
            FastCdcCandidateSynthesizer.PlaceMultiCandidateChunk(
                twoChunk.AsSpan(rel),
                [(min + 63, CutCandidateKind.Natural)],
                profile,
                ref rng);
            AssertMultiChunkMatchesReference(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                twoChunk,
                AllHashSuites,
                seed,
                $"scan002-two-chunk-nonaligned-start-min+{rel - min}");
        }

        // 2. Forced Maximum edge cases: no cut before Maximum, candidate at Maximum-1, candidate at Maximum.
        {
            byte[] noCut = FastCdcCandidateSynthesizer.BuildNoCutBuffer(max + 128, profile, ref rng);
            AssertSingleCutAndMultiChunk(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                noCut,
                seed,
                "scan002-forced-maximum-high-entropy");

            AssertSingleCutMatch(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                noCut.AsSpan(0, max - 1),
                seed,
                "scan002-length-max-minus-1");

            AssertSingleCutMatch(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                noCut.AsSpan(0, max),
                seed,
                "scan002-length-exact-max");

            byte[] cutAtMaxMinus1 = FastCdcCandidateSynthesizer.BuildSingleCutBuffer(
                max + 128,
                max - 1,
                profile,
                ref rng,
                CutCandidateKind.RelaxedOnly);
            AssertSingleCutAndMultiChunk(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                cutAtMaxMinus1,
                seed,
                "scan002-relaxed-candidate-at-max-minus-1");
        }

        // 3. Strict/relaxed mask switch at Target.
        {
            // Relaxed-only at Target - 1 (must NOT cut) + relaxed-only at Target + 3 (MUST cut).
            byte[] shadowBeforeTarget = FastCdcCandidateSynthesizer.BuildMultiCandidateBuffer(
                fullLen,
                [(target - 1, CutCandidateKind.RelaxedOnly), (target + 3, CutCandidateKind.RelaxedOnly)],
                profile,
                ref rng);
            AssertSingleCutAndMultiChunk(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                shadowBeforeTarget,
                seed,
                "scan002-target-switch-relaxed-shadow-at-target-minus-1");

            // Relaxed-only exactly at Target (must cut at Target).
            byte[] atTarget = FastCdcCandidateSynthesizer.BuildSingleCutBuffer(
                fullLen,
                target,
                profile,
                ref rng,
                CutCandidateKind.RelaxedOnly);
            AssertSingleCutAndMultiChunk(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                atTarget,
                seed,
                "scan002-target-switch-relaxed-only-at-target");

            // Strict-only at Target - 4 (must cut at Target - 4) + relaxed-only at Target (shadowed).
            byte[] strictBeforeTarget = FastCdcCandidateSynthesizer.BuildMultiCandidateBuffer(
                fullLen,
                [(target - 4, CutCandidateKind.StrictOnly), (target, CutCandidateKind.RelaxedOnly)],
                profile,
                ref rng);
            AssertSingleCutAndMultiChunk(
                candidate,
                new ScanCandidateContext(backendName),
                profile,
                strictBeforeTarget,
                seed,
                "scan002-target-switch-strict-before-relaxed-at-target");

            // For smaller profiles where 1-byte adjacent synthesis is fast, place relaxed-only at BOTH
            // Target - 1 AND Target (the sharpest possible 1-byte mask switch test).
            if (profile.Target <= 4096)
            {
                byte[] adjTarget = FastCdcCandidateSynthesizer.BuildAdjacentPairBuffer(
                    fullLen,
                    target - 1,
                    CutCandidateKind.RelaxedOnly,
                    target,
                    CutCandidateKind.RelaxedOnly,
                    profile,
                    ref rng);
                AssertSingleCutAndMultiChunk(
                    candidate,
                    new ScanCandidateContext(backendName),
                    profile,
                    adjTarget,
                    seed,
                    "scan002-target-switch-adjacent-relaxed-t-1-and-t");
            }
        }

        // 4. Lane/block edges, 63-byte warm-up interiors, and multi-candidate OR-reduced groups
        //    across every configured (k, B) pair.
        foreach (int b in bs)
        {
            // Cover both block grids anchored at Minimum and anchored at Minimum + 63.
            int[] blockOrigins = [min, min + 63];
            foreach (int origin in blockOrigins)
            {
                int blockStart = origin + b;
                if (blockStart + 70 >= max)
                {
                    continue;
                }

                // Exact lane/block edge (blockStart - 1, blockStart, blockStart + 1) and
                // inside/end of 63-byte warm-up (blockStart + 31, +62, +63, +64).
                int[] edgeOffsets =
                [
                    blockStart - 1,
                    blockStart,
                    blockStart + 1,
                    blockStart + 31,
                    blockStart + 62,
                    blockStart + 63,
                    blockStart + 64,
                ];

                foreach (int pos in edgeOffsets)
                {
                    if (pos < min + 3 || pos >= max)
                    {
                        continue;
                    }

                    byte[] edgeData = FastCdcCandidateSynthesizer.BuildSingleCutBuffer(fullLen, pos, profile, ref rng);
                    var ctx = new ScanCandidateContext(backendName, BlockSizeB: b);
                    AssertSingleCutAndMultiChunk(
                        candidate,
                        ctx,
                        profile,
                        edgeData,
                        seed,
                        $"scan002-block-edge-origin{origin}-B{b}-pos{pos}-relBlock{pos - blockStart}");
                }

                // Multiple candidates inside the SAME lane/block (only first may cut).
                if (blockStart + 20 < max)
                {
                    byte[] sameBlockMulti = FastCdcCandidateSynthesizer.BuildMultiCandidateBuffer(
                        fullLen,
                        [
                            (blockStart, CutCandidateKind.Natural),
                            (blockStart + 4, CutCandidateKind.Natural),
                            (blockStart + 11, CutCandidateKind.Natural),
                        ],
                        profile,
                        ref rng);
                    var ctx = new ScanCandidateContext(backendName, BlockSizeB: b);
                    AssertSingleCutAndMultiChunk(
                        candidate,
                        ctx,
                        profile,
                        sameBlockMulti,
                        seed,
                        $"scan002-same-block-multi-hit-origin{origin}-B{b}");
                }
            }

            foreach (int k in ks)
            {
                var ctx = new ScanCandidateContext(backendName, LanesK: k, BlockSizeB: b);

                // Multi-lane OR-reduced group: lane 0 hits LATE in its block, lane 1 hits EARLY in its block.
                // A buggy OR-reduction that picks the smallest within-block offset chooses lane 1 instead of lane 0!
                int lane0Late = min + 63 + b - 8;
                int lane1Early = min + 63 + b + 4;
                if (lane1Early < max && lane0Late > min + 3 && lane1Early - lane0Late >= 4)
                {
                    byte[] laneOrder = FastCdcCandidateSynthesizer.BuildMultiCandidateBuffer(
                        fullLen,
                        [
                            (lane0Late, CutCandidateKind.Natural),
                            (lane1Early, CutCandidateKind.Natural),
                        ],
                        profile,
                        ref rng);
                    AssertSingleCutAndMultiChunk(
                        candidate,
                        ctx,
                        profile,
                        laneOrder,
                        seed,
                        $"scan002-or-group-lane0-late-beats-lane1-early-k{k}-B{b}");
                }

                // Group spanning Target (strict/relaxed switch within one k*B group).
                long groupSpan = (long)k * b;
                if (groupSpan >= 128 && target + 16 < max)
                {
                    int groupStart = target - (b / 2);
                    if (groupStart >= min + 63 && groupStart + b < max)
                    {
                        byte[] strictRelaxedInGroup = FastCdcCandidateSynthesizer.BuildMultiCandidateBuffer(
                            fullLen,
                            [
                                (target - 1, CutCandidateKind.RelaxedOnly),
                                (target + 3, CutCandidateKind.RelaxedOnly),
                            ],
                            profile,
                            ref rng);
                        AssertSingleCutAndMultiChunk(
                            candidate,
                            ctx,
                            profile,
                            strictRelaxedInGroup,
                            seed,
                            $"scan002-or-group-target-switch-k{k}-B{b}");
                    }
                }

                // Multiple hits across k-1 lanes inside the same group.
                int lastLaneHit = min + 63 + (Math.Min(k, 4) - 1) * b + 16;
                if (lastLaneHit < max && b >= 64)
                {
                    var list = new List<(int Position, CutCandidateKind Kind)>();
                    for (int lane = 0; lane < Math.Min(k, 4); lane++)
                    {
                        int p = min + 63 + lane * b + (16 - lane * 4);
                        if (p >= min + 63 && p < max && (list.Count == 0 || p - list[^1].Position >= 4))
                        {
                            list.Add((p, CutCandidateKind.Natural));
                        }
                    }

                    if (list.Count >= 2)
                    {
                        byte[] multiLane = FastCdcCandidateSynthesizer.BuildMultiCandidateBuffer(
                            fullLen,
                            System.Runtime.InteropServices.CollectionsMarshal.AsSpan(list),
                            profile,
                            ref rng);
                        AssertSingleCutAndMultiChunk(
                            candidate,
                            ctx,
                            profile,
                            multiLane,
                            seed,
                            $"scan002-or-group-multi-lane-hits-k{k}-B{b}");
                    }
                }
            }
        }

        // 5. All-zero, 0xFF, short periods, and seeded random multi-chunk inputs across both hash suites.
        byte[] zeros = new byte[2 * max + 19];
        AssertMultiChunkMatchesReference(candidate, new ScanCandidateContext(backendName), profile, zeros, AllHashSuites, seed, "scan002-all-zero");

        byte[] ones = new byte[2 * max + 19];
        Array.Fill(ones, (byte)0xFF);
        AssertMultiChunkMatchesReference(candidate, new ScanCandidateContext(backendName), profile, ones, AllHashSuites, seed, "scan002-all-ff");

        foreach (int period in new[] { 1, 2, 3, 7, 16, 31, 32, 63, 64, 65, 128, 256 })
        {
            byte[] periodic = CreatePeriodicBuffer(max + target + 77, period);
            AssertMultiChunkMatchesReference(candidate, new ScanCandidateContext(backendName), profile, periodic, AllHashSuites, seed, $"scan002-periodic-p{period}");
        }

        for (int i = 0; i < randomInputs; i++)
        {
            int len = rng.NextInt(4) switch
            {
                0 => rng.NextInt(min + 128),
                1 => target - 128 + rng.NextInt(256),
                2 => max - 128 + rng.NextInt(256),
                _ => max + rng.NextInt(max * 2),
            };
            byte[] random = rng.NextBytes(len);
            AssertMultiChunkMatchesReference(candidate, new ScanCandidateContext(backendName), profile, random, AllHashSuites, seed, $"scan002-random-{i}-len{len}");
        }
    }

    /// <summary>
    /// Verifies <see cref="FastCdcAdvSimd"/> (<see cref="FastCdcAdvSimd.ScanRegion"/> and
    /// <see cref="FastCdcAdvSimd.ScanRegionParameterized"/> across <c>k in {4, 8}</c> and
    /// <c>B in {64, 256, 512, 1024, 4096}</c>) against the scalar reference when running on
    /// an ARM64 host supporting <c>AdvSimd.Arm64</c>. Returns <c>false</c> on non-ARM64 hosts.
    /// </summary>
    internal static bool VerifyAdvSimdBoundaryFinderIfSupported(
        FastCdcProfile profile,
        int seed = 20261227,
        int randomInputs = 12)
    {
        if (!AdvSimd.Arm64.IsSupported)
        {
            return false;
        }

        VerifyBoundaryFinder(
            (source, p) => FindCutWithAdvSimd(source, p, lanes: 0, blockSize: 0),
            "FastCdcAdvSimd.ScanRegion",
            profile,
            seed,
            laneCounts: [4, 8],
            blockSizes: [256, 512, 1024, 4096],
            randomInputs: randomInputs);

        foreach (int lanes in new[] { 4, 8 })
        {
            foreach (int blockSize in new[] { 64, 256, 512, 1024, 4096 })
            {
                if (blockSize >= profile.Maximum)
                {
                    continue;
                }

                int localLanes = lanes;
                int localBlockSize = blockSize;
                VerifyBoundaryFinder(
                    (source, p) => FindCutWithAdvSimd(source, p, localLanes, localBlockSize),
                    $"FastCdcAdvSimd.Parameterized(k={localLanes},B={localBlockSize})",
                    profile,
                    seed,
                    laneCounts: [localLanes],
                    blockSizes: [localBlockSize],
                    randomInputs: Math.Min(4, randomInputs));
            }
        }

        return true;
    }

    private static int FindCutWithAdvSimd(ReadOnlySpan<byte> source, FastCdcProfile profile, int lanes, int blockSize)
    {
        int remaining = Math.Min(source.Length, profile.Maximum);
        if (remaining <= profile.Minimum)
        {
            return remaining;
        }

        int center = Math.Min(profile.Target, remaining);
        int prefixEnd = Math.Min(remaining, profile.Minimum + FastCdcAdvSimd.WindowWarmupBytes);
        ulong hash = 0;

        for (int i = profile.Minimum; i < Math.Min(center, prefixEnd); i++)
        {
            hash = unchecked((hash << 1) + FastCdcGearTable.Get(source[i]));
            if ((hash & profile.StrictMask) == 0)
            {
                return i;
            }
        }

        if (center < prefixEnd)
        {
            for (int i = center; i < prefixEnd; i++)
            {
                hash = unchecked((hash << 1) + FastCdcGearTable.Get(source[i]));
                if ((hash & profile.RelaxedMask) == 0)
                {
                    return i;
                }
            }
        }

        int pos = prefixEnd;
        if (pos < center)
        {
            int hit = lanes == 0
                ? FastCdcAdvSimd.ScanRegion(source, pos, center, profile.StrictMask, ref hash)
                : FastCdcAdvSimd.ScanRegionParameterized(source, pos, center, profile.StrictMask, lanes, blockSize, ref hash);
            if (hit >= 0)
            {
                return hit;
            }

            pos = center;
        }

        if (pos < remaining)
        {
            int hit = lanes == 0
                ? FastCdcAdvSimd.ScanRegion(source, pos, remaining, profile.RelaxedMask, ref hash)
                : FastCdcAdvSimd.ScanRegionParameterized(source, pos, remaining, profile.RelaxedMask, lanes, blockSize, ref hash);
            if (hit >= 0)
            {
                return hit;
            }
        }

        return remaining;
    }

    /// <summary>
    /// Runs the complete SCAN-007 seekable parallel segment-cutting oracle suite:
    /// - split points inside [cut, cut + Minimum), at cut - 1 / cut / cut + 1, and just before forced Maximum;
    /// - all-zero and periodic inputs where speculative and true cuts never meet (exactness + bounded wasted work);
    /// - long convergence distances;
    /// - chunks straddling one or multiple segment edges (stitch-buffer path);
    /// - segment counts K = 1 / 2 / 4 / 8 with random split jitter;
    /// - ordered (Offset, Length, ChunkId) equality across both hash suites.
    /// </summary>
    internal static async Task VerifyParallelSegmentScannerAsync(
        ParallelSegmentScanner candidate,
        string backendName,
        FastCdcProfile profile,
        int seed = 20261227,
        int[]? segmentCounts = null,
        int randomJitterTrials = 6,
        bool checkWastedWorkBound = true,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(candidate);
        ArgumentException.ThrowIfNullOrWhiteSpace(backendName);

        int[] ks = segmentCounts ?? DefaultSegmentCounts;
        var rng = new XorShift64(unchecked((ulong)(uint)seed ^ 0x5CA2_0007_0137UL));
        var kernelProfile = ChunkingKernelProfile.FastCdcGear(profile);
        int min = profile.Minimum;
        int max = profile.Maximum;

        // 0. Empty & tiny inputs across K = 1/2/4/8.
        foreach (int len in new[] { 0, 1, 2, min - 1, min, min + 1 })
        {
            byte[] tiny = rng.NextBytes(len);
            foreach (int k in ks)
            {
                int[] splits = BuildEvenSplits(len, k);
                await AssertParallelMatchesReferenceAsync(
                    candidate,
                    new ScanCandidateContext(backendName, SegmentCountK: splits.Length + 1, SplitOffsets: splits),
                    tiny,
                    profile,
                    kernelProfile,
                    AllHashSuites,
                    splits,
                    seed,
                    $"scan007-tiny-len{len}-K{k}",
                    checkWastedWorkBound,
                    cancellationToken);
            }
        }

        // 1. Cut-relative splits: cut - 1, cut, cut + 1, and inside [cut, cut + Minimum).
        {
            int length = 3 * max + 1234;
            byte[] input = rng.NextBytes(length);
            ChunkKernelChunk[] baseCuts = ChunkingReference.Chunk(input, kernelProfile, HashSuiteIds.Blake3256V1);
            if (baseCuts.Length >= 2)
            {
                int cut = checked((int)baseCuts[0].Offset + baseCuts[0].Length);
                int[] cutRelativeDeltas =
                [
                    -1,
                    0,
                    1,
                    2,
                    Math.Min(63, min - 1),
                    min / 2,
                    min - 1,
                ];

                foreach (int delta in cutRelativeDeltas)
                {
                    int split = cut + delta;
                    if (split <= 0 || split >= length)
                    {
                        continue;
                    }

                    int[] splits = [split];
                    await AssertParallelMatchesReferenceAsync(
                        candidate,
                        new ScanCandidateContext(backendName, SegmentCountK: 2, SplitOffsets: splits),
                        input,
                        profile,
                        kernelProfile,
                        AllHashSuites,
                        splits,
                        seed,
                        $"scan007-split-cut{(delta >= 0 ? "+" : "")}{delta}",
                        checkWastedWorkBound,
                        cancellationToken);
                }

                // Multi-segment case hitting several cut-relative splits simultaneously.
                if (baseCuts.Length >= 4)
                {
                    int c0 = checked((int)baseCuts[0].Offset + baseCuts[0].Length);
                    int c1 = checked((int)baseCuts[1].Offset + baseCuts[1].Length);
                    int c2 = checked((int)baseCuts[2].Offset + baseCuts[2].Length);
                    int[] multiSplits = NormalizeSplits(length, [c0 - 1, c1, c2 + Math.Max(1, min / 3)]);
                    await AssertParallelMatchesReferenceAsync(
                        candidate,
                        new ScanCandidateContext(backendName, SegmentCountK: multiSplits.Length + 1, SplitOffsets: multiSplits),
                        input,
                        profile,
                        kernelProfile,
                        AllHashSuites,
                        multiSplits,
                        seed,
                        "scan007-multi-cut-relative-splits",
                        checkWastedWorkBound,
                        cancellationToken);
                }
            }
        }

        // 2. Splits just before a forced Maximum cut (plus exact forced Maximum).
        {
            byte[] forced = FastCdcCandidateSynthesizer.BuildNoCutBuffer(2 * max + 1024, profile, ref rng);
            foreach (int split in new[] { max - min - 1, max - 64, max - 1, max, max + 1 })
            {
                if (split <= 0 || split >= forced.Length)
                {
                    continue;
                }

                int[] splits = [split];
                await AssertParallelMatchesReferenceAsync(
                    candidate,
                    new ScanCandidateContext(backendName, SegmentCountK: 2, SplitOffsets: splits),
                    forced,
                    profile,
                    kernelProfile,
                    AllHashSuites,
                    splits,
                    seed,
                    $"scan007-forced-max-split-{split}",
                    checkWastedWorkBound,
                    cancellationToken);
            }
        }

        // 3. Adversarial all-zero and periodic inputs where speculative and true cuts never meet.
        {
            int advLength = 4 * max + 333;
            byte[] zeros = new byte[advLength];
            byte[] periodic = CreatePeriodicBuffer(advLength, 31);

            foreach (int k in ks)
            {
                int[] splits = BuildEvenSplits(advLength, k);
                await AssertParallelMatchesReferenceAsync(
                    candidate,
                    new ScanCandidateContext(backendName, SegmentCountK: splits.Length + 1, SplitOffsets: splits),
                    zeros,
                    profile,
                    kernelProfile,
                    AllHashSuites,
                    splits,
                    seed,
                    $"scan007-adversarial-all-zero-K{k}",
                    checkWastedWorkBound,
                    cancellationToken);

                await AssertParallelMatchesReferenceAsync(
                    candidate,
                    new ScanCandidateContext(backendName, SegmentCountK: splits.Length + 1, SplitOffsets: splits),
                    periodic,
                    profile,
                    kernelProfile,
                    AllHashSuites,
                    splits,
                    seed,
                    $"scan007-adversarial-periodic31-K{k}",
                    checkWastedWorkBound,
                    cancellationToken);
            }
        }

        // 4. Long convergence distance: long low-entropy region followed by random tail.
        {
            int prefixLen = 3 * max + 777;
            int tailLen = 2 * max + 555;
            byte[] longConv = new byte[prefixLen + tailLen];
            longConv.AsSpan(0, prefixLen).Fill(0x33);
            rng.Fill(longConv.AsSpan(prefixLen));

            // Split inside the first segment so speculative cuts stay out of phase through the entire
            // 3*Maximum low-entropy prefix and only converge inside the random tail.
            int[] splits = NormalizeSplits(longConv.Length, [min / 2, max + 17, 2 * max + 33, prefixLen + 11]);
            await AssertParallelMatchesReferenceAsync(
                candidate,
                new ScanCandidateContext(backendName, SegmentCountK: splits.Length + 1, SplitOffsets: splits),
                longConv,
                profile,
                kernelProfile,
                AllHashSuites,
                splits,
                seed,
                "scan007-long-convergence-distance",
                checkWastedWorkBound,
                cancellationToken);
        }

        // 5. Stitch-buffer path: chunks straddling a single segment edge AND multiple tiny segments.
        {
            byte[] stitch = FastCdcCandidateSynthesizer.BuildNoCutBuffer(max + 4096, profile, ref rng);
            // Chunk 0 spans [0, max), straddling 3 interior splits inside [min, max).
            int[] multiStraddleSplits = NormalizeSplits(stitch.Length, [min + 5, min + (max - min) / 3, max - 50]);
            await AssertParallelMatchesReferenceAsync(
                candidate,
                new ScanCandidateContext(backendName, SegmentCountK: multiStraddleSplits.Length + 1, SplitOffsets: multiStraddleSplits),
                stitch,
                profile,
                kernelProfile,
                AllHashSuites,
                multiStraddleSplits,
                seed,
                "scan007-stitch-multi-segment-straddle",
                checkWastedWorkBound,
                cancellationToken);

            // Very short middle segment (1 byte and 63 bytes) inside a single chunk.
            int mid = max / 2;
            int[] tinyMidSplits = NormalizeSplits(stitch.Length, [mid, mid + 1, mid + 64]);
            await AssertParallelMatchesReferenceAsync(
                candidate,
                new ScanCandidateContext(backendName, SegmentCountK: tinyMidSplits.Length + 1, SplitOffsets: tinyMidSplits),
                stitch,
                profile,
                kernelProfile,
                AllHashSuites,
                tinyMidSplits,
                seed,
                "scan007-stitch-tiny-interior-segments",
                checkWastedWorkBound,
                cancellationToken);
        }

        // 6. K = 1 / 2 / 4 / 8 with random split jitter across both hash suites.
        {
            int jitterLen = 5 * max + 193;
            byte[] random = rng.NextBytes(jitterLen);
            foreach (int k in ks)
            {
                for (int trial = 0; trial < randomJitterTrials; trial++)
                {
                    int[] splits = BuildJitteredSplits(jitterLen, k, ref rng);
                    await AssertParallelMatchesReferenceAsync(
                        candidate,
                        new ScanCandidateContext(backendName, SegmentCountK: splits.Length + 1, SplitOffsets: splits),
                        random,
                        profile,
                        kernelProfile,
                        AllHashSuites,
                        splits,
                        seed,
                        $"scan007-jitter-K{k}-trial{trial}",
                        checkWastedWorkBound,
                        cancellationToken);
                }
            }
        }
    }

    /// <summary>
    /// Verifies a <see cref="StreamScannerAsync"/> backend against P1-P6 across canonical schedules
    /// (MemoryStream, alternating tiny/large non-seekable, seeded random short reads, optional 1-byte
    /// reads, and non-zero initial stream position).
    /// </summary>
    internal static async Task VerifyStreamPropertiesP1ToP6Async(
        StreamScannerAsync scanner,
        string backendName,
        byte[] input,
        FastCdcProfile profile,
        HashSuiteId suite,
        int seed,
        string caseDescription,
        int[] randomSchedule,
        bool includeOneByteReads,
        bool includeNonZeroPosition)
    {
        ArgumentNullException.ThrowIfNull(scanner);
        ChunkKernelChunk[] reference = ChunkingReference.Chunk(input, ChunkingKernelProfile.FastCdcGear(profile), suite);

        using (var ms = new MemoryStream(input, writable: false))
        {
            await ScanStreamAndAssertAsync(scanner, backendName, input, profile, suite, reference, ms, seed, $"{caseDescription}/mem", schedule: null);
        }

        int[] altSchedule = [1, 131072, 3, 65536, 7];
        using (var alt = new OracleScheduledStream(input, altSchedule, seekable: false))
        {
            await ScanStreamAndAssertAsync(scanner, backendName, input, profile, suite, reference, alt, seed, $"{caseDescription}/alt", altSchedule);
        }

        using (var rand = new OracleScheduledStream(input, randomSchedule, seekable: false))
        {
            await ScanStreamAndAssertAsync(scanner, backendName, input, profile, suite, reference, rand, seed, $"{caseDescription}/rand", randomSchedule);
        }

        if (includeOneByteReads)
        {
            int[] oneByteSchedule = [1];
            using var oneByte = new OracleScheduledStream(input, oneByteSchedule, seekable: false);
            await ScanStreamAndAssertAsync(scanner, backendName, input, profile, suite, reference, oneByte, seed, $"{caseDescription}/1B", oneByteSchedule);
        }

        if (includeNonZeroPosition)
        {
            int prefixLen = 1 + (Math.Abs(seed) % 256);
            byte[] prefixed = new byte[prefixLen + input.Length];
            prefixed.AsSpan(0, prefixLen).Fill(0xC7);
            input.CopyTo(prefixed, prefixLen);
            using var ms = new MemoryStream(prefixed, writable: false) { Position = prefixLen };
            await ScanStreamAndAssertAsync(scanner, backendName, input, profile, suite, reference, ms, seed, $"{caseDescription}/offset{prefixLen}", schedule: null);
        }
    }

    /// <summary>
    /// Verifies P7 (strict ordering, non-concurrency, backpressure until ValueTask completes)
    /// and P8 (borrowed-memory stability while ValueTask is incomplete) using explicit async gating.
    /// </summary>
    internal static async Task VerifyStreamOrderingAndBorrowLifetimeAsync(
        StreamScannerAsync scanner,
        string backendName,
        byte[] input,
        FastCdcProfile profile,
        HashSuiteId suite,
        int seed = 20261227)
    {
        ArgumentNullException.ThrowIfNull(scanner);
        ChunkKernelChunk[] reference = ChunkingReference.Chunk(input, ChunkingKernelProfile.FastCdcGear(profile), suite);
        int[] schedule = [13, 4096, 65537, 1, 173];
        using var stream = new OracleScheduledStream(input, schedule, seekable: false);

        int activeCallbacks = 0;
        long nextIndex = 0;
        long nextOffset = 0;
        bool previousCompleted = true;
        using var rebuilt = new MemoryStream(input.Length);

        await scanner(
            stream,
            async (chunk, content, _) =>
            {
                if (!previousCompleted)
                {
                    throw CreateFailure(
                        new ScanCandidateContext(backendName),
                        "p7-backpressure",
                        seed,
                        schedule,
                        $"chunk[{chunk.Index}]",
                        input,
                        profile,
                        suite,
                        "Next callback started before previous returned ValueTask completed.",
                        $"previousCompleted=true before chunk {chunk.Index}",
                        "previousCompleted=false");
                }

                previousCompleted = false;
                if (Interlocked.Increment(ref activeCallbacks) != 1)
                {
                    throw CreateFailure(
                        new ScanCandidateContext(backendName),
                        "p7-non-concurrent",
                        seed,
                        schedule,
                        $"chunk[{chunk.Index}]",
                        input,
                        profile,
                        suite,
                        "Two callbacks executed concurrently.",
                        "activeCallbacks=1",
                        $"activeCallbacks={Volatile.Read(ref activeCallbacks)}");
                }

                byte[] snapshot = content.ToArray();
                try
                {
                    await Task.Yield();
                    await Task.Yield();

                    if (!content.Span.SequenceEqual(snapshot))
                    {
                        throw CreateFailure(
                            new ScanCandidateContext(backendName),
                            "p8-borrowed-memory",
                            seed,
                            schedule,
                            $"chunk[{chunk.Index}]",
                            input,
                            profile,
                            suite,
                            "Borrowed memory mutated while callback ValueTask was still incomplete.",
                            $"sha256={ComputeSha256Hex(snapshot)}",
                            $"sha256={ComputeSha256Hex(content.Span)}");
                    }

                    if (chunk.Index != nextIndex ||
                        chunk.Offset != nextOffset ||
                        chunk.Length != reference[nextIndex].Length ||
                        chunk.Id != reference[nextIndex].Id)
                    {
                        throw CreateFailure(
                            new ScanCandidateContext(backendName),
                            "p7-p8-chunk-mismatch",
                            seed,
                            schedule,
                            $"chunk[{chunk.Index}]",
                            input,
                            profile,
                            suite,
                            $"Chunk mismatch at index {nextIndex}.",
                            FormatChunk(reference[nextIndex], (int)nextIndex),
                            $"#{chunk.Index} @{chunk.Offset}+{chunk.Length} {chunk.Id}");
                    }

                    rebuilt.Write(content.Span);
                    nextOffset += chunk.Length;
                    nextIndex++;
                }
                finally
                {
                    previousCompleted = true;
                    Interlocked.Decrement(ref activeCallbacks);
                }
            },
            new ChunkScanOptions { HashSuite = suite },
            CancellationToken.None);

        if (nextIndex != reference.Length || nextOffset != input.LongLength || !input.AsSpan().SequenceEqual(rebuilt.GetBuffer().AsSpan(0, (int)rebuilt.Length)))
        {
            throw CreateFailure(
                new ScanCandidateContext(backendName),
                "p7-p8-final-reconstruct",
                seed,
                schedule,
                injectionPoint: null,
                input,
                profile,
                suite,
                "Final chunk count or reconstructed bytes did not match.",
                $"count={reference.Length}, bytes={input.LongLength}",
                $"count={nextIndex}, bytes={nextOffset}");
        }
    }

    /// <summary>
    /// Verifies the full P9 cancellation, fault injection, and stream ownership contract:
    /// before first read, after N source reads, during Nth handler, immediately after handler
    /// completes, source read exception, and handler exception.
    /// </summary>
    internal static async Task VerifyStreamCancellationAndFaultsAsync(
        StreamScannerAsync scanner,
        string backendName,
        byte[] input,
        FastCdcProfile profile,
        HashSuiteId suite,
        int seed = 20261227)
    {
        ArgumentNullException.ThrowIfNull(scanner);
        ChunkKernelChunk[] reference = ChunkingReference.Chunk(input, ChunkingKernelProfile.FastCdcGear(profile), suite);
        if (reference.Length < 3)
        {
            throw new ArgumentException("Input must produce at least 3 chunks for P9 fault testing.", nameof(input));
        }

        // 1. Cancelled before first read: zero reads, zero callbacks, not disposed.
        using (var cts = new CancellationTokenSource())
        {
            cts.Cancel();
            using var stream = new OracleScheduledStream(input, [64 * 1024], seekable: false);
            int calls = 0;
            try
            {
                await scanner(stream, (_, _, _) => { calls++; return ValueTask.CompletedTask; }, new ChunkScanOptions { HashSuite = suite }, cts.Token);
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-before-read", seed, [64 * 1024], "before-first-read", input, profile, suite, "Expected OperationCanceledException.", "OperationCanceledException", "completed");
            }
            catch (OperationCanceledException)
            {
            }

            if (calls != 0 || stream.ReadCalls != 0 || stream.Disposed)
            {
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-before-read", seed, [64 * 1024], "before-first-read", input, profile, suite, "Contract violated on pre-cancelled scan.", "calls=0 readCalls=0 disposed=false", $"calls={calls} readCalls={stream.ReadCalls} disposed={stream.Disposed}");
            }
        }

        // 2. Cancelled after N source reads.
        foreach (int cancelAfterRead in new[] { 1, 3, 6 })
        {
            using var cts = new CancellationTokenSource();
            int[] schedule = [32 * 1024];
            using var stream = new OracleScheduledStream(input, schedule, seekable: false, cancelOnRead: cancelAfterRead, cts: cts);
            bool cancelledObservedInHandler = false;
            try
            {
                await scanner(
                    stream,
                    (_, _, ct) =>
                    {
                        if (cancelledObservedInHandler)
                        {
                            throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-after-read", seed, schedule, $"read={cancelAfterRead}", input, profile, suite, "New callback started after cancellation was observed.", "no callback", "callback started");
                        }

                        if (ct.IsCancellationRequested)
                        {
                            cancelledObservedInHandler = true;
                        }

                        return ValueTask.CompletedTask;
                    },
                    new ChunkScanOptions { HashSuite = suite },
                    cts.Token);
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-after-read", seed, schedule, $"read={cancelAfterRead}", input, profile, suite, "Expected OperationCanceledException.", "OperationCanceledException", "completed");
            }
            catch (OperationCanceledException)
            {
            }

            if (stream.Disposed)
            {
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-after-read", seed, schedule, $"read={cancelAfterRead}", input, profile, suite, "Scanner disposed caller-owned stream.", "disposed=false", "disposed=true");
            }
        }

        // 3. Cancelled during Nth handler (running handler finishes; no subsequent callback starts).
        foreach (int cancelAtChunk in new[] { 0, 1 })
        {
            using var cts = new CancellationTokenSource();
            int[] schedule = [64 * 1024];
            using var stream = new OracleScheduledStream(input, schedule, seekable: false);
            int calls = 0;
            bool completedActiveHandler = false;
            try
            {
                await scanner(
                    stream,
                    async (_, _, _) =>
                    {
                        int current = calls++;
                        if (current == cancelAtChunk)
                        {
                            cts.Cancel();
                            await Task.Yield();
                            completedActiveHandler = true;
                        }
                    },
                    new ChunkScanOptions { HashSuite = suite },
                    cts.Token);
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-during-handler", seed, schedule, $"chunk={cancelAtChunk}", input, profile, suite, "Expected OperationCanceledException.", "OperationCanceledException", "completed");
            }
            catch (OperationCanceledException)
            {
            }

            if (!completedActiveHandler || calls != cancelAtChunk + 1 || stream.Disposed)
            {
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-during-handler", seed, schedule, $"chunk={cancelAtChunk}", input, profile, suite, "Cancellation preemption or post-cancel callback violation.", $"completed=true calls={cancelAtChunk + 1} disposed=false", $"completed={completedActiveHandler} calls={calls} disposed={stream.Disposed}");
            }
        }

        // 4. Cancelled immediately after Nth handler completes (synchronous ValueTask return).
        foreach (int cancelAfterChunk in new[] { 0, 1 })
        {
            using var cts = new CancellationTokenSource();
            int[] schedule = [64 * 1024];
            using var stream = new OracleScheduledStream(input, schedule, seekable: false);
            int calls = 0;
            try
            {
                await scanner(
                    stream,
                    (_, _, _) =>
                    {
                        int current = calls++;
                        if (current == cancelAfterChunk)
                        {
                            cts.Cancel();
                        }

                        return ValueTask.CompletedTask;
                    },
                    new ChunkScanOptions { HashSuite = suite },
                    cts.Token);
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-immediately-after-handler", seed, schedule, $"after-chunk={cancelAfterChunk}", input, profile, suite, "Expected OperationCanceledException.", "OperationCanceledException", "completed");
            }
            catch (OperationCanceledException)
            {
            }

            if (calls != cancelAfterChunk + 1 || stream.Disposed)
            {
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-cancel-immediately-after-handler", seed, schedule, $"after-chunk={cancelAfterChunk}", input, profile, suite, "Subsequent callback started after handler completion cancelled token.", $"calls={cancelAfterChunk + 1} disposed=false", $"calls={calls} disposed={stream.Disposed}");
            }
        }

        // 5. Source read exception propagates without disposing source.
        {
            var expected = new IOException("injected read failure");
            int[] schedule = [32 * 1024];
            using var stream = new OracleScheduledStream(input, schedule, seekable: false, failOnRead: 2, readException: expected);
            try
            {
                await scanner(stream, (_, _, _) => ValueTask.CompletedTask, new ChunkScanOptions { HashSuite = suite }, CancellationToken.None);
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-source-read-exception", seed, schedule, "read=2", input, profile, suite, "Expected injected IOException.", "IOException", "completed");
            }
            catch (IOException thrown) when (ReferenceEquals(thrown, expected))
            {
            }

            if (stream.Disposed)
            {
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-source-read-exception", seed, schedule, "read=2", input, profile, suite, "Scanner disposed caller-owned stream after read exception.", "disposed=false", "disposed=true");
            }
        }

        // 6. Handler exception propagates without starting further callbacks or disposing source.
        {
            var expected = new InvalidOperationException("injected handler failure");
            int[] schedule = [64 * 1024];
            using var stream = new OracleScheduledStream(input, schedule, seekable: false);
            int calls = 0;
            try
            {
                await scanner(
                    stream,
                    (chunk, _, _) =>
                    {
                        calls++;
                        if (chunk.Index == 1)
                        {
                            throw expected;
                        }

                        return ValueTask.CompletedTask;
                    },
                    new ChunkScanOptions { HashSuite = suite },
                    CancellationToken.None);
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-handler-exception", seed, schedule, "chunk=1", input, profile, suite, "Expected injected InvalidOperationException.", "InvalidOperationException", "completed");
            }
            catch (InvalidOperationException thrown) when (ReferenceEquals(thrown, expected))
            {
            }

            if (calls != 2 || stream.Disposed)
            {
                throw CreateFailure(new ScanCandidateContext(backendName), "p9-handler-exception", seed, schedule, "chunk=1", input, profile, suite, "Handler exception violated terminal or ownership contract.", "calls=2 disposed=false", $"calls={calls} disposed={stream.Disposed}");
            }
        }
    }

    /// <summary>
    /// Computes a non-gating chunk-length distribution summary for adversarial corpora (#137).
    /// </summary>
    internal static ChunkLengthDistribution ComputeDistribution(
        ChunkKernelChunk[] chunks,
        long inputLength,
        FastCdcProfile profile)
    {
        if (chunks.Length == 0)
        {
            return new ChunkLengthDistribution(0, 0, 0, 0, 0, 0, 0, 0, 0);
        }

        int[] lengths = new int[chunks.Length];
        double sum = 0;
        int forcedMax = 0;
        for (int i = 0; i < chunks.Length; i++)
        {
            int len = chunks[i].Length;
            lengths[i] = len;
            sum += len;
            if (len == profile.Maximum)
            {
                forcedMax++;
            }
        }

        Array.Sort(lengths);
        double mean = sum / lengths.Length;
        double varSum = 0;
        for (int i = 0; i < lengths.Length; i++)
        {
            double diff = lengths[i] - mean;
            varSum += diff * diff;
        }

        double stdDev = Math.Sqrt(varSum / lengths.Length);
        double cv = mean > 0 ? stdDev / mean : 0;
        int p95 = lengths[Math.Min(lengths.Length - 1, (int)Math.Ceiling(0.95 * lengths.Length) - 1)];
        int p99 = lengths[Math.Min(lengths.Length - 1, (int)Math.Ceiling(0.99 * lengths.Length) - 1)];
        double density = inputLength > 0 ? chunks.Length * (1024.0 * 1024.0) / inputLength : 0;

        return new ChunkLengthDistribution(
            ChunkCount: chunks.Length,
            MinLength: lengths[0],
            MeanLength: mean,
            CoefficientOfVariation: cv,
            P95Length: p95,
            P99Length: p99,
            MaxLength: lengths[^1],
            ForcedMaximumCount: forcedMax,
            BoundaryDensityPerMiB: density);
    }

    internal static byte[] CreatePeriodicBuffer(int length, int period)
    {
        byte[] data = new byte[length];
        for (int i = 0; i < data.Length; i++)
        {
            data[i] = (byte)(((i % period) * 17 + 3) & 0xFF);
        }

        return data;
    }

    internal static int[] BuildEvenSplits(int length, int segmentCount)
    {
        if (segmentCount <= 1 || length <= 1)
        {
            return [];
        }

        int actualSegments = Math.Min(segmentCount, length);
        int[] splits = new int[actualSegments - 1];
        for (int i = 1; i < actualSegments; i++)
        {
            splits[i - 1] = (int)((long)length * i / actualSegments);
        }

        return NormalizeSplits(length, splits);
    }

    internal static int[] BuildJitteredSplits(int length, int segmentCount, ref XorShift64 rng)
    {
        if (segmentCount <= 1 || length <= 1)
        {
            return [];
        }

        int actualSegments = Math.Min(segmentCount, length);
        int nominal = Math.Max(1, length / actualSegments);
        int maxJitter = Math.Max(1, nominal / 2);
        var splits = new int[actualSegments - 1];
        for (int i = 1; i < actualSegments; i++)
        {
            int center = (int)((long)length * i / actualSegments);
            int jitter = rng.NextInt(maxJitter * 2 + 1) - maxJitter;
            splits[i - 1] = Math.Clamp(center + jitter, 1, length - 1);
        }

        return NormalizeSplits(length, splits);
    }

    internal static int[] NormalizeSplits(int length, ReadOnlySpan<int> rawSplits)
    {
        if (length <= 1 || rawSplits.IsEmpty)
        {
            return [];
        }

        var list = new List<int>(rawSplits.Length);
        foreach (int s in rawSplits)
        {
            if (s > 0 && s < length)
            {
                list.Add(s);
            }
        }

        list.Sort();
        int write = 0;
        for (int i = 0; i < list.Count; i++)
        {
            if (write == 0 || list[i] != list[write - 1])
            {
                list[write++] = list[i];
            }
        }

        return write == 0 ? [] : [.. list.GetRange(0, write)];
    }

    private static void AssertSingleCutAndMultiChunk(
        FastCdcBoundaryFinder candidate,
        ScanCandidateContext ctx,
        FastCdcProfile profile,
        byte[] data,
        int seed,
        string caseDescription)
    {
        AssertSingleCutMatch(candidate, ctx, profile, data, seed, caseDescription);
        AssertMultiChunkMatchesReference(candidate, ctx, profile, data, AllHashSuites, seed, caseDescription);
    }

    private static void AssertSingleCutMatch(
        FastCdcBoundaryFinder candidate,
        ScanCandidateContext ctx,
        FastCdcProfile profile,
        ReadOnlySpan<byte> data,
        int seed,
        string caseDescription)
    {
        int expected = FastCdcScalar.FindCut(data, profile);
        int actual = candidate(data, profile);
        if (actual != expected)
        {
            throw CreateFailure(
                ctx,
                caseDescription,
                seed,
                schedule: null,
                injectionPoint: null,
                data,
                profile,
                HashSuiteIds.Blake3256V1,
                $"FindCut mismatch (expected={expected}, actual={actual}).",
                $"cut={expected}",
                $"cut={actual}");
        }
    }

    private static void AssertMultiChunkMatchesReference(
        FastCdcBoundaryFinder candidate,
        ScanCandidateContext ctx,
        FastCdcProfile profile,
        byte[] data,
        HashSuiteId[] suites,
        int seed,
        string caseDescription)
    {
        var kernelProfile = ChunkingKernelProfile.FastCdcGear(profile);
        foreach (HashSuiteId suite in suites)
        {
            ChunkKernelChunk[] expected = ChunkingReference.Chunk(data, kernelProfile, suite);
            var actual = new List<ChunkKernelChunk>(expected.Length);
            int offset = 0;
            while (offset < data.Length)
            {
                ReadOnlySpan<byte> remaining = data.AsSpan(offset);
                int length = candidate(remaining, profile);
                if (length <= 0 || length > remaining.Length || length > profile.Maximum)
                {
                    throw CreateFailure(
                        ctx,
                        caseDescription,
                        seed,
                        schedule: null,
                        injectionPoint: null,
                        data,
                        profile,
                        suite,
                        $"Candidate returned invalid chunk length {length} at offset {offset} (remaining={remaining.Length}, max={profile.Maximum}).",
                        FormatPreview(expected),
                        FormatPreview([.. actual]));
                }

                Hash256 id = HashSuiteHasher.Hash(suite, remaining[..length]);
                actual.Add(new ChunkKernelChunk(offset, length, new ChunkId(id)));
                offset = checked(offset + length);
            }

            AssertChunkSequencesEqual(expected, [.. actual], ctx, caseDescription, seed, schedule: null, data, profile, suite);
        }
    }

    private static async Task AssertParallelMatchesReferenceAsync(
        ParallelSegmentScanner candidate,
        ScanCandidateContext ctx,
        byte[] data,
        FastCdcProfile profile,
        ChunkingKernelProfile kernelProfile,
        HashSuiteId[] suites,
        int[] splitOffsets,
        int seed,
        string caseDescription,
        bool checkWastedWorkBound,
        CancellationToken cancellationToken)
    {
        foreach (HashSuiteId suite in suites)
        {
            ChunkKernelChunk[] expected = ChunkingReference.Chunk(data, kernelProfile, suite);
            ParallelScanOutput output = await candidate(data, profile, suite, (int[])splitOffsets.Clone(), cancellationToken);
            AssertChunkSequencesEqual(expected, output.Chunks, ctx, caseDescription, seed, schedule: null, data, profile, suite);

            if (checkWastedWorkBound)
            {
                long wasted = output.Telemetry.WastedSpeculativeBytes;
                int segmentCount = splitOffsets.Length + 1;
                long maxAllowedWasted = segmentCount <= 1
                    ? 0L
                    : checked(data.LongLength + (long)(segmentCount - 1) * profile.Maximum);

                if (wasted < 0 || wasted > maxAllowedWasted)
                {
                    throw CreateFailure(
                        ctx,
                        caseDescription,
                        seed,
                        schedule: null,
                        injectionPoint: null,
                        data,
                        profile,
                        suite,
                        $"WastedSpeculativeBytes out of bounds: {wasted} (allowed [0, {maxAllowedWasted}] for K={segmentCount}, len={data.Length}).",
                        $"wasted in [0, {maxAllowedWasted}]",
                        $"wasted={wasted}, bytesCopied={output.Telemetry.BytesCopied}");
                }
            }
        }
    }

    private static async Task ScanStreamAndAssertAsync(
        StreamScannerAsync scanner,
        string backendName,
        byte[] input,
        FastCdcProfile profile,
        HashSuiteId suite,
        ChunkKernelChunk[] reference,
        Stream stream,
        int seed,
        string caseDescription,
        int[]? schedule)
    {
        using var rebuilt = new MemoryStream(input.Length);
        var actual = new List<ChunkKernelChunk>(reference.Length);
        int index = 0;
        long nextOffset = 0;

        await scanner(
            stream,
            (chunk, content, _) =>
            {
                actual.Add(new ChunkKernelChunk(chunk.Offset, chunk.Length, chunk.Id));

                if (index >= reference.Length ||
                    chunk.Index != index ||
                    chunk.Offset != nextOffset ||
                    chunk.Offset != reference[index].Offset ||
                    chunk.Length != reference[index].Length ||
                    chunk.Id != reference[index].Id ||
                    chunk.Length != content.Length ||
                    chunk.Length <= 0 ||
                    chunk.Length > profile.Maximum ||
                    (chunk.Length < profile.Minimum && chunk.Offset + chunk.Length != input.LongLength))
                {
                    throw CreateFailure(
                        new ScanCandidateContext(backendName),
                        caseDescription,
                        seed,
                        schedule,
                        injectionPoint: null,
                        input,
                        profile,
                        suite,
                        $"Stream contract mismatch at chunk index {index}.",
                        FormatPreview(reference, Math.Max(0, index - 1)),
                        FormatPreview([.. actual], Math.Max(0, index - 1)));
                }

                ChunkId recomputed = new(HashSuiteHasher.Hash(suite, content.Span));
                if (chunk.Id != recomputed)
                {
                    throw CreateFailure(
                        new ScanCandidateContext(backendName),
                        caseDescription,
                        seed,
                        schedule,
                        injectionPoint: null,
                        input,
                        profile,
                        suite,
                        $"P4 hash mismatch at chunk index {index}.",
                        recomputed.ToString(),
                        chunk.Id.ToString());
                }

                rebuilt.Write(content.Span);
                nextOffset += chunk.Length;
                index++;
                return ValueTask.CompletedTask;
            },
            new ChunkScanOptions { HashSuite = suite },
            CancellationToken.None);

        if (index != reference.Length ||
            nextOffset != input.LongLength ||
            !input.AsSpan().SequenceEqual(rebuilt.GetBuffer().AsSpan(0, (int)rebuilt.Length)))
        {
            throw CreateFailure(
                new ScanCandidateContext(backendName),
                caseDescription,
                seed,
                schedule,
                injectionPoint: null,
                input,
                profile,
                suite,
                $"Final stream output mismatch (count={index}/{reference.Length}, bytes={nextOffset}/{input.LongLength}).",
                FormatPreview(reference),
                FormatPreview([.. actual]));
        }
    }

    private static void AssertChunkSequencesEqual(
        ChunkKernelChunk[] expected,
        ChunkKernelChunk[] actual,
        ScanCandidateContext ctx,
        string caseDescription,
        int seed,
        int[]? schedule,
        ReadOnlySpan<byte> data,
        FastCdcProfile profile,
        HashSuiteId suite)
    {
        int shared = Math.Min(expected.Length, actual.Length);
        for (int i = 0; i < shared; i++)
        {
            if (expected[i].Offset != actual[i].Offset ||
                expected[i].Length != actual[i].Length ||
                expected[i].Id != actual[i].Id)
            {
                throw CreateFailure(
                    ctx,
                    caseDescription,
                    seed,
                    schedule,
                    injectionPoint: null,
                    data,
                    profile,
                    suite,
                    $"First mismatch at chunk index {i}.",
                    FormatPreview(expected, Math.Max(0, i - 1)),
                    FormatPreview(actual, Math.Max(0, i - 1)));
            }
        }

        if (expected.Length != actual.Length)
        {
            throw CreateFailure(
                ctx,
                caseDescription,
                seed,
                schedule,
                injectionPoint: null,
                data,
                profile,
                suite,
                $"Chunk count mismatch (expected={expected.Length}, actual={actual.Length}).",
                FormatPreview(expected, Math.Max(0, shared - 1)),
                FormatPreview(actual, Math.Max(0, shared - 1)));
        }
    }

    private static ScannerOracleException CreateFailure(
        ScanCandidateContext ctx,
        string caseDescription,
        int? seed,
        int[]? schedule,
        string? injectionPoint,
        ReadOnlySpan<byte> data,
        FastCdcProfile profile,
        HashSuiteId suite,
        string detail,
        string expectedPreview,
        string actualPreview)
    {
        var report = new ScanFailureReport(
            BackendName: ctx.BackendName,
            CaseDescription: caseDescription,
            Seed: seed,
            LanesK: ctx.LanesK,
            BlockSizeB: ctx.BlockSizeB,
            SegmentCountK: ctx.SegmentCountK,
            SplitOffsets: ctx.SplitOffsets,
            ReadSchedule: schedule,
            InjectionPoint: injectionPoint,
            SourceLength: data.Length,
            SourceSha256: ComputeSha256Hex(data),
            ProfileId: profile.CandidateProfileId.Value,
            ProfileFingerprint: profile.ComputeFingerprint().ToString(),
            HashSuiteId: suite.Value,
            Architecture: RuntimeInformation.ProcessArchitecture.ToString(),
            Runtime: RuntimeInformation.FrameworkDescription,
            FailureDetail: detail,
            ExpectedPreview: expectedPreview,
            ActualPreview: actualPreview);
        return new ScannerOracleException(report);
    }

    private static string ComputeSha256Hex(ReadOnlySpan<byte> data) =>
        Convert.ToHexString(SHA256.HashData(data)).ToLowerInvariant();

    private static string FormatChunk(ChunkKernelChunk chunk, int index) =>
        $"#{index} @{chunk.Offset}+{chunk.Length} {chunk.Id}";

    private static string FormatPreview(ChunkKernelChunk[] chunks, int startIndex = 0, int maxCount = 5)
    {
        if (chunks.Length == 0)
        {
            return "[]";
        }

        int start = Math.Clamp(startIndex, 0, chunks.Length - 1);
        int end = Math.Min(chunks.Length, start + maxCount);
        var parts = new string[end - start];
        for (int i = start; i < end; i++)
        {
            parts[i - start] = FormatChunk(chunks[i], i);
        }

        return $"len={chunks.Length} [{string.Join(", ", parts)}{(end < chunks.Length ? ", ..." : string.Empty)}]";
    }

    internal sealed class OracleScheduledStream(
        byte[] data,
        int[] schedule,
        bool seekable,
        int cancelOnRead = -1,
        CancellationTokenSource? cts = null,
        int failOnRead = -1,
        Exception? readException = null) : Stream
    {
        private int _position;
        public int ReadCalls { get; private set; }
        public bool Disposed { get; private set; }

        public override bool CanRead => true;
        public override bool CanSeek => seekable;
        public override bool CanWrite => false;
        public override long Length => seekable ? data.Length : throw new NotSupportedException();
        public override long Position
        {
            get => seekable ? _position : throw new NotSupportedException();
            set => _position = seekable ? checked((int)value) : throw new NotSupportedException();
        }

        public override int Read(byte[] buffer, int offset, int count) =>
            ReadCore(buffer.AsSpan(offset, count));

        public override ValueTask<int> ReadAsync(
            Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            cancellationToken.ThrowIfCancellationRequested();
            return ValueTask.FromResult(ReadCore(buffer.Span));
        }

        private int ReadCore(Span<byte> destination)
        {
            ReadCalls++;
            if (failOnRead > 0 && ReadCalls == failOnRead)
            {
                throw readException!;
            }

            if (cancelOnRead > 0 && ReadCalls == cancelOnRead)
            {
                cts!.Cancel();
            }

            if (destination.IsEmpty || _position == data.Length)
            {
                return 0;
            }

            int budget = schedule[(ReadCalls - 1) % schedule.Length];
            int count = Math.Min(Math.Min(budget, destination.Length), data.Length - _position);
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
