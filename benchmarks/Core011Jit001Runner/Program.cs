using System.Buffers.Binary;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;

namespace Core011Jit001Runner;

internal static class Program
{
    private const ulong DataSeed = 0x0117_1700_2026_1230UL;

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        WriteIndented = true,
    };

    private static readonly WorkloadSpec[] Workloads =
    [
        new("64k", 64 * 1024, SteadyWarmups: 80, SteadyMeasures: 100),
        new("1m", 1024 * 1024, SteadyWarmups: 60, SteadyMeasures: 40),
        new("16m", 16 * 1024 * 1024, SteadyWarmups: 40, SteadyMeasures: 25),
        new("64m", 64 * 1024 * 1024, SteadyWarmups: 32, SteadyMeasures: 15),
    ];

    private static readonly string[] Suites = ["blake3", "sha256"];
    private static readonly string[] ColdOps = ["scan", "manifest"];

    private static readonly ModeSpec[] AllModes =
    [
        new("net10-fd-default", "net10-fd", "net10.0", "1", "1", "1", IsAot: false, IsNet8: false),
        new("net10-fd-tc0", "net10-fd", "net10.0", "0", "0", "1", IsAot: false, IsNet8: false),
        new("net10-fd-pgo0", "net10-fd", "net10.0", "1", "0", "1", IsAot: false, IsNet8: false),
        new("net10-r2r-fd-default", "net10-r2r-fd", "net10.0", "1", "1", "1", IsAot: false, IsNet8: false),
        new("net10-r2r-fd-pgo0", "net10-r2r-fd", "net10.0", "1", "0", "1", IsAot: false, IsNet8: false),
        new("net10-r2r-sc-default", "net10-r2r-sc", "net10.0", "1", "1", "1", IsAot: false, IsNet8: false),
        new("net10-aot", "net10-aot", "net10.0", null, null, null, IsAot: true, IsNet8: false),
        new("net10-aot-v3", "net10-aot-v3", "net10.0", null, null, null, IsAot: true, IsNet8: false),
        new("net8-fd-default", "net8-fd", "net8.0", "1", "1", "1", IsAot: false, IsNet8: true),
        new("net8-fd-tc0", "net8-fd", "net8.0", "0", "0", "1", IsAot: false, IsNet8: true),
        new("net8-aot", "net8-aot", "net8.0", null, null, null, IsAot: true, IsNet8: true),
    ];

    private sealed record WorkloadSpec(string Name, int Bytes, int SteadyWarmups, int SteadyMeasures);

    private sealed record ModeSpec(
        string Name,
        string DirName,
        string Tfm,
        string? TieredCompilation,
        string? TieredPgo,
        string? ReadyToRun,
        bool IsAot,
        bool IsNet8);

    private sealed record BinaryArtifactInfo(
        string ModeDir,
        string ExecutableName,
        string ExecutableSha256,
        long ExecutableBytes,
        long TotalPublishBytes,
        int FileCount,
        long DllBytes,
        long PdbBytes);

    private sealed record WorkloadDigest(string Name, int Bytes, string FileName, string Sha256);

    private sealed record ColdSample(
        int Round,
        int OrderIndex,
        string Mode,
        string Op,
        string Suite,
        string Workload,
        double LaunchToMainMs,
        double? TtfcMs,
        double? MainToFirstChunkMs,
        double TotalOpMs,
        double TotalExitMs,
        long WorkingSetBytes,
        long AllocatedBytes,
        bool DynamicCodeCompiled,
        string Framework);

    private sealed record SummaryStats(
        int Count,
        double Min,
        double P50,
        double P95,
        double Max,
        double Mean,
        double StdDev,
        double Iqr);

    private sealed record ColdSummaryRow(
        string Mode,
        string Op,
        string Suite,
        string Workload,
        int Bytes,
        SummaryStats LaunchToMainMs,
        SummaryStats? TtfcMs,
        SummaryStats? MainToFirstChunkMs,
        SummaryStats TotalOpMs,
        SummaryStats TotalExitMs,
        SummaryStats WorkingSetBytes,
        SummaryStats AllocatedBytes);

    private sealed record SteadyRunRecord(
        string Mode,
        string Kind,
        string Suite,
        string Workload,
        int Bytes,
        int Warmups,
        int Measures,
        double TotalWallMs,
        double TotalCpuMs,
        long AllocDeltaBytes,
        long WorkingSetBytes,
        bool DynamicCodeCompiled,
        string Framework,
        double[] SamplesMs,
        SummaryStats WallMsStats,
        double ThroughputMiBPerSecP50,
        double ThroughputMiBPerSecMin);

    private sealed record EquivalenceRecord(
        string Key,
        long Chunks,
        long Bytes,
        string Identity,
        int VerifiedCount);

    private static int Main(string[] args)
    {
        if (args.Length == 0)
        {
            Console.Error.WriteLine("usage: Core011Jit001Runner <prepare|bench> ...");
            return 2;
        }

        return args[0] switch
        {
            "prepare" => RunPrepare(args[1..]),
            "bench" => RunBench(args[1..]),
            _ => throw new ArgumentException($"Unknown command '{args[0]}'."),
        };
    }

    private static int RunPrepare(string[] args)
    {
        string dataDir = Path.GetFullPath(GetRequiredArg(args, "--data-dir"));
        Directory.CreateDirectory(dataDir);

        var digests = new List<WorkloadDigest>();
        foreach (WorkloadSpec wl in Workloads)
        {
            string path = Path.Combine(dataDir, $"{wl.Name}.bin");
            byte[] buffer = new byte[wl.Bytes];
            FillSplitMix64(buffer, DataSeed ^ (ulong)wl.Bytes);
            File.WriteAllBytes(path, buffer);
            string sha = Convert.ToHexStringLower(SHA256.HashData(buffer));
            digests.Add(new WorkloadDigest(wl.Name, wl.Bytes, Path.GetFileName(path), sha));
            Console.WriteLine($"prepared {wl.Name}.bin bytes={wl.Bytes} sha256={sha}");
        }

        File.WriteAllText(
            Path.Combine(dataDir, "manifest.json"),
            JsonSerializer.Serialize(digests, JsonOptions));
        return 0;
    }

    private static int RunBench(string[] args)
    {
        string publishRoot = Path.GetFullPath(GetRequiredArg(args, "--publish-root"));
        string dataDir = Path.GetFullPath(GetRequiredArg(args, "--data-dir"));
        string outputPath = Path.GetFullPath(GetRequiredArg(args, "--output"));
        int rounds = GetIntArg(args, "--rounds", 20);
        int net8Rounds = GetIntArg(args, "--net8-rounds", 15);
        bool onlySmoke = args.Contains("--only-smoke");
        string? modeFilter = GetOptionalArg(args, "--modes");
        string? workloadFilter = GetOptionalArg(args, "--workloads");

        if (onlySmoke)
        {
            rounds = 1;
            net8Rounds = 1;
        }

        HashSet<string>? allowedWorkloads = workloadFilter is null
            ? null
            : new HashSet<string>(
                workloadFilter.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries),
                StringComparer.Ordinal);

        WorkloadSpec[] activeWorkloads = Workloads
            .Where(w => allowedWorkloads is null || allowedWorkloads.Contains(w.Name))
            .ToArray();

        if (activeWorkloads.Length == 0)
        {
            throw new InvalidOperationException($"No matching workloads for filter '{workloadFilter}'.");
        }

        HashSet<string>? allowedModes = modeFilter is null
            ? null
            : new HashSet<string>(
                modeFilter.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries),
                StringComparer.Ordinal);

        List<ModeSpec> activeModes = AllModes
            .Where(m => allowedModes is null || allowedModes.Contains(m.Name))
            .Where(m => File.Exists(GetExePath(publishRoot, m)))
            .ToList();

        if (activeModes.Count == 0)
        {
            throw new InvalidOperationException($"No matching published probe binaries found under '{publishRoot}'.");
        }

        Console.WriteLine($"Active modes ({activeModes.Count}): {string.Join(", ", activeModes.Select(m => m.Name))}");

        // Load workload digests and warm OS page cache sequentially.
        var workloadDigests = JsonSerializer.Deserialize<List<WorkloadDigest>>(
            File.ReadAllText(Path.Combine(dataDir, "manifest.json")), JsonOptions)
            ?? throw new InvalidDataException("Invalid data manifest.json");

        Dictionary<string, string> workloadPaths = [];
        long warmXor = 0;
        byte[] scratch = new byte[1024 * 1024];
        foreach (WorkloadDigest wd in workloadDigests)
        {
            string p = Path.Combine(dataDir, wd.FileName);
            using var fs = File.OpenRead(p);
            int read;
            while ((read = fs.Read(scratch)) > 0)
            {
                warmXor ^= scratch[0];
                warmXor ^= scratch[read - 1];
            }

            workloadPaths[wd.Name] = p;
        }

        Console.WriteLine($"Warmed page cache for {workloadPaths.Count} files (guard={warmXor}).");

        // Record binary artifact sizes per unique mode directory.
        Dictionary<string, BinaryArtifactInfo> artifacts = [];
        foreach (ModeSpec mode in activeModes)
        {
            if (artifacts.ContainsKey(mode.DirName))
            {
                continue;
            }

            string dir = Path.Combine(publishRoot, mode.DirName);
            string exePath = GetExePath(publishRoot, mode);
            var files = Directory.EnumerateFiles(dir, "*", SearchOption.AllDirectories)
                .Select(p => new FileInfo(p))
                .ToList();

            long totalBytes = files.Sum(f => f.Length);
            long dllBytes = files.Where(f => f.Extension.Equals(".dll", StringComparison.OrdinalIgnoreCase)).Sum(f => f.Length);
            long pdbBytes = files.Where(f => f.Extension.Equals(".pdb", StringComparison.OrdinalIgnoreCase)).Sum(f => f.Length);
            long exeBytes = new FileInfo(exePath).Length;
            string exeSha;
            using (var es = File.OpenRead(exePath))
            {
                exeSha = Convert.ToHexStringLower(SHA256.HashData(es));
            }

            artifacts[mode.DirName] = new BinaryArtifactInfo(
                mode.DirName,
                Path.GetFileName(exePath),
                exeSha,
                exeBytes,
                totalBytes,
                files.Count,
                dllBytes,
                pdbBytes);
        }

        // Untimed loader/AV warmup launches per mode (2 runs on 64k + 1 on 64m scan/manifest).
        foreach (ModeSpec mode in activeModes)
        {
            _ = InvokeProbe(publishRoot, mode, workloadPaths["64k"], "blake3", "scan", "cold", 0, 1);
            _ = InvokeProbe(publishRoot, mode, workloadPaths["64k"], "blake3", "manifest", "cold", 0, 1);
            _ = InvokeProbe(publishRoot, mode, workloadPaths["1m"], "sha256", "scan", "cold", 0, 1);
        }

        Console.WriteLine("Completed untimed binary/loader warmup launches.");

        // Re-touch page cache once more before timing.
        foreach (string p in workloadPaths.Values)
        {
            using var fs = File.OpenRead(p);
            while (fs.Read(scratch) > 0)
            {
            }
        }

        Dictionary<string, EquivalenceRecord> equivalence = [];
        List<ColdSample> coldSamples = [];

        // Run net10 modes and net8 modes with counterbalanced alternating order across rounds.
        foreach (string op in ColdOps)
        {
            foreach (string suite in Suites)
            {
                foreach (WorkloadSpec wl in activeWorkloads)
                {
                    if (onlySmoke && wl.Name != "64k")
                    {
                        continue;
                    }

                    string filePath = workloadPaths[wl.Name];
                    string eqKey = $"{op}:{suite}:{wl.Name}";

                    List<ModeSpec> net10Modes = activeModes.Where(m => !m.IsNet8).ToList();
                    RunInterleavedCold(
                        publishRoot, net10Modes, filePath, op, suite, wl.Name, rounds, eqKey,
                        equivalence, coldSamples);

                    List<ModeSpec> net8Modes = activeModes.Where(m => m.IsNet8).ToList();
                    RunInterleavedCold(
                        publishRoot, net8Modes, filePath, op, suite, wl.Name, net8Rounds, eqKey,
                        equivalence, coldSamples);

                    Console.WriteLine($"cold done: {op} {suite} {wl.Name}");
                }
            }
        }

        // Steady-state in-process runs (after warmup) on manifest (all sizes) and scan (64m).
        List<SteadyRunRecord> steadyRuns = [];
        if (!onlySmoke)
        {
            foreach (ModeSpec mode in activeModes)
            {
                foreach (string suite in Suites)
                {
                    foreach (WorkloadSpec wl in activeWorkloads)
                    {
                        ProbeResult res = InvokeProbe(
                            publishRoot,
                            mode,
                            workloadPaths[wl.Name],
                            suite,
                            "manifest",
                            "steady-mem",
                            wl.SteadyWarmups,
                            wl.SteadyMeasures);
                        CheckEquivalence($"manifest:{suite}:{wl.Name}", res.Kv, equivalence);
                        steadyRuns.Add(BuildSteadyRecord(mode, "steady-mem-manifest", suite, wl, res.Kv));
                    }

                    if (activeWorkloads.Any(w => w.Name == "64m"))
                    {
                        WorkloadSpec w64 = Workloads[^1];
                        ProbeResult resFile = InvokeProbe(
                            publishRoot,
                            mode,
                            workloadPaths[w64.Name],
                            suite,
                            "manifest",
                            "steady-file",
                            w64.SteadyWarmups,
                            w64.SteadyMeasures);
                        CheckEquivalence($"manifest:{suite}:{w64.Name}", resFile.Kv, equivalence);
                        steadyRuns.Add(BuildSteadyRecord(mode, "steady-file-manifest", suite, w64, resFile.Kv));

                        ProbeResult resScan = InvokeProbe(
                            publishRoot,
                            mode,
                            workloadPaths[w64.Name],
                            suite,
                            "scan",
                            "steady-mem",
                            w64.SteadyWarmups,
                            w64.SteadyMeasures);
                        CheckEquivalence($"scan:{suite}:{w64.Name}", resScan.Kv, equivalence);
                        steadyRuns.Add(BuildSteadyRecord(mode, "steady-mem-scan", suite, w64, resScan.Kv));
                    }
                }

                Console.WriteLine($"steady done: {mode.Name}");
            }
        }

        // Build summaries.
        Dictionary<string, int> workloadBytes = Workloads.ToDictionary(w => w.Name, w => w.Bytes);
        List<ColdSummaryRow> coldSummaries = coldSamples
            .GroupBy(s => (s.Mode, s.Op, s.Suite, s.Workload))
            .OrderBy(g => g.Key.Op)
            .ThenBy(g => g.Key.Suite)
            .ThenBy(g => workloadBytes[g.Key.Workload])
            .ThenBy(g => g.Key.Mode)
            .Select(g => new ColdSummaryRow(
                g.Key.Mode,
                g.Key.Op,
                g.Key.Suite,
                g.Key.Workload,
                workloadBytes[g.Key.Workload],
                ComputeStats(g.Select(x => x.LaunchToMainMs).ToArray()),
                g.Key.Op == "scan" ? ComputeStats(g.Select(x => x.TtfcMs!.Value).ToArray()) : null,
                g.Key.Op == "scan" ? ComputeStats(g.Select(x => x.MainToFirstChunkMs!.Value).ToArray()) : null,
                ComputeStats(g.Select(x => x.TotalOpMs).ToArray()),
                ComputeStats(g.Select(x => x.TotalExitMs).ToArray()),
                ComputeStats(g.Select(x => (double)x.WorkingSetBytes).ToArray()),
                ComputeStats(g.Select(x => (double)x.AllocatedBytes).ToArray())))
            .ToList();

        var report = new
        {
            schema = "chunkshift.core011-jit-001.v1",
            timestampUtc = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture),
            os = RuntimeInformation.OSDescription,
            processArch = RuntimeInformation.ProcessArchitecture.ToString(),
            processorCount = Environment.ProcessorCount,
            runnerFramework = RuntimeInformation.FrameworkDescription,
            stopwatchFrequency = Stopwatch.Frequency,
            dataSeed = $"0x{DataSeed:x16}",
            roundsNet10 = rounds,
            roundsNet8 = net8Rounds,
            onlySmoke,
            workloads = workloadDigests,
            artifacts = artifacts.Values.OrderBy(a => a.ModeDir).ToList(),
            modes = activeModes,
            equivalence = equivalence.Values.OrderBy(e => e.Key).ToList(),
            coldSummaries,
            steadyRuns,
            coldSamples,
        };

        Directory.CreateDirectory(Path.GetDirectoryName(outputPath)!);
        File.WriteAllText(outputPath, JsonSerializer.Serialize(report, JsonOptions));
        Console.WriteLine($"wrote {outputPath} ({coldSamples.Count} cold samples, {steadyRuns.Count} steady runs, {equivalence.Count} equivalence groups)");
        return 0;
    }

    private static void RunInterleavedCold(
        string publishRoot,
        List<ModeSpec> modes,
        string filePath,
        string op,
        string suite,
        string workloadName,
        int rounds,
        string eqKey,
        Dictionary<string, EquivalenceRecord> equivalence,
        List<ColdSample> coldSamples)
    {
        if (modes.Count == 0 || rounds <= 0)
        {
            return;
        }

        double freqMs = 1000.0 / Stopwatch.Frequency;
        for (int round = 0; round < rounds; round++)
        {
            // Rotate start index by round and alternate direction for ABBA balance.
            bool reverse = (round & 1) == 1;
            int start = (round / 2) % modes.Count;

            for (int idx = 0; idx < modes.Count; idx++)
            {
                int pos = reverse
                    ? (start + modes.Count - 1 - idx) % modes.Count
                    : (start + idx) % modes.Count;
                ModeSpec mode = modes[pos];

                ProbeResult res = InvokeProbe(publishRoot, mode, filePath, suite, op, "cold", 0, 1);
                CheckEquivalence(eqKey, res.Kv, equivalence);

                long childFreq = long.Parse(res.Kv["freq"], CultureInfo.InvariantCulture);
                if (childFreq != Stopwatch.Frequency)
                {
                    throw new InvalidOperationException(
                        $"Stopwatch.Frequency mismatch: parent={Stopwatch.Frequency}, child={childFreq}");
                }

                long tMain = long.Parse(res.Kv["tMain"], CultureInfo.InvariantCulture);
                long tFirst = long.Parse(res.Kv["tFirst"], CultureInfo.InvariantCulture);
                long tDone = long.Parse(res.Kv["tDone"], CultureInfo.InvariantCulture);

                if (tMain < res.T0 || tDone < tMain || res.TExit < tDone)
                {
                    throw new InvalidOperationException(
                        $"Non-monotonic timestamps for {mode.Name}: t0={res.T0} tMain={tMain} tDone={tDone} tExit={res.TExit}");
                }

                double? ttfcMs = null;
                double? mainToFirstMs = null;
                if (op == "scan")
                {
                    if (tFirst < tMain || tFirst > tDone)
                    {
                        throw new InvalidOperationException(
                            $"Invalid tFirst for {mode.Name}: tMain={tMain} tFirst={tFirst} tDone={tDone}");
                    }

                    ttfcMs = (tFirst - res.T0) * freqMs;
                    mainToFirstMs = (tFirst - tMain) * freqMs;
                }

                coldSamples.Add(new ColdSample(
                    round,
                    idx,
                    mode.Name,
                    op,
                    suite,
                    workloadName,
                    (tMain - res.T0) * freqMs,
                    ttfcMs,
                    mainToFirstMs,
                    (tDone - res.T0) * freqMs,
                    (res.TExit - res.T0) * freqMs,
                    long.Parse(res.Kv["ws"], CultureInfo.InvariantCulture),
                    long.Parse(res.Kv["alloc"], CultureInfo.InvariantCulture),
                    bool.Parse(res.Kv["dyn"]),
                    res.Kv["fw"]));
            }
        }
    }

    private sealed record ProbeResult(long T0, long TExit, Dictionary<string, string> Kv);

    private static ProbeResult InvokeProbe(
        string publishRoot,
        ModeSpec mode,
        string filePath,
        string suite,
        string op,
        string probeMode,
        int warmups,
        int measures)
    {
        string exePath = GetExePath(publishRoot, mode);
        var psi = new ProcessStartInfo
        {
            FileName = exePath,
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
        };
        psi.ArgumentList.Add(filePath);
        psi.ArgumentList.Add(suite);
        psi.ArgumentList.Add(op);
        psi.ArgumentList.Add(probeMode);
        if (probeMode != "cold")
        {
            psi.ArgumentList.Add(warmups.ToString(CultureInfo.InvariantCulture));
            psi.ArgumentList.Add(measures.ToString(CultureInfo.InvariantCulture));
        }

        // Scrub inherited runtime tuning env vars to prevent contamination.
        foreach (string key in psi.Environment.Keys.ToList())
        {
            if (key.StartsWith("DOTNET_Tiered", StringComparison.OrdinalIgnoreCase) ||
                key.StartsWith("DOTNET_TC_", StringComparison.OrdinalIgnoreCase) ||
                key.StartsWith("DOTNET_Jit", StringComparison.OrdinalIgnoreCase) ||
                key.Equals("DOTNET_ReadyToRun", StringComparison.OrdinalIgnoreCase) ||
                key.StartsWith("COMPlus_", StringComparison.OrdinalIgnoreCase))
            {
                psi.Environment.Remove(key);
            }
        }

        if (!mode.IsAot)
        {
            psi.Environment["DOTNET_TieredCompilation"] = mode.TieredCompilation!;
            psi.Environment["DOTNET_TieredPGO"] = mode.TieredPgo!;
            psi.Environment["DOTNET_ReadyToRun"] = mode.ReadyToRun!;
        }

        long t0 = Stopwatch.GetTimestamp();
        using var proc = Process.Start(psi)
            ?? throw new InvalidOperationException($"Failed to start '{exePath}'.");
        string stdout = proc.StandardOutput.ReadToEnd();
        string stderr = proc.StandardError.ReadToEnd();
        proc.WaitForExit();
        long tExit = Stopwatch.GetTimestamp();

        if (proc.ExitCode != 0)
        {
            throw new InvalidOperationException(
                $"Probe {mode.Name} failed ({proc.ExitCode}): {stderr}\nstdout: {stdout}");
        }

        Dictionary<string, string> kv = ParseKv(stdout.Trim());
        if (!kv.TryGetValue("ok", out string? ok) || ok != "1")
        {
            throw new InvalidOperationException($"Unexpected probe output for {mode.Name}: {stdout}");
        }

        return new ProbeResult(t0, tExit, kv);
    }

    private static SteadyRunRecord BuildSteadyRecord(
        ModeSpec mode,
        string kind,
        string suite,
        WorkloadSpec wl,
        Dictionary<string, string> kv)
    {
        double[] samples = kv["samples"]
            .Split(',', StringSplitOptions.RemoveEmptyEntries)
            .Select(s => double.Parse(s, CultureInfo.InvariantCulture))
            .ToArray();
        SummaryStats stats = ComputeStats(samples);
        double mib = wl.Bytes / (1024.0 * 1024.0);
        return new SteadyRunRecord(
            mode.Name,
            kind,
            suite,
            wl.Name,
            wl.Bytes,
            int.Parse(kv["warmups"], CultureInfo.InvariantCulture),
            int.Parse(kv["measures"], CultureInfo.InvariantCulture),
            double.Parse(kv["totalWallMs"], CultureInfo.InvariantCulture),
            double.Parse(kv["totalCpuMs"], CultureInfo.InvariantCulture),
            long.Parse(kv["allocDelta"], CultureInfo.InvariantCulture),
            long.Parse(kv["ws"], CultureInfo.InvariantCulture),
            bool.Parse(kv["dyn"]),
            kv["fw"],
            samples,
            stats,
            stats.P50 > 0 ? mib / (stats.P50 / 1000.0) : 0,
            stats.Min > 0 ? mib / (stats.Min / 1000.0) : 0);
    }

    private static void CheckEquivalence(
        string key,
        Dictionary<string, string> kv,
        Dictionary<string, EquivalenceRecord> table)
    {
        long chunks = long.Parse(kv["chunks"], CultureInfo.InvariantCulture);
        long bytes = long.Parse(kv["bytes"], CultureInfo.InvariantCulture);
        string identity = key.StartsWith("manifest:", StringComparison.Ordinal)
            ? $"manifestId={kv["manifestId"]};fileDigest={kv["fileDigest"]};phys={kv["phys"]}"
            : $"firstLen={kv["firstLen"]};firstId={kv["firstId"]};fold={kv["fold"]}";

        if (!table.TryGetValue(key, out EquivalenceRecord? existing))
        {
            table[key] = new EquivalenceRecord(key, chunks, bytes, identity, 1);
            return;
        }

        if (existing.Chunks != chunks || existing.Bytes != bytes || existing.Identity != identity)
        {
            throw new InvalidOperationException(
                $"OUTPUT EQUIVALENCE FAILURE for {key}:\n" +
                $"  expected: chunks={existing.Chunks} bytes={existing.Bytes} {existing.Identity}\n" +
                $"  actual:   chunks={chunks} bytes={bytes} {identity}");
        }

        table[key] = existing with { VerifiedCount = existing.VerifiedCount + 1 };
    }

    private static SummaryStats ComputeStats(double[] values)
    {
        double[] sorted = (double[])values.Clone();
        Array.Sort(sorted);
        int n = sorted.Length;
        double mean = sorted.Average();
        double variance = n > 1
            ? sorted.Sum(v => (v - mean) * (v - mean)) / (n - 1)
            : 0.0;
        double p25 = Percentile(sorted, 0.25);
        double p50 = Percentile(sorted, 0.50);
        double p75 = Percentile(sorted, 0.75);
        double p95 = Percentile(sorted, 0.95);
        return new SummaryStats(n, sorted[0], p50, p95, sorted[^1], mean, Math.Sqrt(variance), p75 - p25);
    }

    private static double Percentile(double[] sorted, double q)
    {
        if (sorted.Length == 1)
        {
            return sorted[0];
        }

        double pos = q * (sorted.Length - 1);
        int lo = (int)Math.Floor(pos);
        int hi = (int)Math.Ceiling(pos);
        if (lo == hi)
        {
            return sorted[lo];
        }

        double frac = pos - lo;
        return sorted[lo] + frac * (sorted[hi] - sorted[lo]);
    }

    private static Dictionary<string, string> ParseKv(string line)
    {
        var kv = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (string part in line.Split(';', StringSplitOptions.RemoveEmptyEntries))
        {
            int eq = part.IndexOf('=');
            if (eq > 0)
            {
                kv[part[..eq]] = part[(eq + 1)..];
            }
        }

        return kv;
    }

    private static string GetExePath(string publishRoot, ModeSpec mode)
    {
        string ext = RuntimeInformation.IsOSPlatform(OSPlatform.Windows) ? ".exe" : "";
        return Path.Combine(publishRoot, mode.DirName, $"Core011Jit001Probe{ext}");
    }

    private static void FillSplitMix64(byte[] buffer, ulong seed)
    {
        ulong state = seed;
        int i = 0;
        while (i + 8 <= buffer.Length)
        {
            state += 0x9E37_79B9_7F4A_7C15UL;
            ulong z = state;
            z = (z ^ (z >> 30)) * 0xBF58_476D_1CE4_E5B9UL;
            z = (z ^ (z >> 27)) * 0x94D0_49BB_1331_11EBUL;
            z ^= z >> 31;
            BinaryPrimitives.WriteUInt64LittleEndian(buffer.AsSpan(i, 8), z);
            i += 8;
        }

        if (i < buffer.Length)
        {
            Span<byte> tail = stackalloc byte[8];
            state += 0x9E37_79B9_7F4A_7C15UL;
            ulong z = state;
            z = (z ^ (z >> 30)) * 0xBF58_476D_1CE4_E5B9UL;
            z = (z ^ (z >> 27)) * 0x94D0_49BB_1331_11EBUL;
            z ^= z >> 31;
            BinaryPrimitives.WriteUInt64LittleEndian(tail, z);
            tail[..(buffer.Length - i)].CopyTo(buffer.AsSpan(i));
        }
    }

    private static string GetRequiredArg(string[] args, string name) =>
        GetOptionalArg(args, name) ?? throw new ArgumentException($"Missing required argument '{name}'.");

    private static string? GetOptionalArg(string[] args, string name)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (args[i] == name)
            {
                return args[i + 1];
            }
        }

        return null;
    }

    private static int GetIntArg(string[] args, string name, int defaultValue)
    {
        string? raw = GetOptionalArg(args, name);
        return raw is null ? defaultValue : int.Parse(raw, CultureInfo.InvariantCulture);
    }
}
