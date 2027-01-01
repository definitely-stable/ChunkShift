using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.X86;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using ChunkShift;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Primitives;

namespace Core011Hash001;

internal static class HashProbeProgram
{
#if BACKEND_MANAGED
    private const string BackendName = "blake3-managed-3.1.0";
#elif BACKEND_NATIVE
    private const string BackendName = "blake3-native-3.1.0";
#else
#error Expected BACKEND_MANAGED or BACKEND_NATIVE
#endif

    private const ulong DataSeed = 0xF08_5CA2_2026UL;
    private const int Bytes64MiB = 64 * 1024 * 1024;
    private const int Bytes16MiB = 16 * 1024 * 1024;

    private static readonly int[] RawSizes =
    [
        16 * 1024,
        32 * 1024,
        64 * 1024,
        96 * 1024,
        128 * 1024,
        192 * 1024,
        256 * 1024,
        1024 * 1024,
        16 * 1024 * 1024,
    ];

    public static async Task<int> Main(string[] args)
    {
        string mode = GetArg(args, "--mode") ?? "verify";
        return mode switch
        {
            "verify" => await RunVerifyAsync(GetArg(args, "--fixtures") ?? FindFixturesDir()),
            "cold" => RunCold(),
            "raw" => RunRaw(
                double.Parse(GetArg(args, "--seconds") ?? "0.6", CultureInfo.InvariantCulture),
                double.Parse(GetArg(args, "--warmup") ?? "0.2", CultureInfo.InvariantCulture),
                GetArg(args, "--lane")),
            "e2e" => await RunEndToEndAsync(
                GetArg(args, "--scenario") ?? "all",
                GetArg(args, "--temp-file")),
            _ => throw new ArgumentException($"Unknown --mode '{mode}'."),
        };
    }

