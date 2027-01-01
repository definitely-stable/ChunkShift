using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// For the disposable v1_collection_process.py fixture only.
internal static class V1CollectionProbe
{
    internal static async Task<int> RunAsync(string directory, string mode, string cut)
    {
        if (mode == "seed")
        {
            PublicationFiles.CreateCollectible(directory, TimeSpan.Zero, ["main", "archive"]);
            using (File.Create(Path.Combine(directory, "gc-probe.fixture"))) { }
        }
        if (!File.Exists(Path.Combine(directory, "gc-probe.fixture")))
            throw new InvalidOperationException("Not a collection fixture.");
        var store = new RepositoryStore(directory, checkpoint: point =>
        {
            if (point.ToString() == cut) Environment.Exit(73);
        });
        if (mode == "seed")
        {
            var packs = new List<PackDescriptor>();
            for (byte i = 1; i <= 3; ++i)
            {
                using var ingest = new PackIngest(directory, new());
                await ingest.AppendAsync(new byte[] { 0 }, Key(0)).ConfigureAwait(false);
                await ingest.AppendAsync(new byte[] { i }, Key(i)).ConfigureAwait(false);
                packs.Add((await ingest.CompleteAsync().ConfigureAwait(false)).Packs.Single());
            }
            await store.PublishAsync("main", null, packs).ConfigureAwait(false);
            using var archive = new PackIngest(directory, new());
            await archive.AppendAsync(new byte[] { 4 }, Key(4)).ConfigureAwait(false);
            var extra = await archive.CompleteAsync().ConfigureAwait(false);
            await store.PublishAsync("archive", null, extra.Packs).ConfigureAwait(false);
        }
        var head = store.Head("main")!.Value;
        string destination = directory + "-copy";
        if (mode == "migrate")
        {
            var pins = new Dictionary<string, RepositoryHead>
            {
                ["main"] = head,
                ["archive"] = store.Head("archive")!.Value
            };
            await store.MigrateAsync(destination, pins, TimeSpan.Zero).ConfigureAwait(false);
        }
        else if (mode == "check-copy")
        {
            var copy = new RepositoryStore(destination);
            if (copy.Head("main") != head || copy.Head("archive") != store.Head("archive"))
                throw new InvalidDataException("Migration changed a ref.");
            store = copy;
        }
        else if (mode == "repack")
            await store.RepackAsync(head, collapseAlternates: true, runKeys: 1).ConfigureAwait(false);
        else if (mode == "recover")
        {
            try
            {
                var report = await store.RecoverCollectionsAsync().ConfigureAwait(false);
                if (report.Unrecognized != 0) throw new InvalidDataException("Unrecognized workspace.");
                Console.WriteLine(report.Workspaces);
            }
            catch (IOException) when (cut == "blocked") { return 74; }
            return 0;
        }
        else if (mode == "sweep")
        {
            var parent = new PublicationFiles(directory, new(), null).Generation(head).Parent!.Value;
            var ticket = store.Retire(store.Resolve(parent));
            try { Console.WriteLine(await store.SweepAsync(ticket).ConfigureAwait(false)); }
            catch (IOException) when (cut == "blocked") { return 74; }
            return 0;
        }
        else if (mode is "reader" or "writer")
        {
            using IDisposable lease = mode == "reader" ? store.Open(head) : store.BeginWriter();
            Console.WriteLine("ready");
            Console.ReadLine();
            if (lease is RepositoryReadView old) await old.VerifyAsync().ConfigureAwait(false);
            return 0;
        }
        else if (mode is not ("seed" or "check")) throw new ArgumentException("Unknown mode.", nameof(mode));
        using var backup = store.Open("archive");
        await backup.VerifyAsync().ConfigureAwait(false);
        if ((await backup.ReadAsync(Key(4), 1).ConfigureAwait(false))[0] != 4)
            throw new InvalidDataException("Archive unavailable.");
        using var view = store.Open("main");
        await view.VerifyAsync().ConfigureAwait(false);
        for (byte i = 0; i <= 3; ++i)
        {
            var raw = await view.ReadAsync(Key(i), 1).ConfigureAwait(false);
            if (raw.Length != 1 || raw[0] != i) throw new InvalidDataException("Lost reachable key.");
        }
        Console.WriteLine(view.Root.Locations);
        return 0;
    }

    private static ChunkObjectKey Key(byte value)
    {
        using var digest = new ChunkDigest(HashSuiteIds.Sha256V1);
        digest.Append([value]);
        return new(HashSuiteIds.Sha256V1, digest.Finish());
    }
}
