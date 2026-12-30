#if NET10_0
using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift;
using ChunkShift.Patching;
using ChunkShift.Primitives;

internal static partial class Program
{
    private static async Task<Session> PatchingAsync(
        string root, string directory, string work, HashSuiteId suite, int repeat)
    {
        string before = Path.Combine(root, "runtime-10.0.8.dll");
        string after = Path.Combine(root, "runtime-10.0.16.dll");
        string patch = Path.Combine(directory, "input.csp");
        string target = Path.Combine(directory, "output.dll");
        var (baseBytes, old) = await ManifestAsync(before, suite, false);
        var (targetBytes, expected) = await ManifestAsync(after, suite, true);
        using var baseCsm = new MemoryStream(baseBytes, false);
        using var targetCsm = new MemoryStream(targetBytes, false);
        PatchPlan plan = await ChunkPatch.PlanAsync(baseCsm, targetCsm);
        Check(plan.IsValid && plan.Base.Manifest.ManifestId == old.ManifestId
            && plan.Target.Manifest.ManifestId == expected.ManifestId &&
            plan.ReusedChunks + plan.MissingChunks == expected.ChunkCount &&
            plan.ReusedBytes + plan.MissingBytes == expected.ContentLength, "plan");
        bool delta = work.EndsWith("-delta", StringComparison.Ordinal);
        var results = new Result[repeat];

        async Task<PatchInfo> Make(Stream sink)
        {
            using var source = File.OpenRead(after);
            using var manifest = new MemoryStream(targetBytes, false);
            if (!delta)
            {
                return await ChunkPatch.CreateAsync(manifest, source, sink);
            }
            using var original = File.OpenRead(before);
            using var control = new MemoryStream(baseBytes, false);
            return await ChunkPatch.CreateAsync(control, original, manifest, source, sink);
        }

        PatchInfo? info = null;
        if (work != "plan")
        {
            using var output = File.Create(patch);
            info = await Make(output);
            Check(info.TargetManifestId == expected.ManifestId &&
                info.BaseManifestId == (delta ? old.ManifestId : null) &&
                info.PhysicalLength == output.Length && info.HashSuite == suite, "patch preparation");
        }

        async Task Run(int count)
        {
            for (int n = 0; n < count; n++)
            {
                using var control = new MemoryStream(baseBytes, false);
                if (work == "plan")
                {
                    using var next = new MemoryStream(targetBytes, false);
                    var current = await ChunkPatch.PlanAsync(control, next);
                    Check(current.IsValid && current.ReusedChunks == plan.ReusedChunks &&
                        current.ReusedBytes == plan.ReusedBytes && current.UniqueMissingBytes == plan.UniqueMissingBytes
                        && current.UniqueMissingChunks == plan.UniqueMissingChunks &&
                        current.Target.Manifest.ManifestId == expected.ManifestId, "plan drift");
                    results[n] = new Result(true, baseBytes.Length + targetBytes.Length, 0,
                        expected.ChunkCount, old.ManifestId.Value, expected.ManifestId.Value, 0);
                }
                else if (work.StartsWith("make-", StringComparison.Ordinal))
                {
                    using var sink = new Sink();
                    long start = Stopwatch.GetTimestamp();
                    var actual = await Make(sink);
                    Check(actual.TargetManifestId == expected.ManifestId &&
                        actual.BaseManifestId == info!.BaseManifestId && actual.PhysicalLength == sink.Length &&
                        actual.FileDigest == info.FileDigest && actual.PhysicalLength == info.PhysicalLength,
                        "unexpected encoding");
                    results[n] = new Result(true, expected.ContentLength, sink.Length,
                        expected.ChunkCount, expected.ManifestId.Value, actual.FileDigest, sink.First - start);
                }
                else
                {
                    using var input = File.OpenRead(patch);
                    PatchApplyResult applied;
                    if (delta)
                    {
                        using var original = File.OpenRead(before);
                        applied = await ChunkPatch.ApplyAsync(input, control, original, target);
                    }
                    else
                    {
                        applied = await ChunkPatch.ApplyAsync(input, target);
                    }
                    Check(applied.IsApplied && applied.Target?.ManifestId == expected.ManifestId
                        && applied.Target.FileDigest == expected.FileDigest &&
                        applied.Target.ContentLength == expected.ContentLength, "apply");
                    results[n] = new Result(true, expected.ContentLength, expected.ContentLength,
                        expected.ChunkCount, expected.ManifestId.Value, expected.FileDigest, 0);
                }
            }
        }

        bool apply = work.StartsWith("apply-", StringComparison.Ordinal);
        void Validate()
        {
            if (apply)
            {
                using var actual = File.OpenRead(target);
                using var original = File.OpenRead(after);
                Check(SHA256.HashData(actual).SequenceEqual(SHA256.HashData(original)), "wrong target");
                Check(Directory.GetFiles(directory).Length == 2, "staging file left behind");
            }
        }

        int warm = work == "plan" && repeat >= 128 ? 64 : 1;
        async Task Warm()
        {
            await Run(warm);
            Validate();
            Array.Clear(results);
        }

        return new Session(Warm, () => PreRead(apply ? [before, patch] : [before, after]),
            () => Run(repeat), results, Validate, () => new
            {
                plan.ReusedBytes, plan.ReusedChunks, plan.MissingBytes, plan.MissingChunks,
                plan.UniqueMissingChunks, plan.UniqueMissingBytes, expected.ContentLength,
                mode = work == "plan" ? "plan" : delta ? "delta" : "self",
                patchBytes = info?.PhysicalLength, patchDigest = info?.FileDigest.ToHexLower(),
                actualDestination = apply ? "existing" : null, warm,
            });
    }
}
#endif
