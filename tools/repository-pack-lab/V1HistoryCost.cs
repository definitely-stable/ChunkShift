using System.Diagnostics;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// Identical on-disk inputs for old and new assemblies. Never sweep the fixture.
internal static class V1HistoryCost
{
    internal static async Task<object> RunAsync(string directory, string mode)
    {
        if (mode == "seed")
        {
            if (Directory.Exists(directory)) throw new IOException("Use a fresh lab directory.");
            Directory.CreateDirectory(directory);
        }
        else if (mode != "measure" || !File.Exists(Path.Combine(directory, "history.fixture")))
            throw new ArgumentException("Expected seed or an existing lab fixture.");

        var results = new List<object>();
        foreach (var (shape, count) in new[] { ("single", 1), ("independent", 8), ("fork", 8),
            ("staggered", 32), ("shared", 64), ("maximum", 256) })
        {
            string root = Path.Combine(directory, shape);
            if (mode == "seed")
            {
                await SeedAsync(root, shape, count).ConfigureAwait(false);
                continue;
            }

            var store = new RepositoryStore(root);
            var first = store.Head("main")!.Value;
            while (first.Sequence > 1)
            {
                using var generation = store.Open(first);
                first = store.Resolve(generation.Generation.Parent!.Value);
            }
            var ticket = store.Retire(first);
            var expected = (await ticket.CandidatesAsync(default).ConfigureAwait(false)).Values.Single();
            using (var original = store.Open(first))
            using (var retained = store.Open("main"))
                if (expected != original.Root.Packs.Except(retained.Root.Packs).Single())
                    throw new InvalidDataException("Incorrect retired pack.");

            var samples = new List<object>();
            for (int i = 0; i < 3; ++i)
            {
                long before = GC.GetTotalAllocatedBytes(true);
                long start = Stopwatch.GetTimestamp();
                var victims = await ticket.CandidatesAsync(default).ConfigureAwait(false);
                double ms = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                long allocated = GC.GetTotalAllocatedBytes(true) - before;
                if (victims.Values.Single() != expected) throw new InvalidDataException("Retirement changed.");
                samples.Add(new { ms, allocated });
            }
            results.Add(new { shape, count, victim = expected.PackId.Value.ToHexLower(), samples });
        }
        if (mode == "seed")
        {
            using var marker = File.Create(Path.Combine(directory, "history.fixture"));
        }
        return results;
    }

    private static async Task SeedAsync(string root, string shape, int count)
    {
        string[] names = ["main", .. Enumerable.Range(1, count - 1).Select(i => $"ref-{i}")];
        PublicationFiles.CreateCollectible(root, TimeSpan.Zero, names, 3);
        var store = new RepositoryStore(root);
        var packs = new List<PackDescriptor>();
        var suite = HashSuiteIds.Sha256V1;
        for (int n = 0; n < 2; ++n)
        {
            var random = new Random(12);
            using var ingest = new PackIngest(root, new());
            byte[] data = new byte[4096];
            for (int i = 0; i < 8; ++i)
            {
                random.NextBytes(data);
                using var digest = new ChunkDigest(suite);
                digest.Append(data);
                await ingest.AppendAsync(data, new(suite, digest.Finish())).ConfigureAwait(false);
            }
            packs.Add((await ingest.CompleteAsync().ConfigureAwait(false)).Packs.Single());
        }
        var first = (await store.PublishAsync("main", null, packs).ConfigureAwait(false)).Head;
        var current = (await store.RepackAsync(first, collapseAlternates: true)).Head;
        current = (await store.RebuildAsync("main", current).ConfigureAwait(false)).Head;
        var previous = (await store.RebuildAsync("main", current).ConfigureAwait(false)).Head;
        var latest = (await store.RebuildAsync("main", previous).ConfigureAwait(false)).Head;
        using var retained = store.Open(latest);
        for (int i = 1; i < names.Length; ++i)
        {
            string name = names[i];
            if (shape == "independent")
            {
                var branch = (await store.PublishAsync(name, null, retained.Root.Packs).ConfigureAwait(false)).Head;
                branch = (await store.RebuildAsync(name, branch).ConfigureAwait(false)).Head;
                await store.RebuildAsync(name, branch).ConfigureAwait(false);
                continue;
            }
            // Offline fixture only. Model imported named pins without overwriting a ref.
            var pin = shape == "fork" || shape == "staggered" && i % 2 == 1 ? previous : latest;
            using (var file = PublicationFiles.Create(Path.Combine(root, $"ref-{name}.head")))
                file.Write(CatalogGeneration.EncodeRef(name, pin));
            if (shape == "fork") await store.RebuildAsync(name, pin).ConfigureAwait(false);
        }
    }
}
