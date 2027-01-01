using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift;
using ChunkShift.Primitives;
#if NET10_0_OR_GREATER
using ChunkShift.Patching;
#endif

// Compile this client against each pair. The baseline uses only shipped
// symbols so its binary can also run unchanged after a dependency upgrade.
if (args.Length != 3 || args[0] is not ("produce" or "consume"))
{
    throw new ArgumentException("Expected produce|consume INPUTS ARTIFACTS");
}

bool produce = args[0] == "produce";
string inputs = args[1];
string artifacts = args[2];
foreach (HashSuiteId suite in new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 })
{
    await CheckBoundariesAsync(inputs, suite);
    string directory = Path.Combine(artifacts, suite.Value);
    if (produce)
    {
        Directory.CreateDirectory(directory);
    }

    var manifests = new Dictionary<string, ManifestInfo>();
    foreach (string path in Directory.GetFiles(inputs, "*.bin").Order(StringComparer.Ordinal))
    {
        string name = Path.GetFileNameWithoutExtension(path);
        string csm = Path.Combine(directory, name);
        var chunks = new List<ChunkInfo>();
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        long offset = 0;
        using var source = File.OpenRead(path);
        await ChunkScanner.ScanAsync(source, async (chunk, data, _) =>
        {
            await Task.Yield();
            Require(chunk.Index == chunks.Count && chunk.Length == data.Length &&
                    chunk.Length > 0 && chunk.Offset == offset, "scan sequence");
            digest.AppendData(data.Span);
            chunks.Add(chunk);
            offset += data.Length;
        }, new ChunkScanOptions { HashSuite = suite });
        Require(source.Position == source.Length && offset == source.Length, "source coverage");
        if (name == "mixed-target")
        {
            byte[] data = await File.ReadAllBytesAsync(path);
            using var fragmented = new ShortReads(data);
            int seen = 0;
            await ChunkScanner.ScanAsync(fragmented, (chunk, bytes, _) =>
            {
                ChunkInfo fileChunk = chunks[seen++];
                Require(chunk.Index == fileChunk.Index && chunk.Offset == fileChunk.Offset &&
                        chunk.Length == fileChunk.Length && chunk.Id == fileChunk.Id &&
                        bytes.Span.SequenceEqual(data.AsSpan(checked((int)chunk.Offset), chunk.Length)),
                        "short-read memory scan disagrees with file scan");
                return ValueTask.CompletedTask;
            }, new ChunkScanOptions { HashSuite = suite });
            Require(seen == chunks.Count && fragmented.CanRead, "fragmented scan");
        }

        foreach (bool indexed in new[] { false, true })
        {
            string file = csm + (indexed ? ".indexed.csm" : ".csm");
            ManifestInfo info;
            if (produce)
            {
                source.Position = 0;
                using var output = File.Create(file);
                info = await ChunkManifest.CreateAsync(source, output, new ManifestCreationOptions
                {
                    HashSuite = suite,
                    IncludeBlockIndex = indexed
                });
                Require(output.CanWrite && source.Position == source.Length, "create ownership");
            }
            else
            {
                using var stream = File.OpenRead(file);
                source.Position = 0;
                var verified = await ChunkManifest.VerifyAsync(source, stream);
                Require(verified.IsValid && source.Position == source.Length, "strict verification");
                info = verified.Manifest;

                stream.Position = 0;
                var parsed = await ChunkManifest.VerifyManifestAsync(stream);
                Require(parsed.IsValid && parsed.Manifest.FileDigest == info.FileDigest &&
                        parsed.Manifest.ManifestId == info.ManifestId, "manifest integrity");
                if (name == "pilot-4096")
                {
                    byte[] changed = await File.ReadAllBytesAsync(path);
                    changed[0] ^= 1;
                    using var tampered = new MemoryStream(changed, writable: false);
                    stream.Position = 0;
                    var wrong = await ChunkManifest.VerifyAsync(tampered, stream);
                    Require(!wrong.IsValid && wrong.Failures == ManifestVerificationFailure.Content,
                        "changed content did not fail strict verification");
                }

                stream.Position = 0;
                await using var reader = await ManifestReader.OpenAsync(stream);
                var batch = new ChunkInfo[7];
                int seen = 0;
                int count;
                while ((count = await reader.ReadAsync(batch)) > 0)
                {
                    for (int i = 0; i < count; i++, seen++)
                    {
                        ChunkInfo entry = batch[i];
                        Require(entry.Index == seen && entry.Offset == chunks[seen].Offset &&
                                entry.Length == chunks[seen].Length && entry.Id == chunks[seen].Id,
                                "reader disagrees with scanner");
                    }
                }
                Require(seen == chunks.Count && reader.IsCompleted &&
                        reader.VerificationResult is { IsValid: true }, "reader completion");
            }
            Require(info.HashSuite == suite && info.HasBlockIndex == indexed &&
                    info.ContentLength == source.Length && info.ChunkCount == chunks.Count &&
                    info.PhysicalLength == new FileInfo(file).Length, "manifest metadata");
            if (indexed)
            {
                Require(info.ManifestId == manifests[name].ManifestId &&
                    info.FileDigest != manifests[name].FileDigest, "BIDX identity mismatch");
            }
            manifests[name] = info;
            Emit(new
            {
                kind = "manifest", suite = suite.Value, file = Path.GetFileName(file),
                profile = info.ProfileId.Value, fingerprint = info.ProfileFingerprint.ToString(),
                manifestId = info.ManifestId.ToString(), fileDigest = info.FileDigest.ToHexLower(),
                physicalLength = info.PhysicalLength, contentLength = info.ContentLength,
                chunkCount = info.ChunkCount, cblkCount = info.ChunkBlockCount, hasBidx = info.HasBlockIndex
            });
        }
        Emit(new
        {
            kind = "scan", suite = suite.Value, name, sha256 = Hex(digest.GetHashAndReset()),
            records = chunks.Select(chunk => new { chunk.Offset, chunk.Length, id = chunk.Id.ToString() })
        });
    }

#if NET10_0_OR_GREATER
    foreach (string scenario in manifests.Keys.Where(key => key.EndsWith("-target", StringComparison.Ordinal)))
    {
        string stem = scenario[..^"-target".Length];
        string old = stem + "-base";
        string before = Path.Combine(inputs, old + ".bin");
        string after = Path.Combine(inputs, scenario + ".bin");
        using var baseCsm = File.OpenRead(Path.Combine(directory, old + ".csm"));
        using var targetCsm = File.OpenRead(Path.Combine(directory, scenario + ".indexed.csm"));
        var plan = await ChunkPatch.PlanAsync(baseCsm, targetCsm);
        Require(plan.IsValid && plan.Base.Manifest.ManifestId == manifests[old].ManifestId &&
                plan.Target.Manifest.ManifestId == manifests[scenario].ManifestId &&
                plan.ReusedChunks + plan.MissingChunks == manifests[scenario].ChunkCount &&
                plan.ReusedBytes + plan.MissingBytes == manifests[scenario].ContentLength, "plan");
        if (stem == "mixed")
        {
            Require(plan.ReusedChunks > 5 && plan.MissingChunks > 0, "missing mixed workload");
        }
        Emit(new
        {
            kind = "plan", suite = suite.Value, stem, plan.ReusedChunks, plan.MissingChunks,
            plan.UniqueMissingChunks, plan.ReusedBytes, plan.MissingBytes, plan.UniqueMissingBytes
        });

        foreach (bool delta in new[] { false, true })
        {
            string patch = Path.Combine(directory, stem + (delta ? ".delta.csp" : ".self.csp"));
            baseCsm.Position = targetCsm.Position = 0;
            if (produce)
            {
                using var baseSource = File.OpenRead(before);
                using var targetSource = File.OpenRead(after);
                using var output = File.Create(patch);
                PatchInfo info = delta
                    ? await ChunkPatch.CreateAsync(baseCsm, baseSource, targetCsm, targetSource, output)
                    : await ChunkPatch.CreateAsync(targetCsm, targetSource, output);
                Require(info.TargetManifestId == manifests[scenario].ManifestId &&
                        info.BaseManifestId == (delta ? manifests[old].ManifestId : null) &&
                        info.PhysicalLength == output.Length && info.HashSuite == suite, "patch identities");
                Emit(new
                {
                    kind = "physical", suite = suite.Value, file = Path.GetFileName(patch),
                    info.PhysicalLength, info.PayloadBytes, info.PayloadEntryCount,
                    fileDigest = info.FileDigest.ToHexLower()
                });
            }
            else
            {
                await ApplyChecks.RunAsync(stem, patch, before, after, baseCsm, targetCsm,
                    manifests[scenario], delta);
            }
        }
    }
#endif
}

