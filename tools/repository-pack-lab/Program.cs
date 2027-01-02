using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.PackLab;

internal static class Program
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
    };

    private static async Task<int> Main(string[] args)
    {
        if (args.Length < 1)
        {
            Console.Error.WriteLine(
                "Usage:\n" +
                "  repo-publish <dir> <name> <generation|-> <attempts> <cut|none> [<pack|csm> ...]\n" +
                "  repo-compact|repo-rebuild <dir> <name> <generation> <attempts> <cut|none>\n" +
                "  repo-check <dir> <name> <generation|->\n" +
                "  repo-reconcile <dir> <name> <generation>\n" +
                "  repo-lifecycle <freshDir> <unique> <lookups>\n" +
                "  repo-physical <freshDir|plan> <distinct> <framesPerPack> [portable|accelerated]\n" +
                "  repo-physical <dir> <distinct> <framesPerPack> <portable|accelerated> <stage> <start|pin> <seconds>\n" +
                "  ingest-probe <fixture> <seed|reader|writer|write|recover|check> <cut|none>\n" +
                "  gc-probe <fixture> <seed|reader|writer|repack|sweep|migrate|check-copy|check> <cut|none>\n" +
                "  gc-history <dir> <seed|measure>\n" +
                "  gc-cost <freshDir>\n" +
                "  gc-join <freshDir> <1|10|100>\n" +
                "  gc-mark <freshDir> <1|10|100>\n" +
                "  index-billion <freshDir> <segments>\n" +
                "  repo-series <seed|run|flush> <mixed|wide|spill> <source> <directory> <count> <mapMiB>\n" +
                "  repo-ingest-trial <write|check> <directory> <1|2|4> <0|50|100>\n" +
                "  repo-append-trial <seed|run> <mixed|ceiling|combined> <source> <directory>\n" +
                "  index-partition <privateDir> <parent> <targetBytes>\n" +
                "  index-first <privateDir> <catalog> <queryFile>\n" +
                "  index-lifecycle <direct|e2> <mixed|blake> <packDir> <copyDir> <freshDir>\n" +
                "  index-e2-build <privateDir> <catalog> <freshDir>\n" +
                "  index-dense <privateDir> <catalog> <queryFile> <split|e2Pin> <single|spares>\n" +
                "  index-http-session <origin> <catalog> <direct|e2|joined> <-|pin> <parallel> <capMiB> <fresh|pool> <profile> <queryFile>\n" +
                "  index-http <origin> <catalog> <direct|e2|joined> <-|pin> <parallel> <probe> <queryFile>\n" +
                "  index-ranges <dir> <catalog> <direct|e2|joined> <-|pin> <rangeBytes> <sections> <cacheBytes> <queryFile> ...\n" +
                "  index-reuse <privateDir> <catalog> <queryFile> <single|spares>\n" +
                "  index-multilayer <freshDir>\n" +
                "  index-scale|index-copies|index-fanout <freshDir>\n" +
                "  index-recover <ceiling|mixed|blake> <packDir> <freshDir>\n" +
                "  index-e2-rebuild <freshDir> <maxSectionRows> <pack> ...\n" +
                "  index-rebuild <privateDir> [<pack> ...]\n" +
                "  index-verify <privateDir> <catalog>\n" +
                "  index-delta <privateDir> <parent> <additions>\n" +
                "  index-advance <privateDir> <catalog>\n" +
                "  index-compact-probe <privateDir> <parent> <cut|none>\n" +
                "  v1-verify-lines\n" +
                "  v1-scale <prepare|measure|limits> <profile> <directory>\n" +
                "  v1-locations <profile> <directory>\n" +
                "  v1-cache <profile> <directory>\n" +
                "  v1-batch <profile> <directory>\n" +
                "  v1-threshold|v1-gaps|v1-fanout ceiling <directory>\n" +
                "  v1-stages|v1-ordinals|v1-compact <ceiling|mixed> <directory>\n" +
                "  v1-layouts <layout64|layout128|layout256|layout512|layout1024|ceiling> <directory>\n" +
                "  v1-emit <outJson>\n" +
                "  v1-reproduce <fixturesJson> <outJson>\n" +
                "  v1-install-probe <privateDir> <cut> <stop|fault|control>\n" +
                "  export-cross-lang <outDir>\n" +
                "  pack-size-matrix <outJson> [--total-mib N] [--samples N]\n" +
                "  directory-encoding <outJson>\n" +
                "  delta-a0-oracle <outJson>\n" +
                "  r1b4c-overlap <outJson> [--total-mib N] [--samples N]\n" +
                "  run-all <outDir>");
            return 2;
        }

        string cmd = args[0];
        switch (cmd)
        {
            case "repo-physical" when args.Length is 4 or 5 or 8:
                return await V1PhysicalRepository.RunAsync(args, JsonOptions).ConfigureAwait(false);
            case "repo-lifecycle" when args.Length == 4:
                Console.WriteLine(JsonSerializer.Serialize(await V1Lifecycle.RunAsync(args).ConfigureAwait(false), JsonOptions));
                return 0;
            case "ingest-probe" when args.Length == 4:
                return await V1IngestRecoveryProbe.RunAsync(args[1], args[2], args[3]).ConfigureAwait(false);
            case "gc-probe" when args.Length == 4:
                return await V1CollectionProbe.RunAsync(args[1], args[2], args[3]).ConfigureAwait(false);
            case "gc-history" when args.Length == 3:
                Console.WriteLine(JsonSerializer.Serialize(await V1HistoryCost.RunAsync(args[1], args[2]).ConfigureAwait(false), JsonOptions));
                return 0;
            case "gc-cost" when args.Length == 2:
                Console.WriteLine(JsonSerializer.Serialize(await V1RepackCost.RunAsync(args[1]).ConfigureAwait(false), JsonOptions));
                return 0;
            case "gc-join" when args.Length == 3:
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.JoinScale(args), JsonOptions));
                return 0;
            case "gc-mark" when args.Length == 3:
                Console.WriteLine(JsonSerializer.Serialize(V1GarbageMark.Measure(args), JsonOptions));
                return 0;
            case "index-billion" when args.Length == 3:
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.Billion(args), JsonOptions));
                return 0;
            case "repo-series" when args.Length == 7:
                Console.WriteLine(JsonSerializer.Serialize(await V1Series.RunAsync(args).ConfigureAwait(false), JsonOptions));
                return 0;
            case "repo-ingest-trial" when args.Length == 5:
                Console.WriteLine(JsonSerializer.Serialize(await V1IngestContention.RunAsync(args).ConfigureAwait(false), JsonOptions));
                return 0;
            case "repo-append-trial" when args.Length == 5:
                Console.WriteLine(JsonSerializer.Serialize(await V1Publication.RunAsync(args).ConfigureAwait(false), JsonOptions));
                return 0;
            case "repo-publish" or "repo-compact" or "repo-rebuild" or "repo-check" or "repo-reconcile":
                return await V1RepositoryCommands.ExecuteAsync(args, JsonOptions).ConfigureAwait(false);
            case "index-partition" when args.Length == 4:
                int target = int.Parse(args[3], System.Globalization.CultureInfo.InvariantCulture);
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.Partition(args[1], args[2], target), JsonOptions));
                return 0;
            case "index-lifecycle" when args.Length == 6:
                var stages = await V1Segments.LifecycleAsync(args).ConfigureAwait(false);
                Console.WriteLine(JsonSerializer.Serialize(stages, JsonOptions));
                return 0;
            case "index-e2-build" when args.Length == 4:
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.BuildE2(args[1], args[2], args[3]), JsonOptions));
                return 0;
            case "index-http-session" when args.Length == 10:
            case "index-http" when args.Length == 8:
                var http = await V1Segments.HttpAsync(args).ConfigureAwait(false);
                Console.WriteLine(JsonSerializer.Serialize(http, JsonOptions));
                return 0;
            case "index-ranges" when args.Length is >= 9 and <= 11:
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.Ranges(args), JsonOptions));
                return 0;
            case "index-dense" when args.Length == 6:
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.Dense(args), JsonOptions));
                return 0;
            case "index-first" when args.Length == 4:
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.FirstRead(args[1], args[2], args[3]), JsonOptions));
                return 0;
            case "index-reuse" when args.Length == 5:
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.Replay(args[1], args[2], args[3], args[4]), JsonOptions));
                return 0;
            case "index-multilayer" when args.Length == 2:
                Console.WriteLine(JsonSerializer.Serialize(V1Segments.Multilayer(args[1]), JsonOptions));
                return 0;
            case "index-scale" or "index-copies" or "index-fanout" or "index-recover":
                var segments = await V1Segments.RunAsync(args).ConfigureAwait(false);
                Console.WriteLine(JsonSerializer.Serialize(segments, JsonOptions));
                return 0;
            case "index-e2-rebuild" when args.Length >= 4:
            case "index-rebuild" or "index-verify" or "index-delta" or "index-advance" or "index-compact-probe"
                when args.Length >= 2:
                try
                {
                    var status = await V1IndexCommands.RunAsync(args).ConfigureAwait(false);
                    Console.WriteLine(JsonSerializer.Serialize(status, JsonOptions));
                    return 0;
                }
                catch (Exception e) when (e is InvalidDataException or IOException or NotSupportedException
                    or Indexes.IndexLimitException or Packs.PackLimitException or ArgumentException or FormatException)
                {
                    Console.Error.WriteLine($"{cmd}: {e.Message}");
                    return 1;
                }
            case "v1-cache" or "v1-locations" or "v1-batch" or "v1-threshold" or "v1-gaps"
                or "v1-fanout" or "v1-stages" or "v1-ordinals" or "v1-compact" or "v1-layouts" when args.Length == 3:
                var study = await V1Locations.RunAsync(cmd, args[1], args[2]).ConfigureAwait(false);
                Console.WriteLine(JsonSerializer.Serialize(study, JsonOptions));
                return 0;
            case "v1-scale" when args.Length == 4:
                var sample = await V1Scale.RunAsync(args[1], args[2], args[3]).ConfigureAwait(false);
                Console.WriteLine(JsonSerializer.Serialize(sample, JsonOptions));
                return 0;
            case "v1-install-probe" when args.Length == 4:
                return await V1InstallProbe.RunAsync(args[1], args[2], args[3]).ConfigureAwait(false);
            case "v1-verify-lines" when args.Length == 1:
                return await V1Conformance.VerifyLinesAsync().ConfigureAwait(false);
            case "v1-emit" when args.Length == 2:
                return await V1Conformance.EmitAsync(args[1]).ConfigureAwait(false);
            case "v1-reproduce" when args.Length == 3:
                return await V1Conformance.ReproduceAsync(args[1], args[2]).ConfigureAwait(false);
            case "export-cross-lang":
                if (args.Length < 2) return 2;
                await ExportCrossLanguageFixturesAsync(args[1]).ConfigureAwait(false);
                return 0;

            case "pack-size-matrix":
                if (args.Length < 2) return 2;
                int totalMib = GetIntArg(args, "--total-mib", 256);
                int samples = GetIntArg(args, "--samples", 5);
                var matrixResult = await PackSizeMatrixRunner.RunAsync(totalMib, samples).ConfigureAwait(false);
                WriteJson(args[1], matrixResult);
                return 0;

            case "directory-encoding":
                if (args.Length < 2) return 2;
                var dirResult = DirectoryEncodingBench.Run();
                WriteJson(args[1], dirResult);
                return 0;

            case "delta-a0-oracle":
                if (args.Length < 2) return 2;
                var deltaResult = DeltaA0OracleRunner.Run();
                WriteJson(args[1], deltaResult);
                return 0;

            case "r1b4c-overlap":
                if (args.Length < 2) return 2;
                int overlapMib = GetIntArg(args, "--total-mib", 256);
                int overlapSamples = GetIntArg(args, "--samples", 5);
                var overlapResult = await BuildOverlapRunner.RunAsync(overlapMib, overlapSamples).ConfigureAwait(false);
                WriteJson(args[1], overlapResult);
                return 0;

            case "run-all":
                if (args.Length < 2) return 2;
                Directory.CreateDirectory(args[1]);
                await ExportCrossLanguageFixturesAsync(Path.Combine(args[1], "cross-lang")).ConfigureAwait(false);
                WriteJson(Path.Combine(args[1], "pack-size-matrix.json"),
                    await PackSizeMatrixRunner.RunAsync(GetIntArg(args, "--total-mib", 256), GetIntArg(args, "--samples", 5))
                        .ConfigureAwait(false));
                WriteJson(Path.Combine(args[1], "directory-encoding.json"), DirectoryEncodingBench.Run());
                WriteJson(Path.Combine(args[1], "delta-a0-oracle.json"), DeltaA0OracleRunner.Run());
                WriteJson(Path.Combine(args[1], "r1b4c-overlap.json"),
                    await BuildOverlapRunner.RunAsync(GetIntArg(args, "--total-mib", 256), GetIntArg(args, "--samples", 5))
                        .ConfigureAwait(false));
                return 0;

            default:
                Console.Error.WriteLine($"Unknown command: {cmd}");
                return 2;
        }
    }

    private static int GetIntArg(string[] args, string name, int fallback)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (args[i] == name && int.TryParse(args[i + 1], out int parsed))
            {
                return parsed;
            }
        }

        return fallback;
    }

    private static void WriteJson(string path, object value)
    {
        string? dir = Path.GetDirectoryName(Path.GetFullPath(path));
        if (!string.IsNullOrEmpty(dir))
        {
            Directory.CreateDirectory(dir);
        }

        string json = JsonSerializer.Serialize(value, JsonOptions);
        File.WriteAllText(path, json);
        Console.WriteLine($"Wrote {path} ({json.Length} bytes)");
    }

    private static async Task ExportCrossLanguageFixturesAsync(string outDir)
    {
        if (Directory.Exists(outDir))
        {
            Directory.Delete(outDir, recursive: true);
        }

        Directory.CreateDirectory(outDir);
        var rng = new Random(1442026);
        byte[] multiWindow = new byte[2 * 65536 + 137];
        rng.NextBytes(multiWindow);
        byte[] shared = "ChunkShift-cross-lang-shared-chunk-payload!"u8.ToArray();
        byte[] empty = [];
        byte[] small = [0x00, 0x01, 0x7F, 0x80, 0xFF];
        byte[] text = System.Text.Encoding.UTF8.GetBytes(string.Concat(Enumerable.Repeat("versioned config line=42\n", 120)));

        var limits = new RawPackReadLimits(16 * 1024 * 1024, 1024, 1024 * 1024, 4 * 1024 * 1024);
        var specs = new (string FileName, HashSuiteId Suite, byte[][] Chunks)[]
        {
            ("sha256-a.pack-private", HashSuiteIds.Sha256V1, [shared, empty, multiWindow]),
            ("sha256-b.pack-private", HashSuiteIds.Sha256V1, [shared, small, text]),
            ("blake3-a.pack-private", HashSuiteIds.Blake3256V1, [multiWindow, shared, empty]),
            ("blake3-b.pack-private", HashSuiteIds.Blake3256V1, [text, small]),
        };

        var paths = new List<string>();
        foreach (var spec in specs)
        {
            string full = Path.Combine(outDir, spec.FileName);
            await using var fs = new FileStream(full, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            using var writer = new PrivateRawPackWriter(fs,
                new RawPackPolicy(16 * 1024 * 1024, 16 * 1024 * 1024, 1024, 1024 * 1024), spec.Suite);
            foreach (byte[] chunk in spec.Chunks)
            {
                await writer.AppendMemoryAsync(chunk, ComputeKey(chunk, spec.Suite)).ConfigureAwait(false);
            }

            _ = await writer.CompleteAsync().ConfigureAwait(false);
            paths.Add(full);
        }

        RebuiltPhysicalIndex rebuilt = await RawPackRebuilder.RebuildAsync(
            paths, new RawPackRebuildLimits(limits, 16, 64 * 1024 * 1024, 1024)).ConfigureAwait(false);

        var packs = rebuilt.GetPacks();
        var locations = rebuilt.GetLocations();
        var blake3Digests = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var loc in locations)
        {
            if (loc.Key.HashSuite == HashSuiteIds.Blake3256V1)
            {
                blake3Digests[$"{ToHex(loc.PackId.Value)}:{loc.FrameOrdinal}"] = ToHex(loc.Key.ChunkId.Value);
            }
        }

        var manifest = new
        {
            format = "provisional-p0-pre-freeze-not-pack-v1",
            totalPhysicalBytes = rebuilt.TotalPhysicalBytes,
            packs = packs.Select(p => new
            {
                fileName = Path.GetFileName(p.Path),
                packId = ToHex(p.Descriptor.PackId.Value),
                packDigest = ToHex(p.Descriptor.PackDigest.Value),
                suite = p.Descriptor.HashSuite.Value,
                physicalBytes = p.Descriptor.PhysicalBytes,
                frameCount = p.Descriptor.FrameCount,
            }).ToArray(),
            locations = locations.Select(l => new
            {
                suite = l.Key.HashSuite.Value,
                chunkId = ToHex(l.Key.ChunkId.Value),
                packId = ToHex(l.PackId.Value),
                frameOrdinal = l.FrameOrdinal,
                physicalOffset = l.PhysicalOffset,
                rawLength = l.RawLength,
                storedLength = l.StoredLength,
                encoding = l.Encoding,
                crc32c = l.PhysicalChecksum,
            }).ToArray(),
            blake3Digests,
        };

        WriteJson(Path.Combine(outDir, "manifest.json"), manifest);
    }

    internal static ChunkObjectKey ComputeKey(ReadOnlySpan<byte> bytes, HashSuiteId suite)
    {
        using var digest = new ChunkDigest(suite);
        digest.Append(bytes);
        return new ChunkObjectKey(suite, digest.Finish());
    }

    internal static string ToHex(Hash256 hash)
    {
        Span<byte> raw = stackalloc byte[32];
        hash.CopyTo(raw);
        return Convert.ToHexStringLower(raw);
    }

    internal static double Percentile(List<double> sorted, double p)
    {
        if (sorted.Count == 0) return 0;
        double idx = (sorted.Count - 1) * p;
        int lo = (int)Math.Floor(idx);
        int hi = (int)Math.Ceiling(idx);
        if (lo == hi) return sorted[lo];
        return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
    }
}