    private static async Task<int> RunVerifyAsync(string fixturesDir)
    {
        int officialCount = 0;
        int scaleCount = 0;
        int splitPolicyChecks = 0;

        foreach ((int length, string expected) in ProbeVectors.Blake3AllVectors)
        {
            byte[] input = ProbeVectors.CreateInput(length);
            string actual = HashSuiteHasher.Hash(HashSuiteIds.Blake3256V1, input).ToHexLower();
            if (!string.Equals(actual, expected, StringComparison.Ordinal))
            {
                throw new InvalidOperationException(
                    $"[{BackendName}] One-shot vector mismatch at length {length}: actual={actual} expected={expected}");
            }

            if (length <= 102400 && length != 65536)
            {
                officialCount++;
            }
            else
            {
                scaleCount++;
            }

            foreach (SplitPolicy policy in BuildSplitPolicies())
            {
                using var inc = HashSuiteIncrementalHasher.Create(HashSuiteIds.Blake3256V1);
                int offset = 0;
                foreach (int seg in policy.Segments(length))
                {
                    if (policy.InsertEmpty && offset > 0)
                    {
                        inc.Append(ReadOnlySpan<byte>.Empty);
                    }

                    inc.Append(input.AsSpan(offset, seg));
                    offset += seg;
                }

                string incActual = inc.FinalizeHash().ToHexLower();
                if (!string.Equals(incActual, expected, StringComparison.Ordinal))
                {
                    throw new InvalidOperationException(
                        $"[{BackendName}] Incremental vector mismatch at length {length}, policy {policy.Name}: actual={incActual} expected={expected}");
                }

                splitPolicyChecks++;
            }

#if HAS_BLAKE3_MANAGED
            int prevDop = Blake3.Managed.Hasher.MaxDegreeOfParallelism;
            try
            {
                Blake3.Managed.Hasher.MaxDegreeOfParallelism = 1;
                string m1 = Convert.ToHexString(Blake3.Managed.Hasher.Hash(input).AsSpan()).ToLowerInvariant();
                if (!string.Equals(m1, expected, StringComparison.Ordinal))
                {
                    throw new InvalidOperationException($"[blake3-managed-1.13.0-1t] mismatch at {length}: {m1} != {expected}");
                }

                Blake3.Managed.Hasher.MaxDegreeOfParallelism = -1;
                string mMt = Convert.ToHexString(Blake3.Managed.Hasher.Hash(input).AsSpan()).ToLowerInvariant();
                if (!string.Equals(mMt, expected, StringComparison.Ordinal))
                {
                    throw new InvalidOperationException($"[blake3-managed-1.13.0-mt] mismatch at {length}: {mMt} != {expected}");
                }
            }
            finally
            {
                Blake3.Managed.Hasher.MaxDegreeOfParallelism = prevDop;
            }
#endif
        }

        // Verify all CSM v1 fixtures against vectors.json
        string vectorsPath = Path.Combine(fixturesDir, "vectors.json");
        using JsonDocument doc = JsonDocument.Parse(await File.ReadAllBytesAsync(vectorsPath));
        JsonElement vectors = doc.RootElement.GetProperty("vectors");
        int csmCount = 0;
        int csmBlake3Count = 0;

        foreach (JsonProperty prop in vectors.EnumerateObject())
        {
            string name = prop.Name;
            JsonElement vec = prop.Value;
            JsonElement expect = vec.GetProperty("expect");
            string outcome = expect.GetProperty("outcome").GetString()!;
            byte[] bytes = await File.ReadAllBytesAsync(Path.Combine(fixturesDir, name));

            if (name.Contains("blake3", StringComparison.Ordinal))
            {
                csmBlake3Count++;
            }

            try
            {
                ManifestVerificationResult result = await ChunkManifest.VerifyManifestAsync(
                    new MemoryStream(bytes, writable: false));

                if (outcome is "reject" or "unsupported")
                {
                    throw new InvalidOperationException($"[{BackendName}] Fixture {name} expected {outcome}, got valid/integrity.");
                }

                ManifestVerificationFailure expectedFailures = ParseFailures(expect.GetProperty("failures"));
                if (result.Failures != expectedFailures || result.IsValid != (outcome == "valid"))
                {
                    throw new InvalidOperationException(
                        $"[{BackendName}] Fixture {name} failure mismatch: actual={result.Failures} expected={expectedFailures}");
                }

                if (outcome == "valid")
                {
                    string expectedMid = vec.GetProperty("manifestId").GetString()!;
                    string expectedFd = vec.GetProperty("fileDigest").GetString()!;
                    if (!string.Equals(result.Manifest.ManifestId.ToString(), expectedMid, StringComparison.Ordinal) ||
                        !string.Equals(result.Manifest.FileDigest.ToHexLower(), expectedFd, StringComparison.Ordinal))
                    {
                        throw new InvalidOperationException(
                            $"[{BackendName}] Fixture {name} identity mismatch.");
                    }
                }
            }
            catch (InvalidDataException) when (outcome == "reject")
            {
            }
            catch (NotSupportedException) when (outcome == "unsupported")
            {
            }

            csmCount++;
        }

        // Verify end-to-end ChunkManifest.CreateAsync outputs on canonical synthetic inputs
        var manifestChecks = new JsonArray();
        foreach (int size in new[] { 0, 1024, 65536, 1024 * 1024, Bytes16MiB })
        {
            byte[] data = new byte[size];
            ProbeVectors.FillSplitMix64(data, DataSeed ^ (ulong)size);
            using var src = new MemoryStream(data, writable: false);
            using var dst = new MemoryStream();
            ManifestInfo info = await ChunkManifest.CreateAsync(
                src,
                dst,
                new ManifestCreationOptions { HashSuite = HashSuiteIds.Blake3256V1, IncludeBlockIndex = true });
            string csmSha256 = Convert.ToHexString(SHA256.HashData(dst.GetBuffer().AsSpan(0, (int)dst.Length))).ToLowerInvariant();
            manifestChecks.Add((JsonNode)new JsonObject
            {
                ["size"] = size,
                ["chunkCount"] = info.ChunkCount,
                ["manifestId"] = info.ManifestId.ToString(),
                ["fileDigest"] = info.FileDigest.ToHexLower(),
                ["physicalLength"] = dst.Length,
                ["csmSha256"] = csmSha256,
            });
        }

        var output = new JsonObject
        {
            ["kind"] = "verify",
            ["backend"] = BackendName,
            ["framework"] = RuntimeInformation.FrameworkDescription,
            ["arch"] = RuntimeInformation.ProcessArchitecture.ToString(),
            ["avx2"] = Avx2.IsSupported,
            ["avx512f"] = Avx512F.IsSupported,
            ["officialVectors"] = officialCount,
            ["scaleVectors"] = scaleCount,
            ["incrementalSplitChecks"] = splitPolicyChecks,
            ["csmFixturesVerified"] = csmCount,
            ["csmBlake3Fixtures"] = csmBlake3Count,
#if HAS_BLAKE3_MANAGED
            ["blake3ManagedVectorsVerified"] = ProbeVectors.Blake3AllVectors.Length,
#endif
            ["manifestChecks"] = manifestChecks,
            ["status"] = "PASS",
        };
        Console.WriteLine(output.ToJsonString());
        return 0;
    }

    private static int RunCold()
    {
        byte[] data = new byte[65536];
        for (int i = 0; i < data.Length; i++)
        {
            data[i] = (byte)(i % 251);
        }

        long t0 = Stopwatch.GetTimestamp();
        Hash256 digest = HashSuiteHasher.Hash(HashSuiteIds.Blake3256V1, data);
        long t1 = Stopwatch.GetTimestamp();

        double firstCallMs = (t1 - t0) * 1000.0 / Stopwatch.Frequency;
        var output = new JsonObject
        {
            ["kind"] = "cold",
            ["backend"] = BackendName,
            ["framework"] = RuntimeInformation.FrameworkDescription,
            ["firstCallMs"] = Math.Round(firstCallMs, 4),
            ["digest"] = digest.ToHexLower(),
        };
        Console.WriteLine(output.ToJsonString());
        return 0;
    }

