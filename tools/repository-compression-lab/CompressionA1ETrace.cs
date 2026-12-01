using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

// One independent version stream per invocation. No production reachability or
// GC authority: this is an observed old/new manifest membership experiment.
internal static class CompressionA1ETrace
{
    private sealed record Occurrence(string Key, int Length, string Sha256, int Pack);
    private sealed record Frame(string Key, int Length);
    private sealed record Pack(int Ordinal, long PhysicalBytes, Frame[] Frames);

    internal static async Task<int> RunAsync(string suiteName, string path, string expectedHash, string parent)
    {
        Require(suiteName is "sha256" or "blake3", "Suite.");
        HashSuiteId suite = suiteName == "sha256" ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1;
        string root = Path.Combine(Path.GetFullPath(parent), Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        long length = new FileInfo(path).Length;
        Require(length > 0 && length <= 128L * 1048576, "Version cap.");
        int cap = checked((int)(length / 16384) + 2);
        var limits = new RawPackReadLimits(128L * 1048576, 8192, 8192 * 68, 262144);
        using (var coordinator = new PrivatePackCoordinator(Path.Combine(root, "raw"), 32L * 1048576,
            limits, checked(length + 236L * cap), cap))
        {
            using (var input = File.OpenRead(path))
            {
                Require(Convert.ToHexStringLower(SHA256.HashData(input)) == expectedHash, "Source identity.");
                input.Position = 0;
                await coordinator.BuildDeduplicatedAsync(input, suite, length, cap, cap).ConfigureAwait(false);
            }
            var packs = coordinator.GetPacks();
            Require(packs.Length is > 0 and <= 32, "Pack count.");
            var inventory = packs.Select((p, i) => new Pack(i, p.Descriptor.PhysicalBytes,
                p.GetLocations().Select(f => new Frame(f.Key.ChunkId.Value.ToHexLower(),
                    checked((int)f.Length))).ToArray())).ToArray();
            var locations = packs.SelectMany((p, i) => p.GetLocations().Select(f => (f.Key, Index: i)))
                .ToDictionary(f => f.Key, f => f.Index);
            long physical = inventory.Sum(p => p.PhysicalBytes);
            long uniqueBytes = inventory.Sum(p => p.Frames.Sum(f => (long)f.Length));
            Require(physical == uniqueBytes + 168L * packs.Length + 68L * locations.Count &&
                physical == coordinator.GetBudget().ReservedBytes &&
                physical == Directory.GetFiles(Path.Combine(root, "raw"), "*.pack-private")
                    .Sum(p => new FileInfo(p).Length), "Physical ledger.");
            using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            var rows = new List<Occurrence>();
            long restored = 0;
            foreach (var o in coordinator.GetDirectSequence().GetOccurrences())
            {
                int p = locations[o.Key];
                byte[] data = await coordinator.ReadFrameAsync(packs[p].Descriptor.PackId, o.Key, o.Length)
                    .ConfigureAwait(false);
                Require(data.Length == o.Length, "Occurrence length.");
                hash.AppendData(data);
                restored += data.Length;
                rows.Add(new Occurrence(o.Key.ChunkId.Value.ToHexLower(), data.Length,
                    Convert.ToHexStringLower(SHA256.HashData(data)), p));
            }
            Require(restored == length && Convert.ToHexStringLower(hash.GetHashAndReset()) == expectedHash &&
                rows.Count <= cap && rows.Select(o => o.Key).Distinct(StringComparer.Ordinal).Count() == locations.Count,
                "Version restoration.");
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                suite = suiteName, source_sha256 = expectedHash, logical_bytes = length,
                raw_physical_bytes = physical, unique_bytes = uniqueBytes,
                occurrences = rows, packs = inventory
            }));
        }
        using (var input = File.OpenRead(path))
            Require(Convert.ToHexStringLower(SHA256.HashData(input)) == expectedHash, "Source changed.");
        Directory.Delete(root, recursive: true);
        return 0;
    }

    private static void Require(bool ok, string why)
    {
        if (!ok) throw new InvalidDataException(why);
    }
}
