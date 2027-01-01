using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// For the disposable v1_ingest_recovery_process.py fixture only.
internal static class V1IngestRecoveryProbe
{
    internal static async Task<int> RunAsync(string directory, string mode, string cut)
    {
        string marker = Path.Combine(directory, "ingest-probe.fixture");
        if (mode == "seed")
        {
            PublicationFiles.CreateCollectible(directory, TimeSpan.Zero, ["main", "archive"]);
            using (File.Create(marker)) { }
        }
        if (!File.Exists(marker)) throw new InvalidOperationException("Not an ingest fixture.");
        var store = new RepositoryStore(directory, checkpoint: point =>
        {
            if (point.ToString() == cut) Environment.Exit(73);
        });
        if (mode == "seed")
        {
            using var seed = new PackIngest(directory, new());
            await seed.AppendAsync(new byte[] { 0 }, Key(0)).ConfigureAwait(false);
            var baseline = await seed.CompleteAsync().ConfigureAwait(false);
            await store.PublishAsync("main", null, baseline.Packs).ConfigureAwait(false);
            await store.PublishAsync("archive", null, baseline.Packs).ConfigureAwait(false);
        }
        else if (mode == "recover")
        {
            try
            {
                var report = await store.RecoverManagedIngestAsync().ConfigureAwait(false);
                Console.WriteLine($"{report.Workspaces} {report.ReturnedPacks} {report.Unproven} {report.Unrecognized}");
            }
            catch (IOException) when (cut == "blocked") { return 74; }
            return 0;
        }
        else if (mode is "write" or "writer")
        {
            await store.PublishManagedIngestAsync("main", store.Head("main"), async (ingest, token) =>
            {
                await ingest.AppendAsync(new byte[] { 0 }, Key(0), token).ConfigureAwait(false);
                if (mode == "writer") Hold();
                else
                {
                    await ingest.AppendAsync(new byte[] { 1 }, Key(1), token).ConfigureAwait(false);
                    await ingest.AppendAsync(new byte[] { 2 }, Key(2), token).ConfigureAwait(false);
                }
            }).ConfigureAwait(false);
        }
        else if (mode is not ("reader" or "check")) throw new ArgumentException("Unknown mode.", nameof(mode));

        using var archive = store.Open("archive");
        await archive.VerifyAsync().ConfigureAwait(false);
        if (archive.Root.Locations != 1 || (await archive.ReadAsync(Key(0), 1).ConfigureAwait(false))[0] != 0)
            throw new InvalidDataException("Archive unavailable.");
        using var view = store.Open("main");
        if (mode == "reader") Hold();
        await view.VerifyAsync().ConfigureAwait(false);
        if (view.Root.Locations is not (1 or 3)) throw new InvalidDataException("Invalid logical membership.");
        for (byte i = 0; i < view.Root.Locations; ++i)
        {
            var raw = await view.ReadAsync(Key(i), 1).ConfigureAwait(false);
            if (raw.Length != 1 || raw[0] != i) throw new InvalidDataException("Lost reachable key.");
        }
        Console.WriteLine(view.Root.Locations);
        return 0;
    }

    private static void Hold()
    {
        Console.WriteLine("ready");
        if (Console.ReadLine() == null) throw new EndOfStreamException();
    }

    private static ChunkObjectKey Key(byte value)
    {
        using var digest = new ChunkDigest(HashSuiteIds.Sha256V1);
        digest.Append([value]);
        return new(HashSuiteIds.Sha256V1, digest.Finish());
    }
}
