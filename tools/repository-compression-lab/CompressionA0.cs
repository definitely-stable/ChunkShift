using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;
using ZstdSharp;
using ZstdSharp.Unsafe;

namespace ChunkShift.Repository.CompressionLab;

// A0 correctness/size calibration only. Candidate payload spool is NOT Pack v1.
internal static class CompressionA0
{
    private const int MiB = 1024 * 1024;
    private const int MaxChunk = 256 * 1024;
    private const int GroupMetadataBytes = 24;
    private sealed record Group(long Offset, int Stored, int Raw, bool Compressed, int Chunks);
    private sealed record Slice(int Group, int Offset, int Length);

    internal static async Task<int> RunAsync(string suiteName, string path, string expectedHash, string parent)
    {
        Require(suiteName is "sha256" or "blake3", "Unsupported suite.");
        HashSuiteId suite = suiteName == "sha256" ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1;
        string root = Path.Combine(Path.GetFullPath(parent), Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        long length = new FileInfo(path).Length;
        Require(length > 0 && length <= 256L * MiB, "Input outside A0 bounds.");
        int cap = checked((int)(length / (16 * 1024)) + 2);
        var limits = new RawPackReadLimits(128L * MiB, 8192, 8192 * 68, MaxChunk);
        using (var coordinator = new PrivatePackCoordinator(Path.Combine(root, "packs"), 32L * MiB,
            limits, checked(length + 236L * cap), cap))
        {
            using (var source = File.OpenRead(path))
            {
                Require(Convert.ToHexStringLower(SHA256.HashData(source)) == expectedHash, "Source identity mismatch.");
                source.Position = 0;
                await coordinator.BuildDeduplicatedAsync(source, suite, length, cap, cap).ConfigureAwait(false);
            }
            var occurrences = coordinator.GetDirectSequence().GetOccurrences();
            var packs = coordinator.GetPacks();
            var locations = packs.SelectMany(p => p.GetLocations().Select(l =>
                (Location: l, Pack: p.Descriptor.PackId))).ToDictionary(v => v.Location.Key);
            long uniqueBytes = locations.Values.Sum(v => v.Location.Length);
            long baseline = packs.Sum(p => p.Descriptor.PhysicalBytes);
            long metadata = checked(168L * packs.Length + 68L * locations.Count);
            Require(baseline == uniqueBytes + metadata && baseline == coordinator.GetBudget().ReservedBytes,
                "Raw physical accounting mismatch.");
            long actualBytes = Directory.GetFiles(Path.Combine(root, "packs"), "*.pack-private")
                .Sum(p => new FileInfo(p).Length);
            Require(actualBytes == baseline, "Raw file extent mismatch.");

            using (var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256))
            {
                long restored = 0;
                foreach (var occurrence in occurrences)
                {
                    var location = locations[occurrence.Key];
                    byte[] data = await coordinator.ReadFrameAsync(location.Pack, occurrence.Key, occurrence.Length)
                        .ConfigureAwait(false);
                    hash.AppendData(data);
                    restored += data.Length;
                }
                Require(restored == length && Convert.ToHexStringLower(hash.GetHashAndReset()) == expectedHash,
                    "Raw restore failed.");
            }

            Console.WriteLine(JsonSerializer.Serialize(new
            {
                lane = "C0", suite = suiteName, source_sha256 = expectedHash, restore_sha256 = expectedHash,
                logical_bytes = length, logical_occurrences = occurrences.Length, unique_frames = locations.Count,
                unique_payload_bytes = uniqueBytes, pack_count = packs.Length, raw_pack_bytes = baseline,
                actual_payload_bytes = uniqueBytes, modeled_metadata_bytes = metadata,
                modeled_total_bytes = baseline, verdict = "pass"
            }));

            foreach (var (lane, bound, single) in new[] { ("C1", MaxChunk, true), ("C2", MaxChunk, false), ("C3", MiB, false) })
            {
                string spoolPath = Path.Combine(root, lane + ".payload");
                var groups = new List<Group>();
                var slices = new Dictionary<ChunkObjectKey, Slice>();
                using var compressor = new Compressor(3);
                using var decompressor = new Decompressor();
                decompressor.SetParameter(ZSTD_dParameter.ZSTD_d_windowLogMax, 20);
                byte[] buffer = new byte[bound];
                int used = 0, count = 0;
                using (var spool = new FileStream(spoolPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    void FlushGroup()
                    {
                        if (count == 0) return;
                        byte[] encoded = compressor.Wrap(buffer.AsSpan(0, used)).ToArray();
                        bool compressed = encoded.Length < used;
                        int stored = compressed ? encoded.Length : used;
                        groups.Add(new Group(spool.Position, stored, used, compressed, count));
                        if (compressed) spool.Write(encoded);
                        else spool.Write(buffer.AsSpan(0, used));
                        used = 0;
                        count = 0;
                    }

                    foreach (var pack in packs)
                    {
                        foreach (var frame in pack.GetLocations())
                        {
                            int size = checked((int)frame.Length);
                            Require(size > 0 && size <= MaxChunk, "Unexpected frame extent.");
                            if (count != 0 && (single || size > bound - used)) FlushGroup();
                            byte[] data = await coordinator.ReadFrameAsync(pack.Descriptor.PackId, frame.Key, size)
                                .ConfigureAwait(false);
                            Require(data.Length == size, "Frame length mismatch.");
                            data.CopyTo(buffer, used);
                            slices.Add(frame.Key, new Slice(groups.Count, used, size));
                            used += size;
                            count++;
                        }
                        FlushGroup();
                    }
                }
                long payload = new FileInfo(spoolPath).Length;
                Require(payload == groups.Sum(g => (long)g.Stored) && groups.Sum(g => (long)g.Raw) == uniqueBytes
                    && groups.Sum(g => g.Chunks) == locations.Count && slices.Count == locations.Count,
                    "Candidate spool accounting mismatch.");

                // Reopen actual stored bytes, bounded output; verify every logical occurrence.
                using (var spool = File.OpenRead(spoolPath))
                using (var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256))
                {
                    byte[] decoded = new byte[bound];
                    int cached = -1;
                    long restored = 0, coldFetched = 0, coldDecoded = 0, sequentialFetched = 0, sequentialDecoded = 0;
                    var seen = new HashSet<ChunkObjectKey>();
                    foreach (var occurrence in occurrences)
                    {
                        Slice slice = slices[occurrence.Key];
                        Group group = groups[slice.Group];
                        Require(slice.Length == occurrence.Length, "Occurrence length mismatch.");
                        coldFetched += group.Stored;
                        coldDecoded += group.Raw;
                        if (cached != slice.Group)
                        {
                            byte[] stored = new byte[group.Stored];
                            spool.Position = group.Offset;
                            spool.ReadExactly(stored);
                            if (group.Compressed)
                            {
                                Require(decompressor.Unwrap(stored, decoded.AsSpan(0, group.Raw)) == group.Raw,
                                    "Decoded group length mismatch.");
                            }
                            else
                            {
                                Require(group.Stored == group.Raw, "Raw fallback length mismatch.");
                                stored.CopyTo(decoded, 0);
                            }
                            cached = slice.Group;
                            sequentialFetched += group.Stored;
                            sequentialDecoded += group.Raw;
                        }
                        ReadOnlySpan<byte> content = decoded.AsSpan(slice.Offset, slice.Length);
                        using var digest = new ChunkDigest(suite);
                        digest.Append(content);
                        Require(digest.Finish().Value.FixedTimeEquals(occurrence.Key.ChunkId.Value), "Chunk digest mismatch.");
                        hash.AppendData(content);
                        restored += content.Length;
                        seen.Add(occurrence.Key);
                    }
                    Require(restored == length && seen.Count == locations.Count
                        && Convert.ToHexStringLower(hash.GetHashAndReset()) == expectedHash, "Candidate restore failed.");
                    // Keep original raw directory/index charge plus explicit group overhead.
                    // This is a conservative layout model, not serialized candidate metadata.
                    long modeledMetadata = checked(metadata + (long)GroupMetadataBytes * groups.Count);
                    Console.WriteLine(JsonSerializer.Serialize(new
                    {
                        lane, suite = suiteName, source_sha256 = expectedHash, restore_sha256 = expectedHash,
                        logical_bytes = length, logical_occurrences = occurrences.Length, unique_frames = locations.Count,
                        unique_payload_bytes = uniqueBytes, pack_count = packs.Length, raw_pack_bytes = baseline,
                        actual_payload_bytes = payload, modeled_metadata_bytes = modeledMetadata,
                        modeled_total_bytes = checked(payload + modeledMetadata),
                        group_bound = bound, group_count = groups.Count, raw_groups = groups.Count(g => !g.Compressed),
                        cold_fetched_bytes = coldFetched, cold_decoded_bytes = coldDecoded,
                        sequential_fetched_bytes = sequentialFetched, sequential_decoded_bytes = sequentialDecoded,
                        groups = groups.Select(g => new { offset = g.Offset, stored = g.Stored, raw = g.Raw,
                            compressed = g.Compressed, chunks = g.Chunks }), verdict = "pass"
                    }));
                }
                File.Delete(spoolPath);
            }
        }
        using (var source = File.OpenRead(path))
        {
            Require(Convert.ToHexStringLower(SHA256.HashData(source)) == expectedHash, "Source changed after calibration.");
        }
        Directory.Delete(root, recursive: true);
        return 0;
    }

    private static void Require(bool condition, string message)
    {
        if (!condition) throw new InvalidDataException(message);
    }
}
