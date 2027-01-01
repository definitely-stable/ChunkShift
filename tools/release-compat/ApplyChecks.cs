#if NET10_0_OR_GREATER
using System.Security.Cryptography;
using ChunkShift;
using ChunkShift.Patching;
using static Program;

internal static class ApplyChecks
{
    internal static async Task RunAsync(
        string stem, string patch, string before, string after,
        Stream baseCsm, Stream targetCsm, ManifestInfo target, bool delta)
    {
        string key = $"{target.HashSuite}/{Path.GetFileName(patch)}";
        string success = "valid:" + Digest(after);
        foreach (bool exists in new[] { false, true })
        {
            await ProbeAsync(key, exists, success, async destination =>
            {
                if (delta && exists)
                {
                    File.Copy(before, destination, overwrite: true);
                }

                using var input = File.OpenRead(patch);
                using var source = new FileStream(delta && exists ? destination : before,
                    FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
                baseCsm.Position = 0;
                var result = delta
                    ? await ChunkPatch.ApplyAsync(input, baseCsm, source, destination)
                    : await ChunkPatch.ApplyAsync(input, destination);
                Require(input.CanRead && source.CanRead && baseCsm.CanRead, "caller-owned streams");
                Require(result.Target?.ManifestId == target.ManifestId &&
                        result.Target.FileDigest == target.FileDigest &&
                        result.Target.ContentLength == target.ContentLength, "applied target");
                return result;
            });

            if (stem != "mixed" || !delta)
            {
                continue;
            }

            await ProbeAsync(key + "/missing-base", exists, "verification:BaseMismatch", async destination =>
            {
                using var input = File.OpenRead(patch);
                return await ChunkPatch.ApplyAsync(input, destination);
            });
            await ProbeAsync(key + "/wrong-base", exists, "verification:BaseMismatch", async destination =>
            {
                using var input = File.OpenRead(patch);
                using var source = File.OpenRead(after);
                targetCsm.Position = 0;
                return await ChunkPatch.ApplyAsync(input, targetCsm, source, destination);
            });

            foreach ((int read, bool cancel) in new[] { (1, true), (5, true), (5, false) })
            {
                using var interrupt = new CancellationTokenSource();
                using var source = new InterruptedSource(before, read, cancel ? interrupt : null);
                using var input = File.OpenRead(patch);
                baseCsm.Position = 0;
                await ProbeAsync(key + $"/interrupt-{read}-{cancel}", exists,
                    cancel ? "cancelled" : "io-error", destination =>
                    ChunkPatch.ApplyAsync(input, baseCsm, source, destination, interrupt.Token));
                Require(source.Triggered && source.CanRead && input.CanRead && baseCsm.CanRead,
                        "injected read fault or caller ownership");
            }
        }
    }

    internal static async Task ControlsAsync(string directory)
    {
        foreach (string line in File.ReadLines(Path.Combine(directory, "cases.tsv")))
        {
            string[] fields = line.Split('\t');
            string stem = Path.Combine(directory, fields[0]);
            foreach (bool exists in new[] { false, true })
            {
                await ProbeAsync(fields[0], exists, fields[1], async destination =>
                {
                    using var input = File.OpenRead(stem + ".csp");
                    if (!File.Exists(stem + ".csm"))
                    {
                        return await ChunkPatch.ApplyAsync(input, destination);
                    }
                    using var manifest = File.OpenRead(stem + ".csm");
                    using var source = File.OpenRead(stem + ".bin");
                    return await ChunkPatch.ApplyAsync(input, manifest, source, destination);
                });
            }
        }
    }

    private static async Task ProbeAsync(string name, bool exists, string expected,
        Func<string, Task<PatchApplyResult>> apply)
    {
        DirectoryInfo work = Directory.CreateTempSubdirectory("apply-");
        string path = Path.Combine(work.FullName, "destination");
        byte[] sentinel = "previous destination"u8.ToArray();
        if (exists)
        {
            File.WriteAllBytes(path, sentinel);
        }

        string outcome;
        try
        {
            PatchApplyResult result = await apply(path);
            Require(result.IsApplied == (result.Failures == PatchApplyFailure.None), "apply success flag");
            outcome = result.IsApplied ? "valid:" + Digest(path) : "verification:" + result.Failures;
        }
        catch (InvalidDataException) { outcome = "malformed"; }
        catch (OperationCanceledException) { outcome = "cancelled"; }
        catch (IOException) { outcome = "io-error"; }

        Emit(new { kind = "apply", name, exists, outcome });
        Require(outcome == expected, $"{name} expected {expected}, got {outcome}");
        bool success = outcome.StartsWith("valid:", StringComparison.Ordinal);
        if (!success && exists)
        {
            Require(File.ReadAllBytes(path).AsSpan().SequenceEqual(sentinel), $"{name} replaced destination");
        }
        if (success || exists)
        {
            Require(File.Exists(path), $"{name} lost destination");
            File.Delete(path);
        }
        // Non-recursive deletion fails if a temporary or unexpected output remains.
        work.Delete();
    }

    private static string Digest(string path)
    {
        using var stream = File.OpenRead(path);
        return Hex(SHA256.HashData(stream));
    }

    private sealed class InterruptedSource(string path, int at, CancellationTokenSource? cancel)
        : FileStream(path, FileMode.Open, FileAccess.Read)
    {
        private int _reads;

        public bool Triggered { get; private set; }

        public override ValueTask<int> ReadAsync(Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            if (++_reads == at)
            {
                Triggered = true;
                if (cancel is null)
                {
                    throw new IOException("injected read error");
                }
                cancel.Cancel();
                cancellationToken.ThrowIfCancellationRequested();
            }
            return base.ReadAsync(buffer, cancellationToken);
        }
    }
}
#endif
