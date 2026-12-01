using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

internal static class CompressionA1B
{
    private const int MiB = 1048576;
    private sealed record PackRow(int Pack, int Chunks, long RawPayload, long RawPhysical,
        long CandidatePayload, long CandidatePhysical, long CandidateMetadata, int Groups, int RawGroups,
        string Chosen, long ChosenPhysical, string? CandidateSha256);
    private sealed record Counts(long Logical, long Fetched, long Decoded, int Reads, string RestoreSha256);

    internal static async Task<int> RunAsync(string suiteName, string path, string expectedHash, string parent)
    {
        Require(suiteName is "sha256" or "blake3", "Suite.");
        HashSuiteId suite = suiteName == "sha256" ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1;
        string root = Path.Combine(Path.GetFullPath(parent), Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        long length = new FileInfo(path).Length;
        Require(length > 0 && length <= 256L * MiB, "Corpus bound.");
        int cap = checked((int)(length / 16384) + 2);
        var limits = new RawPackReadLimits(128L * MiB, 8192, 8192 * 68, 262144);
        using (var coordinator = new PrivatePackCoordinator(Path.Combine(root, "raw"), 32L * MiB,
            limits, checked(length + 236L * cap), cap))
        {
            using (var source = File.OpenRead(path))
            {
                Require(Convert.ToHexStringLower(SHA256.HashData(source)) == expectedHash, "Source identity.");
                source.Position = 0;
                await coordinator.BuildDeduplicatedAsync(source, suite, length, cap, cap).ConfigureAwait(false);
            }
            var occurrences = coordinator.GetDirectSequence().GetOccurrences();
            var packs = coordinator.GetPacks();
            Require(packs.Length is > 0 and <= 32, "Pack cap.");
            var locations = packs.SelectMany((p, index) => p.GetLocations().Select(l =>
                (Location: l, Pack: index))).ToDictionary(v => v.Location.Key);
            File.WriteAllText(Path.Combine(root, "occurrences.json"), JsonSerializer.Serialize(occurrences.Select(o =>
                new { key = o.Key.ChunkId.Value.ToHexLower(), length = o.Length, pack = locations[o.Key].Pack })));
            long rawPhysical = packs.Sum(p => p.Descriptor.PhysicalBytes);
            long rawPayload = locations.Values.Sum(v => v.Location.Length);
            Require(rawPhysical == rawPayload + 168L * packs.Length + 68L * locations.Count &&
                rawPhysical == coordinator.GetBudget().ReservedBytes &&
                rawPhysical == Directory.GetFiles(Path.Combine(root, "raw"), "*.pack-private").Sum(p => new FileInfo(p).Length),
                "Raw ledger.");
            int[] all = Enumerable.Range(0, occurrences.Length).ToArray();
            int[] random = all.OrderBy(i => unchecked((uint)i * 2654435761u)).Take(64).ToArray();
            using var randomHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            foreach (int i in random)
            {
                var o = occurrences[i];
                var loc = locations[o.Key];
                byte[] data = await coordinator.ReadFrameAsync(packs[loc.Pack].Descriptor.PackId, o.Key, o.Length)
                    .ConfigureAwait(false);
                randomHash.AppendData(data);
            }
            string expectedRandom = Convert.ToHexStringLower(randomHash.GetHashAndReset());

            foreach (var (lane, bound, single) in new[]
            {
                ("C0", 262144, true), ("C1", 262144, true), ("C2", 262144, false), ("C3", MiB, false)
            })
            {
                var readers = new IndexedLabPackReader?[packs.Length];
                var streams = new FileStream?[packs.Length];
                var rows = new List<PackRow>();
                try
                {
                    for (int p = 0; p < packs.Length; p++)
                    {
                        var pack = packs[p];
                        var frames = pack.GetLocations();
                        long raw = frames.Sum(f => f.Length);
                        long physical = pack.Descriptor.PhysicalBytes;
                        Require(physical == raw + 168 + 68L * frames.Length, "Per-pack raw ledger.");
                        if (lane == "C0")
                        {
                            rows.Add(new PackRow(p, frames.Length, raw, physical, raw, physical,
                                physical - raw, frames.Length, frames.Length, "raw", physical, null));
                            continue;
                        }
                        // Bounded by one existing <=32 MiB raw pack; no corpus-wide buffering.
                        var chunks = new List<byte[]>(frames.Length);
                        foreach (var frame in frames)
                        {
                            chunks.Add(await coordinator.ReadFrameAsync(pack.Descriptor.PackId, frame.Key,
                                checked((int)frame.Length)).ConfigureAwait(false));
                        }
                        string file = Path.Combine(root, $"{lane}-{p}.cslab2");
                        IndexedLabPackWriter.Write(file, suite, bound, single, chunks);
                        chunks.Clear();
                        FileStream stream = File.OpenRead(file);
                        streams[p] = stream;
                        var reader = new IndexedLabPackReader(stream, suite);
                        readers[p] = reader;
                        reader.VerifyAll();
                        Require(reader.ChunkCount == frames.Length && reader.RawBytes == raw &&
                            reader.PhysicalBytes == new FileInfo(file).Length &&
                            reader.MetadataBytes == 168L + 68L * frames.Length + 32L * reader.GroupCount,
                            "Candidate ledger.");
                        // All original unique keys are independently located and verified,
                        // even for a rejected candidate whose pack will remain raw.
                        foreach (var f in frames)
                            _ = reader.Read(f.Key.ChunkId.Value.ToHexLower(), checked((int)f.Length), true);
                        reader.ClearCache();
                        stream.Position = 0;
                        string imageSha = Convert.ToHexStringLower(SHA256.HashData(stream));
                        bool choose = reader.PhysicalBytes < physical;
                        rows.Add(new PackRow(p, frames.Length, raw, physical, reader.PayloadBytes,
                            reader.PhysicalBytes, reader.MetadataBytes, reader.GroupCount, reader.RawGroupCount,
                            choose ? "compressed-layout" : "raw", choose ? reader.PhysicalBytes : physical, imageSha));
                        if (!choose)
                        {
                            reader.Dispose();
                            readers[p] = null;
                            stream.Dispose();
                            streams[p] = null;
                        }
                    }

                    async Task<Counts> Restore(int[] order, bool cache)
                    {
                        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
                        long logical = 0, fetched = 0, decoded = 0;
                        foreach (int i in order)
                        {
                            var o = occurrences[i];
                            var loc = locations[o.Key];
                            byte[] data;
                            if (readers[loc.Pack] is { } reader)
                            {
                                var result = reader.Read(o.Key.ChunkId.Value.ToHexLower(), o.Length, cache);
                                data = result.Bytes;
                                fetched += result.Fetched;
                                decoded += result.Decoded;
                            }
                            else
                            {
                                data = await coordinator.ReadFrameAsync(packs[loc.Pack].Descriptor.PackId, o.Key, o.Length)
                                    .ConfigureAwait(false);
                                fetched += data.Length;
                                decoded += data.Length;
                            }
                            hash.AppendData(data);
                            logical += data.Length;
                        }
                        foreach (var reader in readers) reader?.ClearCache();
                        return new Counts(logical, fetched, decoded, order.Length,
                            Convert.ToHexStringLower(hash.GetHashAndReset()));
                    }

                    Counts sequential = await Restore(all, true).ConfigureAwait(false);
                    Counts cold = await Restore(random, false).ConfigureAwait(false);
                    Require(sequential.Logical == length && sequential.RestoreSha256 == expectedHash &&
                        cold.RestoreSha256 == expectedRandom, "Restore oracle.");
                    Console.WriteLine(JsonSerializer.Serialize(new
                    {
                        lane, suite = suiteName, source_sha256 = expectedHash, restore_sha256 = sequential.RestoreSha256,
                        logical_bytes = length, logical_occurrences = occurrences.Length, unique_frames = locations.Count,
                        unique_payload_bytes = rawPayload, pack_count = packs.Length, raw_pack_bytes = rawPhysical,
                        candidate_payload_bytes = rows.Sum(p => p.CandidatePayload),
                        candidate_metadata_bytes = rows.Sum(p => p.CandidateMetadata),
                        candidate_physical_bytes = rows.Sum(p => p.CandidatePhysical),
                        chosen_physical_bytes = rows.Sum(p => p.ChosenPhysical),
                        chosen_compressed_packs = rows.Count(p => p.Chosen == "compressed-layout"),
                        sequential, cold, random_indices = random, packs = rows, verdict = "pass"
                    }));
                }
                finally
                {
                    foreach (var reader in readers) reader?.Dispose();
                    foreach (var stream in streams) stream?.Dispose();
                }
                // Keep bounded private images until the independent Python oracle completes.
            }
        }
        using (var source = File.OpenRead(path))
            Require(Convert.ToHexStringLower(SHA256.HashData(source)) == expectedHash, "Source changed.");
        // The driver independently decodes every image, then removes this private sample root.
        return 0;
    }

    private static void Require(bool ok, string reason)
    {
        if (!ok) throw new InvalidDataException(reason);
    }
}
