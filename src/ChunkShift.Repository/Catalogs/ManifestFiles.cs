using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Catalogs;

/// <summary>Preserve exact CSM bytes. Check logical membership in bounded, sorted batches.</summary>
internal static class ManifestFiles
{
    internal static async Task<ManifestDescriptor> InstallAsync(PublicationFiles files, string source,
        long remaining, CancellationToken ct)
    {
        string stage = files.Temp();
        bool owned = false;
        try
        {
            using var input = PublicationFiles.Read(source);
            long size = input.Length;
            if (size > Math.Min(remaining, files.Limits.MaxManifestBytes))
                throw new IndexLimitException("Manifest exceeds its byte budget.");
            using (var output = PublicationFiles.Create(stage))
            {
                owned = true;
                var buffer = new byte[64 << 10];
                for (long left = size; left > 0;)
                {
                    int n = (int)Math.Min(left, buffer.Length);
                    await input.ReadExactlyAsync(buffer.AsMemory(0, n), ct).ConfigureAwait(false);
                    await output.WriteAsync(buffer.AsMemory(0, n), ct).ConfigureAwait(false);
                    left -= n;
                }
                if (input.Length != size) throw new InvalidDataException("Manifest length changed.");
                LocalObjectFile.Flush(output);
            }
            ManifestDescriptor descriptor;
            using (var check = PublicationFiles.Read(stage))
            {
                var result = await ChunkManifest.VerifyManifestAsync(check, ct).ConfigureAwait(false);
                if (!result.IsValid || result.Manifest.PhysicalLength != size)
                    throw new InvalidDataException("Invalid staged CSM.");
                check.Position = 0;
                var digest = await SHA256.HashDataAsync(check, ct).ConfigureAwait(false);
                descriptor = new(result.Manifest.HashSuite, result.Manifest.ManifestId, Hash256.FromBytes(digest), size);
            }
            ct.ThrowIfCancellationRequested();
            string path = files.ManifestPath(descriptor.Digest);
            if (LocalObjectFile.Install(stage, path)) owned = false;
            files.Signal(PublicationPoint.ManifestInstalled);
            using var verify = await OpenAsync(files, descriptor, ct).ConfigureAwait(false);
            return descriptor;
        }
        finally
        {
            if (owned) File.Delete(stage);
        }
    }

    internal static async Task<FileStream> OpenAsync(PublicationFiles files, ManifestDescriptor manifest,
        CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var input = PublicationFiles.Read(files.ManifestPath(manifest.Digest));
        try
        {
            if (input.Length != manifest.Bytes ||
                !Hash256.FromBytes(await SHA256.HashDataAsync(input, ct).ConfigureAwait(false)).FixedTimeEquals(manifest.Digest))
                throw new InvalidDataException("Manifest differs from the retained representation.");
            input.Position = 0;
            return input;
        }
        catch
        {
            input.Dispose();
            throw;
        }
    }

    internal static async Task CheckAsync(PublicationFiles files, ManifestDescriptor manifest, GlobalIndex index,
        HashSet<PackId>? dependencies, CancellationToken ct)
    {
        using var input = await OpenAsync(files, manifest, ct).ConfigureAwait(false);
        using var reader = await ManifestReader.OpenAsync(input, ct).ConfigureAwait(false);
        var chunks = new ChunkInfo[4096];
        var keys = new ChunkObjectKey[chunks.Length];
        var lengths = new int[chunks.Length];
        while (true)
        {
            int n = await reader.ReadAsync(chunks, ct).ConfigureAwait(false);
            if (n == 0) break;
            Array.Sort(chunks, 0, n, ByKey);
            int count = 0;
            for (int i = 0; i < n; ++i)
            {
                var chunk = chunks[i];
                if (count > 0 && keys[count - 1].ChunkId == chunk.Id)
                {
                    if (lengths[count - 1] != chunk.Length)
                        throw new InvalidDataException("Manifest repeats a key with conflicting lengths.");
                    continue;
                }
                keys[count] = new(manifest.Suite, chunk.Id);
                lengths[count++] = chunk.Length;
            }
            int next = 0;
            index.BatchLocate(keys.AsSpan(0, count), (query, hit) =>
            {
                if (query > next || hit.Frame.RawLength != lengths[query])
                    throw new InvalidDataException("Unresolved manifest key or length.");
                if (dependencies != null && dependencies.Add(hit.Pack.PackId) &&
                    dependencies.Count > files.Limits.Index.MaxPacks)
                    throw new IndexLimitException("Too many manifest pack dependencies.");
                next = query + 1;
            }, ct);
            if (next != count) throw new InvalidDataException("Missing manifest key.");
        }
        if (reader.VerificationResult is not { IsValid: true } result ||
            result.Manifest.HashSuite != manifest.Suite || result.Manifest.ManifestId != manifest.Id ||
            result.Manifest.PhysicalLength != manifest.Bytes)
            throw new InvalidDataException("Manifest identity mismatch.");
    }

    private static readonly IComparer<ChunkInfo> ByKey = Comparer<ChunkInfo>.Create(
        static (x, y) => IndexOrder.Compare(x.Id.Value, y.Id.Value));
}