    private static int RunRaw(double seconds, double warmupSeconds, string? onlyLane)
    {
        byte[] maxData = new byte[RawSizes[^1]];
        ProbeVectors.FillSplitMix64(maxData, DataSeed);

        var lanes = new List<(string Name, Func<byte[], Hash256> HashFn)>
        {
            (BackendName, static buf => HashSuiteHasher.Hash(HashSuiteIds.Blake3256V1, buf)),
        };

#if BACKEND_MANAGED
        lanes.Add(("sha256-bcl", static buf => HashSuiteHasher.Hash(HashSuiteIds.Sha256V1, buf)));
#endif
#if HAS_BLAKE3_MANAGED
        lanes.Add(("blake3-managed-1.13.0-1t", static buf =>
        {
            Blake3.Managed.Hasher.MaxDegreeOfParallelism = 1;
            var h = Blake3.Managed.Hasher.Hash(buf);
            return Hash256.FromBytes(h.AsSpan());
        }));
        lanes.Add(("blake3-managed-1.13.0-mt", static buf =>
        {
            Blake3.Managed.Hasher.MaxDegreeOfParallelism = -1;
            var h = Blake3.Managed.Hasher.Hash(buf);
            return Hash256.FromBytes(h.AsSpan());
        }));
#endif

        foreach ((string laneName, Func<byte[], Hash256> hashFn) in lanes)
        {
            if (onlyLane is not null && !string.Equals(laneName, onlyLane, StringComparison.Ordinal))
            {
                continue;
            }

            foreach (int size in RawSizes)
            {
                byte[] buf = new byte[size];
                Buffer.BlockCopy(maxData, 0, buf, 0, size);

                // Warmup + golden digest
                Hash256 expected = hashFn(buf);
                var warmupClock = Stopwatch.StartNew();
                int warmCalls = 0;
                while (warmCalls < 8 || warmupClock.Elapsed.TotalSeconds < warmupSeconds)
                {
                    Hash256 check = hashFn(buf);
                    if (check != expected)
                    {
                        throw new InvalidOperationException($"Digest drift in {laneName} size={size}.");
                    }

                    warmCalls++;
                }

                // Force clean GC state before allocation accounting
                long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
                TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
                long passes = 0;
                var clock = Stopwatch.StartNew();
                do
                {
                    Hash256 check = hashFn(buf);
                    if (check != expected)
                    {
                        throw new InvalidOperationException($"Digest drift in {laneName} size={size}.");
                    }

                    passes++;
                }
                while (clock.Elapsed.TotalSeconds < seconds);

                double wallSec = clock.Elapsed.TotalSeconds;
                TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
                long allocAfter = GC.GetTotalAllocatedBytes(precise: true);

                double cpuSec = (cpuAfter - cpuBefore).TotalSeconds;
                double totalBytes = passes * (double)size;
                double gbpsWall = (totalBytes / 1e9) / wallSec;
                double gbpsCpu = cpuSec > 0 ? (totalBytes / 1e9) / cpuSec : 0.0;
                double effCores = wallSec > 0 ? cpuSec / wallSec : 0.0;
                double allocPerCall = (allocAfter - allocBefore) / (double)passes;

                var row = new JsonObject
                {
                    ["kind"] = "raw",
                    ["backend"] = BackendName,
                    ["lane"] = laneName,
                    ["size"] = size,
                    ["passes"] = passes,
                    ["wallSec"] = Math.Round(wallSec, 6),
                    ["cpuSec"] = Math.Round(cpuSec, 6),
                    ["effectiveCores"] = Math.Round(effCores, 3),
                    ["gbpsWall"] = Math.Round(gbpsWall, 4),
                    ["gbpsCpu"] = Math.Round(gbpsCpu, 4),
                    ["allocBytesPerCall"] = Math.Round(allocPerCall, 2),
                    ["digest"] = expected.ToHexLower(),
                };
                Console.WriteLine(row.ToJsonString());
            }
        }

        return 0;
    }