#if NET10_0_OR_GREATER
if (!produce)
{
    await ApplyChecks.ControlsAsync(Path.Combine(inputs, "controls"));
}
#endif

// Record what the process actually loaded, after running both suites.
string[] dependencies = ["ChunkShift", "ChunkShift.Patching", "Blake3", "ZstdSharp"];
Emit(new
{
    kind = "runtime", tfm = AppContext.TargetFrameworkName,
    runtime = RuntimeInformation.FrameworkDescription, rid = RuntimeInformation.RuntimeIdentifier,
    avx2 = System.Runtime.Intrinsics.X86.Avx2.IsSupported,
    assemblies = AppDomain.CurrentDomain.GetAssemblies()
        .Where(a => dependencies.Contains(a.GetName().Name))
        .Select(a => new
        {
            name = a.GetName().Name, version = a.GetName().Version?.ToString(),
            info = a.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion,
            path = a.Location, sha256 = Hex(SHA256.HashData(File.ReadAllBytes(a.Location)))
        })
});

internal partial class Program
{
    // A valid manifest and exact chunk hashes, but two cuts that the
    // registered profile cannot produce for a 200-byte file.
    private static async Task CheckBoundariesAsync(string inputs, HashSuiteId suite)
    {
        string path = Path.Combine(inputs, "controls", "cuts", suite.Value);
        using var content = File.OpenRead(path + ".bin");
        using var manifest = File.OpenRead(path + ".csm");
        var structural = await ChunkManifest.VerifyManifestAsync(manifest);
        Require(structural.IsValid && structural.Manifest.HashSuite == suite &&
                structural.Manifest.ChunkCount == 2 && structural.Manifest.ContentLength == 200,
                "invalid boundary control");
        manifest.Position = 0;
        var strict = await ChunkManifest.VerifyAsync(content, manifest);
        Require(!strict.IsValid && strict.Failures == ManifestVerificationFailure.Content,
                "VerifyAsync must enforce the profile by default");
#if CURRENT_VERIFY
        // The extra check is additive. The older binary still runs the
        // strict default above in both the baseline and upgraded host.
        content.Position = manifest.Position = 0;
        var slices = await ChunkManifest.VerifyContentIntegrityAsync(content, manifest);
        Require(!structural.ContentBoundariesVerified && strict.ContentBoundariesVerified &&
                slices.IsValid && !slices.ContentBoundariesVerified, "verification modes disagree");
#endif
        Emit(new { kind = "boundary", suite = suite.Value, structural.IsValid, failure = strict.Failures.ToString() });
    }

    private sealed class ShortReads(byte[] data) : MemoryStream(data, writable: false)
    {
        public override ValueTask<int> ReadAsync(Memory<byte> buffer,
            CancellationToken cancellationToken = default) =>
            base.ReadAsync(buffer[..Math.Min(1031, buffer.Length)], cancellationToken);
    }

    internal static void Emit(object row) => Console.WriteLine(JsonSerializer.Serialize(row));

    internal static string Hex(byte[] value) => Convert.ToHexString(value).ToLowerInvariant();

    internal static void Require(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidOperationException(message);
        }
    }
}
