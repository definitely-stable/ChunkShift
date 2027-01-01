using BenchmarkDotNet.Running;
using ChunkShift.Benchmarks.Lab;
using ChunkShift.Benchmarks.Lab.Prefreeze;
using ChunkShift.Benchmarks.PatchLab;
using ChunkShift.Benchmarks.VerifyLab;

namespace ChunkShift.Benchmarks;

internal static class Program
{
    public static int Main(string[] args)
    {
        if (args.Length == 0)
        {
            PrintUsage();
            return 2;
        }

        string mode = args[0];

        if (string.Equals(mode, "micro", StringComparison.OrdinalIgnoreCase))
        {
            BenchmarkSwitcher.FromAssembly(typeof(Program).Assembly).Run(args[1..]);
            return 0;
        }

        if (string.Equals(mode, "lab", StringComparison.OrdinalIgnoreCase))
        {
            return LabRunner.Run(args[1..]);
        }

        if (string.Equals(mode, "compare", StringComparison.OrdinalIgnoreCase))
        {
            return LabDeterminismComparer.Run(args[1..]);
        }

        if (string.Equals(mode, "cdc-mean-audit", StringComparison.OrdinalIgnoreCase))
        {
            return CdcMeanMatchAudit.Run(args[1..]);
        }

        if (string.Equals(mode, "f08", StringComparison.OrdinalIgnoreCase))
        {
            return BoundaryScanHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g2c4-target", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG2c4Target.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g2c3-runtime", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG2c3TieringHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g2c2-gate", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG2c2GateHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g2c2-consume", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG2c1MultiblockHarness.RunGated(args[1..]);
        }

        if (string.Equals(mode, "core011-g2c1-consume", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG2c1MultiblockHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g2c-build", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG2cProductHarness.Build(args[1..]);
        }

        if (string.Equals(mode, "core011-g2c-measure", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG2cProductHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g1j2h1-profiles", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG1j2hProfileHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g1j2f-profiles", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG1j2fProfileHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g1j2-plan-build", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG1j2PlanHarness.Build(args[1..]);
        }

        if (string.Equals(mode, "core011-g1j2-plan-consume", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG1j2PlanHarness.Consume(args[1..]);
        }

        if (string.Equals(mode, "core011-g1j1-build", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG1jIsolatedHarness.Build(args[1..]);
        }

        if (string.Equals(mode, "core011-g1j1-consume", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG1jIsolatedHarness.Consume(args[1..]);
        }

        if (string.Equals(mode, "csm-range", StringComparison.OrdinalIgnoreCase))
        {
            return CsmRangeHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-csm-multiblock", StringComparison.OrdinalIgnoreCase))
        {
            return CsmMultiblockMetadataHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g1i-buckets", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG1iPoolProbe.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-g1h-bucket", StringComparison.OrdinalIgnoreCase))
        {
            return CsmG1hPoolProbe.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-csm-product", StringComparison.OrdinalIgnoreCase))
        {
            return CsmProductAmdahlHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-csm-gc", StringComparison.OrdinalIgnoreCase))
        {
            return CsmGcConcurrencyHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-attribution", StringComparison.OrdinalIgnoreCase))
        {
            return ScannerAttributionHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-scan", StringComparison.OrdinalIgnoreCase))
        {
            return ScannerIoBaselineHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-scan002", StringComparison.OrdinalIgnoreCase))
        {
            return Scan002BenchmarkHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-scan-advsimd", StringComparison.OrdinalIgnoreCase))
        {
            return AdvSimdBenchmarkHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-scan006", StringComparison.OrdinalIgnoreCase))
        {
            return Scan006BenchmarkHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core011-scan007", StringComparison.OrdinalIgnoreCase))
        {
            return Scan007BenchmarkHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "core-boundary-source", StringComparison.OrdinalIgnoreCase))
        {
            return BoundarySourceBenchmarkHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "amdahl", StringComparison.OrdinalIgnoreCase))
        {
            return AmdahlHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "prefreeze", StringComparison.OrdinalIgnoreCase))
        {
            return PrefreezeRunner.Run(args[1..]);
        }

        if (string.Equals(mode, "chunks", StringComparison.OrdinalIgnoreCase))
        {
            return ChunkDumpHarness.Run(args[1..]);
        }

        if (string.Equals(mode, "patch-lab", StringComparison.OrdinalIgnoreCase))
        {
            // Timings from an unoptimized library build would be evidence of
            // nothing; a solution build can leave a referenced project in Debug.
            foreach (System.Reflection.Assembly measured in new[]
            {
                typeof(ChunkManifest).Assembly,
                typeof(ChunkShift.Patching.ChunkPatch).Assembly,
            })
            {
                if (measured.GetCustomAttributes(typeof(System.Diagnostics.DebuggableAttribute), false)
                    is [System.Diagnostics.DebuggableAttribute { IsJITOptimizerDisabled: true }])
                {
                    Console.Error.WriteLine($"patch-lab refuses to measure an unoptimized {measured.GetName().Name}.");
                    return 1;
                }
            }

            return PatchLabRunner.Run(args[1..]);
        }

        if (string.Equals(mode, "verify-lab", StringComparison.OrdinalIgnoreCase))
        {
            if (typeof(ChunkManifest).Assembly.GetCustomAttributes(typeof(System.Diagnostics.DebuggableAttribute), false)
                is [System.Diagnostics.DebuggableAttribute { IsJITOptimizerDisabled: true }])
            {
                Console.Error.WriteLine("verify-lab refuses to measure an unoptimized ChunkShift.");
                return 1;
            }

            return VerifyLabRunner.Run(args[1..]);
        }

        PrintUsage();
        return 2;
    }

    private static void PrintUsage()
    {
        Console.WriteLine("ChunkShift benchmark lab");
        Console.WriteLine("  micro [BenchmarkDotNet options]");
        Console.WriteLine("  core011-g2c-build --dir <fixture> --size-mib <1|8> --suite <blake3|sha256> --bidx <true|false>");
        Console.WriteLine("  core011-g2c-measure --dir <fixture> --operation <create|manifest-verify|enumerate> --variant <baseline|stage64|stage256> --output <json> --rounds <1..6> --repetitions <1..12>");
        Console.WriteLine("  lab --corpus <manifest.json> --experiments <experiments.json> --output <result.json> [--isolate | --only <id>]");
        Console.WriteLine("  compare --left <lab.json> --right <lab.json> [--allow-unversioned]");
        Console.WriteLine("  cdc-mean-audit --run <lab.json> --plan <plan.json> --output <audit.json>");
        Console.WriteLine("  f08 --variant <name> --target <bytes> [--seconds 5] [--warmup-seconds 3] [--perf-ctl <fifo> --perf-ack <fifo>]");
        Console.WriteLine("  amdahl [--target <bytes>]... [--rounds 3] [--seconds 2] [--warmup-seconds 2]");
        Console.WriteLine("  core011-scan --output <pilot.json> [--size-mib 16] [--rounds 3] [--run-id <id>]");
        Console.WriteLine("  core011-scan-advsimd [--rounds 20] [--warmup 48] [--output <result.json>] [--run-id <id>] [--no-e2e]");
        Console.WriteLine("  core-boundary-source [--rounds 9] [--mem-rounds 11] [--large-rounds 7] [--output <json>] [--skip-mf]");
        Console.WriteLine("  core011-attribution --output <data.json> [--size-mib 16] [--warmups 4] [--rounds 5] [--run-id <id>]");
        Console.WriteLine("  core011-g1j2-plan-build --fixture-dir <pair> --run-id <id>");
        Console.WriteLine("  core011-g1j2-plan-consume --fixture-dir <pair> --run-id <id> --output <json>");
        Console.WriteLine("  core011-g1j1-build --output-dir <fixture> --size-mib <1|8|384> --suite <blake3|sha256> --bidx <true|false> --run-id <id>");
        Console.WriteLine("  core011-g1j1-consume --fixture-dir <fixture> --workers <1|4|16> --rounds 2 --repetitions 2 --run-id <id> --output <json>");
        Console.WriteLine("  core011-g1h-bucket --output <pool-bucket.json>");
        Console.WriteLine("  core011-g1i-buckets --output <pool-buckets.json>");
        Console.WriteLine("  csm-range <10000|1000000|100000000> <rounds 1..5> [indexed]");
        Console.WriteLine("  core011-csm-product --operation <verify-pair|plan|create|apply> --size-mib <1|8> --rounds 5 --repetitions 4 --run-id <id> --output <json>");
        Console.WriteLine("  core011-csm-gc --operation <create|manifest-verify|enumerate|content-verify> --suite <blake3|sha256> --bidx <true|false> --workers <1|4|16> --repetitions 2 --rounds 2 --size-mib 8 --output <result.json>");
        Console.WriteLine("  core011-csm-multiblock --operation <manifest-verify|enumerate> --size-mib 384 --min-chunks 4097 --workers <1|4|16> --rounds 2 --repetitions 4 --suite <blake3|sha256> --bidx <true|false> --output <result.json>");
        Console.WriteLine("  prefreeze --plan <plan.json> --output <result.json> [--markdown <summary.md>] [--lane <name>] [--real <real-corpus.json>] [--no-synthetic]");
        Console.WriteLine("  prefreeze validate-real --real <real-corpus.json> [--plan <plan.json>] [--lock-output <corpus-lock.json>]");
        Console.WriteLine("  chunks --list <list.tsv>");
        Console.WriteLine("  patch-lab run --corpus <root> --lane <name> --output <file.json> [--families <id,...>] [--workers <n>] [--apply-repeats <n>] [--no-apply] [--run-id <id>] [--work <dir>]");
        Console.WriteLine("  patch-lab memory --corpus <root> --output <file.json> [--min-bytes <n>] [--families <id,...>] [--run-id <id>] [--work <dir>] [--lane <name>]");
        Console.WriteLine("  patch-lab apply-check <prepare|time|concurrent|memory> --corpus <root> [--work <dir>] [--output <file.json>] [--repetition <r>] [--run-id <id>]");
        Console.WriteLine("  patch-lab enc005-g2 sample --corpus <root> --output <sample.json> --source-commit <sha> [--work <dir>]");
        Console.WriteLine("  patch-lab enc005-g2 oracle --corpus <root> --sample <sample.json> --output <oracle.json> --source-commit <sha> --run-id <id> [--work <dir>]");
        Console.WriteLine("  patch-lab gap h0 --corpus <root> --output <file.json> --source-commit <sha> --run-id <id> [--work <dir>]");
        Console.WriteLine("  patch-lab gap g1 --corpus <root> --lane <G1-B1-R64|G1-B4-R256|G1-B8-R512|G1-B32-R2048> --dataset-role <calibration|evaluation> --output <index.json> --detail-dir <dir> --source-commit <sha> --run-id <id> [--shard-count <n> --shard-index <i>] [--work <dir>]");
        Console.WriteLine("  patch-lab gap g1-aggregate --corpus <root> --shard-root <dir> --shard-count <n> --dataset-role <calibration|evaluation> --lane <G1-B1-R64|G1-B4-R256|G1-B8-R512|G1-B32-R2048> --output <index.json> --detail-dir <dir> --source-commit <sha> --run-id <id> [--work <dir>]");
        Console.WriteLine("  patch-lab gap g1-memory --corpus <root> --index <index.json> --detail-dir <dir> --lane <G1-B1-R64|G1-B4-R256|G1-B8-R512|G1-B32-R2048> --output <memory.json> --source-commit <sha> --run-id <id> --platform <name> [--min-bytes 1048576] [--work <dir>]");
        Console.WriteLine("  patch-lab gap g3 --corpus <root> --dataset-role <calibration|evaluation> --output <index.json> --detail-dir <dir> --source-commit <sha> --run-id <id> [--work <dir>]");
        Console.WriteLine("  patch-lab gap g4 --corpus <root> --inventory <g4.json> --dataset-role <calibration|evaluation> --output <index.json> --detail-dir <dir> --source-commit <sha> --run-id <id> --lzma <liblzma> [--work <dir>]");
        Console.WriteLine("  patch-lab gap g4-selftest --lzma <pinned-lib-lzma>");
        Console.WriteLine("  patch-lab gap inventory --corpus <root> --g4-output <file.json> --g5-structural-output <file.json> --run-output <file.json> --source-commit <sha> --run-id <id> [--work <dir>]");
        Console.WriteLine("  patch-lab gap finalize-inventory --corpus <root> --g4 <file.json> --g5-structural <file.json> --puffin-locator <file.json> --evidence-dir <dir> --source-commit <sha> --run-id <id> [--work <dir>]");
        Console.WriteLine("  verify-lab oracle --output <file.json> [--fixtures <dir>] [--quick] [--scratch <dir>]");
        Console.WriteLine("  verify-lab prepare --dir <dir> [--workloads S1,SL,T] [--corpus <root>] [--work <dir>] [--smoke]");
        Console.WriteLine("  verify-lab run --dir <dir> --oracle <oracle.json> --output <run.json> --platform <name> [--commit <sha>] [--run-id <id>] [--samples <n>]");
        Console.WriteLine("  verify-lab decide --runs <file.json,...> --oracles <file.json,...> --commit <sha> --output <file.json> [--markdown <file.md>] [--smoke]");
    }
}