    private static async Task<int> RunEndToEndAsync(string scenario, string? tempFilePath)
    {
        byte[] data64 = new byte[Bytes64MiB];
        ProbeVectors.FillSplitMix64(data64, DataSeed);

        byte[] data16 = new byte[Bytes16MiB];
        Buffer.BlockCopy(data64, 0, data16, 0, Bytes16MiB);

        string[] scenarios = scenario == "all"
            ?
            [
                "amdahl-16m",
                "manifest-mem-64m-stable64k",
                "manifest-file-64m-stable64k",
                "manifest-mem-64m-small16k",
                "manifest-mem-64m-large256k",
                "manifest-multifile-4x16m-conc1",
                "manifest-multifile-4x16m-conc2",
                "manifest-multifile-4x16m-conc4",
                "scanner-mem-64m-stable64k",
            ]
            : [scenario];

        string? createdTemp = null;
        try
        {
            foreach (string s in scenarios)
            {
                if (s == "amdahl-16m")
                {
                    EmitAmdahl16M(data16);
                    continue;
                }

                if (s == "manifest-file-64m-stable64k")
                {
                    string filePath = tempFilePath ?? (createdTemp = Path.GetTempFileName());
                    if (!File.Exists(filePath) || new FileInfo(filePath).Length != data64.Length)
                    {
                        await File.WriteAllBytesAsync(filePath, data64);
                    }

                    // Warm page cache before measuring
                    await WarmFileCacheAsync(filePath);
                    await EmitManifestFileAsync(s, filePath, data64.Length, HashSuiteIds.Blake3256V1);
#if BACKEND_MANAGED
                    await EmitManifestFileAsync("manifest-file-64m-stable64k-sha256", filePath, data64.Length, HashSuiteIds.Sha256V1);
#endif
                    continue;
                }

                switch (s)
                {
                    case "manifest-mem-64m-stable64k":
                        await EmitManifestMemAsync(s, data64, null, HashSuiteIds.Blake3256V1);
#if BACKEND_MANAGED
                        await EmitManifestMemAsync("manifest-mem-64m-stable64k-sha256", data64, null, HashSuiteIds.Sha256V1);
#endif
                        break;

                    case "manifest-mem-64m-small16k":
                        await EmitManifestMemAsync(s, data64, new FastCdcProfile(4096, 16384, 65536), HashSuiteIds.Blake3256V1);
                        break;

                    case "manifest-mem-64m-large256k":
                        await EmitManifestMemAsync(s, data64, new FastCdcProfile(65536, 262144, 1048576), HashSuiteIds.Blake3256V1);
                        break;

                    case "manifest-multifile-4x16m-conc1":
                        await EmitMultiFileAsync(s, data64, 4, Bytes16MiB, concurrency: 1);
                        break;

                    case "manifest-multifile-4x16m-conc2":
                        await EmitMultiFileAsync(s, data64, 4, Bytes16MiB, concurrency: 2);
                        break;

                    case "manifest-multifile-4x16m-conc4":
                        await EmitMultiFileAsync(s, data64, 4, Bytes16MiB, concurrency: 4);
                        break;

                    case "scanner-mem-64m-stable64k":
                        await EmitScannerMemAsync(s, data64, HashSuiteIds.Blake3256V1);
#if BACKEND_MANAGED
                        await EmitScannerMemAsync("scanner-mem-64m-stable64k-sha256", data64, HashSuiteIds.Sha256V1);
#endif
#if HAS_BLAKE3_MANAGED
                        EmitCutPlusBlake3Managed("scanner-mem-64m-blake3managed-1t", data64, maxDop: 1);
                        EmitCutPlusBlake3Managed("scanner-mem-64m-blake3managed-mt", data64, maxDop: -1);
#endif
                        break;

                    default:
                        throw new ArgumentException($"Unknown scenario '{s}'.");
                }
            }
        }
        finally
        {
            if (createdTemp is not null && File.Exists(createdTemp))
            {
                File.Delete(createdTemp);
            }
        }

        return 0;
    }

    private static void EmitAmdahl16M(byte[] data)
    {
        FastCdcProfile profile = FastCdcProfile.CreateStable64K();
        var kernelProfile = ChunkingKernelProfile.FastCdcGear(profile);

        // Compute exact cut list once (warm)
        List<int> cuts = [];
        ScanBoundaries(data, kernelProfile, cuts);

        // Warmup each component
        _ = ScanBoundaries(data, kernelProfile, null);
        _ = HashCutList(data, cuts, HashSuiteIds.Blake3256V1);
        _ = HashCutList(data, cuts, HashSuiteIds.Sha256V1);
        _ = ScanKernelSync(data, kernelProfile, HashSuiteIds.Blake3256V1);
        _ = ScanKernelSync(data, kernelProfile, HashSuiteIds.Sha256V1);
        _ = CreateManifestSync(data, HashSuiteIds.Blake3256V1);
        _ = CreateManifestSync(data, HashSuiteIds.Sha256V1);

        var components = new (string Name, Func<long> Action)[]
        {
            ("boundary", () => ScanBoundaries(data, kernelProfile, null)),
            ("hash-blake3", () => HashCutList(data, cuts, HashSuiteIds.Blake3256V1)),
            ("hash-sha256", () => HashCutList(data, cuts, HashSuiteIds.Sha256V1)),
            ("stream-blake3", () => ScanKernelSync(data, kernelProfile, HashSuiteIds.Blake3256V1)),
            ("stream-sha256", () => ScanKernelSync(data, kernelProfile, HashSuiteIds.Sha256V1)),
            ("manifest-blake3", () => CreateManifestSync(data, HashSuiteIds.Blake3256V1)),
            ("manifest-sha256", () => CreateManifestSync(data, HashSuiteIds.Sha256V1)),
        };

        var results = new JsonObject();
        foreach ((string name, Func<long> action) in components)
        {
            long passes = 0;
            var sw = Stopwatch.StartNew();
            do
            {
                _ = action();
                passes++;
            }
            while (sw.Elapsed.TotalSeconds < 0.6);

            double nsPerByte = sw.Elapsed.TotalSeconds * 1e9 / (passes * (double)data.Length);
            results[name] = Math.Round(nsPerByte, 4);
        }

        Console.WriteLine(new JsonObject
        {
            ["kind"] = "amdahl",
            ["backend"] = BackendName,
            ["size"] = data.Length,
            ["chunkCount"] = cuts.Count,
            ["nsPerByte"] = results,
        }.ToJsonString());
    }

