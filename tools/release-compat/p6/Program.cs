#if NET10_0
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Patching;

if (!OperatingSystem.IsLinux() || args.Length != 2)
{
    throw new ArgumentException("Expected controls and an empty output directory on Linux");
}

string controls = args[0];
string work = args[1];
var cases = File.ReadLines(Path.Combine(controls, "cases.tsv"))
    .Select(line => line.Split('\t'))
    .Where(pair => pair[0].EndsWith("-valid", StringComparison.Ordinal) ||
        pair[0].EndsWith("-length", StringComparison.Ordinal) ||
        pair[0].EndsWith("-recut", StringComparison.Ordinal))
    .ToArray();
if (cases.Length != 14)
{
    throw new InvalidDataException($"Expected 14 distinct controls, found {cases.Length}");
}

byte[] previous = "existing output"u8.ToArray();
foreach (bool limited in new[] { false, true })
{
    // Let the CLR start and all 14 cases reach their ordinary verdicts before
    // the launcher limits writes. The limit applies only to this child.
    if (limited)
    {
        var asm = typeof(ChunkPatch).Assembly;
        Emit(new
        {
            kind = "ready", runtime = RuntimeInformation.FrameworkDescription,
            assembly = asm.FullName, path = asm.Location, sha256 = Digest(asm.Location)
        });
        if (Console.ReadLine() != "go")
        {
            throw new InvalidOperationException("The launcher did not install the file size limit.");
        }
    }

    foreach (string[] pair in cases)
    {
        foreach (bool exists in new[] { false, true })
        {
            string name = pair[0];
            string stem = Path.Combine(controls, name);
            string dir = Path.Combine(work, $"{name}-{exists}");
            Directory.CreateDirectory(dir);
            if (Directory.EnumerateFileSystemEntries(dir).Any())
            {
                throw new IOException("Previous output in " + dir);
            }

            string path = Path.Combine(dir, "destination.bin");
            if (exists)
            {
                File.WriteAllBytes(path, previous);
            }
            using var patch = File.OpenRead(stem + ".csp");
            using var manifest = File.Exists(stem + ".csm") ? File.OpenRead(stem + ".csm") : null;
            using var content = File.Exists(stem + ".bin") ? File.OpenRead(stem + ".bin") : null;

            string result;
            string? stack = null;
            bool duringDispose = false;
            try
            {
                var applied = manifest is null
                    ? await ChunkPatch.ApplyAsync(patch, path)
                    : await ChunkPatch.ApplyAsync(patch, manifest, content!, path);
                result = applied.IsApplied ? "valid:" + Digest(path) : "verification:" + applied.Failures;
            }
            catch (ArgumentOutOfRangeException error) when (limited && error.ParamName == "value" &&
                error.StackTrace?.Contains("System.IO.RandomAccess.WriteAtOffset") == true)
            {
                // In .NET 10 on Linux the file size limit is surfaced this way.
                result = error.GetType().Name;
                stack = error.ToString();
                duringDispose = stack.Contains("ChunkShift.Patching.IO.PendingFile.DisposeAsync");
            }

            bool owns = patch.CanRead && (manifest?.CanRead ?? true) && (content?.CanRead ?? true);
            bool original = exists
                ? File.Exists(path) && File.ReadAllBytes(path).AsSpan().SequenceEqual(previous)
                : !File.Exists(path);
            var remaining = Directory.GetFileSystemEntries(dir)
                .Where(file => file != path)
                .Select(file => new { file, size = new FileInfo(file).Length, sha256 = Digest(file) })
                .ToArray();
            if (!limited)
            {
                if (result != pair[1] || !owns || remaining.Length != 0 ||
                    (!result.StartsWith("valid:", StringComparison.Ordinal) && !original))
                {
                    throw new InvalidOperationException($"Warm-up failed for {name}, {result}");
                }
                if (File.Exists(path))
                {
                    File.Delete(path);
                }
                Directory.Delete(dir);
                continue;
            }

            bool passed = duringDispose && owns && original && remaining.Length == 0;
            Emit(new
            {
                kind = "apply", name, exists, result, stack, duringDispose, owns, original, remaining, passed
            });
            if (!passed)
            {
                Environment.ExitCode = 1;
            }
        }
    }
}

static string Digest(string path) =>
    Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(path))).ToLowerInvariant();

static void Emit(object row) => Console.WriteLine(JsonSerializer.Serialize(row));
#else
throw new PlatformNotSupportedException("Patching requires .NET 10.");
#endif