    private static async Task EmitManifestMemAsync(string scenario, byte[] data, FastCdcProfile? customProfile, HashSuiteId suite)
    {
        if (customProfile is not null)
        {
            var kp = ChunkingKernelProfile.FastCdcGear(customProfile.Value);
            await MeasureKernelOnlyManifestShapeAsync(scenario, data, kp, suite);
            return;
        }

        // Warmup once
        using (var warmDst = new MemoryStream(capacity: 64 * 1024))
        {
            _ = await ChunkManifest.CreateAsync(
                new MemoryStream(data, writable: false),
                warmDst,
                new ManifestCreationOptions { HashSuite = suite, IncludeBlockIndex = true });
        }

        using var dst = new MemoryStream(capacity: 64 * 1024);
        ManifestInfo firstInfo = default!;
        string firstCsmSha = string.Empty;
        long passes = 0;
        long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        var sw = Stopwatch.StartNew();
        do
        {
            dst.SetLength(0);
            ManifestInfo info = await ChunkManifest.CreateAsync(
                new MemoryStream(data, writable: false),
                dst,
                new ManifestCreationOptions { HashSuite = suite, IncludeBlockIndex = true });
            string csmSha = Convert.ToHexString(SHA256.HashData(dst.GetBuffer().AsSpan(0, (int)dst.Length))).ToLowerInvariant();
            if (passes == 0)
            {
                firstInfo = info;
                firstCsmSha = csmSha;
            }
            else if (info.ManifestId != firstInfo.ManifestId || csmSha != firstCsmSha)
            {
                throw new InvalidOperationException($"Manifest drift in {scenario}.");
            }

            passes++;
        }
        while (passes < 4 || sw.Elapsed.TotalSeconds < 0.5);
        sw.Stop();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: true);

        PrintE2ERow(scenario, data.Length, sw.Elapsed.TotalMilliseconds / passes, (cpuAfter - cpuBefore).TotalMilliseconds / passes, (allocAfter - allocBefore) / passes, firstInfo.ChunkCount, firstInfo.ManifestId.ToString(), firstInfo.FileDigest.ToHexLower(), firstCsmSha);
    }

    private static async Task MeasureKernelOnlyManifestShapeAsync(string scenario, byte[] data, ChunkingKernelProfile kp, HashSuiteId suite)
    {
        // Note: public ChunkManifest.CreateAsync only accepts registered profiles; for small/large
        // chunk sensitivity we run the exact ChunkingKernel.ScanAsync + CsmEncoderSession pipeline.
        ProfileFingerprint fp = kp.FastCdc.ComputeFingerprint();
        ChunkingProfileId pid = kp.FastCdc.CandidateProfileId;

        using (var warmDst = new MemoryStream(capacity: 128 * 1024))
        using (var warmEnc = await ChunkShift.Manifest.CsmEncoderSession.CreateAsync(warmDst, suite, pid, fp, includeBlockIndex: true, CancellationToken.None))
        {
            await ChunkingKernel.ScanAsync(new MemoryStream(data, writable: false), kp, suite, (c, _, ct) => warmEnc.AppendAsync(c.Id, checked((uint)c.Length), ct));
            _ = await warmEnc.CompleteAsync(CancellationToken.None);
        }

        using var dst = new MemoryStream(capacity: 128 * 1024);
        ChunkShift.Manifest.CsmWriteResult firstResult = default!;
        string firstCsmSha = string.Empty;
        long passes = 0;
        long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        var sw = Stopwatch.StartNew();
        do
        {
            dst.SetLength(0);
            ChunkShift.Manifest.CsmWriteResult writeResult;
            using (var enc = await ChunkShift.Manifest.CsmEncoderSession.CreateAsync(dst, suite, pid, fp, includeBlockIndex: true, CancellationToken.None))
            {
                await ChunkingKernel.ScanAsync(new MemoryStream(data, writable: false), kp, suite, (c, _, ct) => enc.AppendAsync(c.Id, checked((uint)c.Length), ct));
                writeResult = await enc.CompleteAsync(CancellationToken.None);
            }

            string csmSha = Convert.ToHexString(SHA256.HashData(dst.GetBuffer().AsSpan(0, (int)dst.Length))).ToLowerInvariant();
            if (passes == 0)
            {
                firstResult = writeResult;
                firstCsmSha = csmSha;
            }
            else if (writeResult.ManifestId != firstResult.ManifestId || csmSha != firstCsmSha)
            {
                throw new InvalidOperationException($"Manifest drift in {scenario}.");
            }

            passes++;
        }
        while (passes < 4 || sw.Elapsed.TotalSeconds < 0.5);
        sw.Stop();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: true);
        PrintE2ERow(scenario, data.Length, sw.Elapsed.TotalMilliseconds / passes, (cpuAfter - cpuBefore).TotalMilliseconds / passes, (allocAfter - allocBefore) / passes, checked((long)firstResult.ChunkCount), firstResult.ManifestId.ToString(), firstResult.FileDigest.ToHexLower(), firstCsmSha);
    }

    private static async Task EmitManifestFileAsync(string scenario, string path, int length, HashSuiteId suite)
    {
        var opts = new FileStreamOptions { Mode = FileMode.Open, Access = FileAccess.Read, Share = FileShare.Read, BufferSize = 0, Options = FileOptions.SequentialScan | FileOptions.Asynchronous };
        using (var warmSrc = new FileStream(path, opts))
        using (var warmDst = new MemoryStream(capacity: 64 * 1024))
        {
            _ = await ChunkManifest.CreateAsync(warmSrc, warmDst, new ManifestCreationOptions { HashSuite = suite, IncludeBlockIndex = true });
        }

        using var dst = new MemoryStream(capacity: 64 * 1024);
        ManifestInfo firstInfo = default!;
        string firstCsmSha = string.Empty;
        long passes = 0;
        long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        var sw = Stopwatch.StartNew();
        do
        {
            dst.SetLength(0);
            using var src = new FileStream(path, opts);
            ManifestInfo info = await ChunkManifest.CreateAsync(src, dst, new ManifestCreationOptions { HashSuite = suite, IncludeBlockIndex = true });
            string csmSha = Convert.ToHexString(SHA256.HashData(dst.GetBuffer().AsSpan(0, (int)dst.Length))).ToLowerInvariant();
            if (passes == 0)
            {
                firstInfo = info;
                firstCsmSha = csmSha;
            }
            else if (info.ManifestId != firstInfo.ManifestId || csmSha != firstCsmSha)
            {
                throw new InvalidOperationException($"Manifest drift in {scenario}.");
            }

            passes++;
        }
        while (passes < 4 || sw.Elapsed.TotalSeconds < 0.5);
        sw.Stop();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: true);

        PrintE2ERow(scenario, length, sw.Elapsed.TotalMilliseconds / passes, (cpuAfter - cpuBefore).TotalMilliseconds / passes, (allocAfter - allocBefore) / passes, firstInfo.ChunkCount, firstInfo.ManifestId.ToString(), firstInfo.FileDigest.ToHexLower(), firstCsmSha);
    }

    private static async Task EmitMultiFileAsync(string scenario, byte[] buffer, int fileCount, int sliceLength, int concurrency)
    {
        // Warmup once
        await RunBatchAsync(buffer, fileCount, sliceLength, concurrency);

        long passes = 0;
        ManifestInfo[]? firstInfos = null;
        string firstCombined = string.Empty;
        long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        var sw = Stopwatch.StartNew();
        do
        {
            ManifestInfo[] infos = await RunBatchAsync(buffer, fileCount, sliceLength, concurrency);
            string combinedHash = Convert.ToHexString(SHA256.HashData(
                System.Text.Encoding.UTF8.GetBytes(string.Join('|', infos.Select(i => i.ManifestId.ToString()))))).ToLowerInvariant();
            if (passes == 0)
            {
                firstInfos = infos;
                firstCombined = combinedHash;
            }
            else if (combinedHash != firstCombined)
            {
                throw new InvalidOperationException($"Multi-file drift in {scenario}.");
            }

            passes++;
        }
        while (passes < 4 || sw.Elapsed.TotalSeconds < 0.5);
        sw.Stop();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: true);

        long totalChunks = firstInfos!.Sum(i => i.ChunkCount);
        PrintE2ERow(scenario, fileCount * (long)sliceLength, sw.Elapsed.TotalMilliseconds / passes, (cpuAfter - cpuBefore).TotalMilliseconds / passes, (allocAfter - allocBefore) / passes, totalChunks, firstCombined, firstInfos![0].FileDigest.ToHexLower(), firstCombined);
    }

    private static async Task<ManifestInfo[]> RunBatchAsync(byte[] buffer, int fileCount, int sliceLength, int concurrency)
    {
        var results = new ManifestInfo[fileCount];
        using var gate = new SemaphoreSlim(concurrency, concurrency);
        var tasks = new Task[fileCount];
        for (int i = 0; i < fileCount; i++)
        {
            int idx = i;
            tasks[idx] = Task.Run(async () =>
            {
                await gate.WaitAsync();
                try
                {
                    using var src = new MemoryStream(buffer, idx * sliceLength, sliceLength, writable: false);
                    using var dst = new MemoryStream(capacity: 32 * 1024);
                    results[idx] = await ChunkManifest.CreateAsync(
                        src,
                        dst,
                        new ManifestCreationOptions { HashSuite = HashSuiteIds.Blake3256V1, IncludeBlockIndex = true });
                }
                finally
                {
                    gate.Release();
                }
            });
        }

        await Task.WhenAll(tasks);
        return results;
    }

    private static async Task EmitScannerMemAsync(string scenario, byte[] data, HashSuiteId suite)
    {
        var opts = new ChunkScanOptions { HashSuite = suite };
        long warmCount = 0;
        await ChunkScanner.ScanAsync(new MemoryStream(data, writable: false), (_, _, _) => { warmCount++; return ValueTask.CompletedTask; }, opts);

        long firstCount = 0;
        string firstXor = string.Empty;
        long passes = 0;
        byte[] xor = new byte[32];
        byte[] digestBytes = new byte[32];
        long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        var sw = Stopwatch.StartNew();
        do
        {
            long chunkCount = 0;
            Array.Clear(xor);
            await ChunkScanner.ScanAsync(
                new MemoryStream(data, writable: false),
                (info, _, _) =>
                {
                    chunkCount++;
                    info.Id.Value.CopyTo(digestBytes);
                    for (int i = 0; i < 32; i++)
                    {
                        xor[i] ^= digestBytes[i];
                    }

                    return ValueTask.CompletedTask;
                },
                opts);
            string xorHex = Convert.ToHexString(xor).ToLowerInvariant();
            if (passes == 0)
            {
                firstCount = chunkCount;
                firstXor = xorHex;
            }
            else if (chunkCount != firstCount || xorHex != firstXor)
            {
                throw new InvalidOperationException($"Scanner drift in {scenario}.");
            }

            passes++;
        }
        while (passes < 4 || sw.Elapsed.TotalSeconds < 0.5);
        sw.Stop();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: true);

        PrintE2ERow(scenario, data.Length, sw.Elapsed.TotalMilliseconds / passes, (cpuAfter - cpuBefore).TotalMilliseconds / passes, (allocAfter - allocBefore) / passes, firstCount, firstXor, firstXor, firstXor);
    }

#if HAS_BLAKE3_MANAGED
    private static void EmitCutPlusBlake3Managed(string scenario, byte[] data, int maxDop)
    {
        Blake3.Managed.Hasher.MaxDegreeOfParallelism = maxDop;
        var kp = ChunkingKernelProfile.FastCdcGear(FastCdcProfile.CreateStable64K());

        // Warmup
        _ = RunCutAndHashManaged(data, kp);

        long passes = 0;
        long firstCount = 0;
        string firstXor = string.Empty;
        long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        var sw = Stopwatch.StartNew();
        do
        {
            (long chunkCount, string xorHex) = RunCutAndHashManaged(data, kp);
            if (passes == 0)
            {
                firstCount = chunkCount;
                firstXor = xorHex;
            }
            else if (chunkCount != firstCount || xorHex != firstXor)
            {
                throw new InvalidOperationException($"Blake3.Managed drift in {scenario}.");
            }

            passes++;
        }
        while (passes < 4 || sw.Elapsed.TotalSeconds < 0.5);
        sw.Stop();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: true);

        PrintE2ERow(scenario, data.Length, sw.Elapsed.TotalMilliseconds / passes, (cpuAfter - cpuBefore).TotalMilliseconds / passes, (allocAfter - allocBefore) / passes, firstCount, firstXor, firstXor, firstXor);
    }

    private static (long Count, string XorHex) RunCutAndHashManaged(byte[] data, ChunkingKernelProfile kp)
    {
        var state = new ChunkBoundaryState(kp);
        int offset = 0;
        int chunkStart = 0;
        long count = 0;
        byte[] xor = new byte[32];

        while (offset < data.Length)
        {
            ChunkBoundaryScanResult r = state.Scan(data.AsSpan(offset));
            offset += r.Consumed;
            if (!r.HasBoundary)
            {
                continue;
            }

            var h = Blake3.Managed.Hasher.Hash(data.AsSpan(chunkStart, r.CompletedChunkLength));
            ReadOnlySpan<byte> b = h.AsSpan();
            for (int i = 0; i < 32; i++)
            {
                xor[i] ^= b[i];
            }

            count++;
            chunkStart = offset;
        }

        int finalLen = state.Finish();
        if (finalLen > 0)
        {
            var h = Blake3.Managed.Hasher.Hash(data.AsSpan(chunkStart, finalLen));
            ReadOnlySpan<byte> b = h.AsSpan();
            for (int i = 0; i < 32; i++)
            {
                xor[i] ^= b[i];
            }

            count++;
        }

        return (count, Convert.ToHexString(xor).ToLowerInvariant());
    }
#endif

    private static void PrintE2ERow(
        string scenario,
        long totalBytes,
        double wallMs,
        double cpuMs,
        long allocBytes,
        long chunkCount,
        string manifestId,
        string fileDigest,
        string csmSha256)
    {
        double mibPerSec = (totalBytes / (1024.0 * 1024.0)) / (wallMs / 1000.0);
        double mibPerCpuSec = cpuMs > 0 ? (totalBytes / (1024.0 * 1024.0)) / (cpuMs / 1000.0) : 0.0;
        double effCores = wallMs > 0 ? cpuMs / wallMs : 0.0;
        Console.WriteLine(new JsonObject
        {
            ["kind"] = "e2e",
            ["backend"] = BackendName,
            ["scenario"] = scenario,
            ["totalBytes"] = totalBytes,
            ["wallMs"] = Math.Round(wallMs, 4),
            ["cpuMs"] = Math.Round(cpuMs, 4),
            ["effectiveCores"] = Math.Round(effCores, 3),
            ["mibPerSec"] = Math.Round(mibPerSec, 2),
            ["mibPerCpuSec"] = Math.Round(mibPerCpuSec, 2),
            ["allocBytes"] = allocBytes,
            ["chunkCount"] = chunkCount,
            ["manifestId"] = manifestId,
            ["fileDigest"] = fileDigest,
            ["csmSha256"] = csmSha256,
        }.ToJsonString());
    }

    private static long ScanBoundaries(byte[] data, ChunkingKernelProfile kp, List<int>? cuts)
    {
        var state = new ChunkBoundaryState(kp);
        long checksum = 0;
        for (int offset = 0; offset < data.Length; offset += ChunkingKernel.IoBufferSize)
        {
            ReadOnlySpan<byte> window = data.AsSpan(offset, Math.Min(ChunkingKernel.IoBufferSize, data.Length - offset));
            int index = 0;
            while (index < window.Length)
            {
                ChunkBoundaryScanResult r = state.Scan(window[index..]);
                index += r.Consumed;
                if (r.HasBoundary)
                {
                    checksum = unchecked((checksum * 31) + r.CompletedChunkLength);
                    cuts?.Add(r.CompletedChunkLength);
                }
            }
        }

        int tail = state.Finish();
        if (tail > 0)
        {
            checksum = unchecked((checksum * 31) + tail);
            cuts?.Add(tail);
        }

        return checksum;
    }

    private static long HashCutList(byte[] data, List<int> cuts, HashSuiteId suite)
    {
        long checksum = 0;
        int offset = 0;
        foreach (int len in cuts)
        {
            Hash256 h = HashSuiteHasher.Hash(suite, data.AsSpan(offset, len));
            checksum = unchecked((checksum * 31) + h.GetHashCode());
            offset += len;
        }

        return checksum;
    }

    private static long ScanKernelSync(byte[] data, ChunkingKernelProfile kp, HashSuiteId suite)
    {
        long checksum = 0;
        ChunkingKernel.ScanAsync(
            new MemoryStream(data, writable: false),
            kp,
            suite,
            (chunk, _, _) =>
            {
                checksum = unchecked((checksum * 31) + chunk.Id.Value.GetHashCode());
                return ValueTask.CompletedTask;
            }).AsTask().GetAwaiter().GetResult();
        return checksum;
    }

    private static long CreateManifestSync(byte[] data, HashSuiteId suite)
    {
        using var dst = new MemoryStream(capacity: 32 * 1024);
        ManifestInfo info = ChunkManifest.CreateAsync(
            new MemoryStream(data, writable: false),
            dst,
            new ManifestCreationOptions { HashSuite = suite, IncludeBlockIndex = true }).GetAwaiter().GetResult();
        return info.ManifestId.Value.GetHashCode();
    }

    private static async Task WarmFileCacheAsync(string path)
    {
        byte[] buf = new byte[1024 * 1024];
        using var fs = File.OpenRead(path);
        while (await fs.ReadAsync(buf) > 0)
        {
        }
    }

    private static ManifestVerificationFailure ParseFailures(JsonElement failures)
    {
        ManifestVerificationFailure result = ManifestVerificationFailure.None;
        foreach (JsonElement el in failures.EnumerateArray())
        {
            result |= el.GetString() switch
            {
                "BlockCrc" => ManifestVerificationFailure.BlockCrc,
                "LogicalTotals" => ManifestVerificationFailure.LogicalTotals,
                "ManifestId" => ManifestVerificationFailure.ManifestId,
                "FileDigest" => ManifestVerificationFailure.FileDigest,
                "ProfileSemantics" => ManifestVerificationFailure.ProfileSemantics,
                string other => throw new InvalidOperationException($"Unknown failure '{other}'."),
                null => throw new InvalidOperationException("Null failure name."),
            };
        }

        return result;
    }

    private static string FindFixturesDir()
    {
        DirectoryInfo? dir = new(AppContext.BaseDirectory);
        while (dir is not null)
        {
            string candidate = Path.Combine(dir.FullName, "tests", "ChunkShift.Tests", "Fixtures", "CsmV1");
            if (Directory.Exists(candidate))
            {
                return candidate;
            }

            dir = dir.Parent;
        }

        throw new DirectoryNotFoundException("Could not locate tests/ChunkShift.Tests/Fixtures/CsmV1.");
    }

    private static string? GetArg(string[] args, string name)
    {
        int i = Array.IndexOf(args, name);
        return i >= 0 && i + 1 < args.Length ? args[i + 1] : null;
    }

    private static SplitPolicy[] BuildSplitPolicies() =>
    [
        new("whole-input", static length => [length]),
        new("one-byte", static length => FixedSegments(length, 1)),
        new("fixed-63", static length => FixedSegments(length, 63)),
        new("fixed-64", static length => FixedSegments(length, 64)),
        new("fixed-65", static length => FixedSegments(length, 65)),
        new("fixed-1023", static length => FixedSegments(length, 1023)),
        new("fixed-1024", static length => FixedSegments(length, 1024)),
        new("fixed-1025", static length => FixedSegments(length, 1025)),
        new("prime-257", static length => FixedSegments(length, 257)),
        new("prime-509", static length => FixedSegments(length, 509)),
        new("blake3-chunk-boundary", Blake3ChunkBoundary),
        new("pseudo-random", PseudoRandom),
        new("pseudo-random-with-empty-appends", PseudoRandom, InsertEmpty: true),
    ];

    private static IEnumerable<int> FixedSegments(int totalLength, int segmentLength)
    {
        for (int offset = 0; offset < totalLength; offset += segmentLength)
        {
            yield return Math.Min(segmentLength, totalLength - offset);
        }
    }

    private static IEnumerable<int> Blake3ChunkBoundary(int totalLength)
    {
        int[] boundaries = [0, 1023, 1024, 1025, totalLength];
        for (int i = 1; i < boundaries.Length; i++)
        {
            int start = Math.Min(boundaries[i - 1], totalLength);
            int end = Math.Min(boundaries[i], totalLength);
            if (end > start)
            {
                yield return end - start;
            }
        }
    }

    private static IEnumerable<int> PseudoRandom(int totalLength)
    {
        uint state = 0x9E3779B9;
        int remaining = totalLength;
        while (remaining > 0)
        {
            state ^= state << 13;
            state ^= state >> 17;
            state ^= state << 5;
            int seg = Math.Min((int)(state % 4096) + 1, remaining);
            yield return seg;
            remaining -= seg;
        }
    }

    private readonly record struct SplitPolicy(
        string Name,
        Func<int, IEnumerable<int>> Segments,
        bool InsertEmpty = false);
}
