using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Collection;

// Real create/install failures in private test directories. The checkpoints only
// arrange a conflicting name. The filesystem supplies the error.
public sealed class RecoveryIoTests : IDisposable
{
    private readonly string _parent = Directory.CreateTempSubdirectory("recovery-io-").FullName;
    private string Root => Path.Combine(_parent, "store");

    public void Dispose() => Directory.Delete(_parent, recursive: true);

    private async Task<(RepositoryHead Main, RepositoryHead Archive)> SeedAsync(bool duplicates)
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["main", "archive"]);
        List<PackDescriptor> packs = [];
        for (byte i = 1; i <= (duplicates ? 3 : 1); ++i)
        {
            using var ingest = new PackIngest(Root, new());
            await ingest.AppendAsync(new byte[] { 0 }, Key([0]));
            if (duplicates) await ingest.AppendAsync(new byte[] { i }, Key([i]));
            packs.Add(Assert.Single((await ingest.CompleteAsync()).Packs));
        }
        var store = new RepositoryStore(Root);
        var main = (await store.PublishAsync("main", null, packs)).Head;
        var archive = (await store.PublishAsync("archive", null, packs)).Head;
        await CheckAsync(main, archive, duplicates);
        return (main, archive);
    }

    private async Task CheckAsync(RepositoryHead main, RepositoryHead archive, bool duplicates, bool retried = false)
    {
        var store = new RepositoryStore(Root);
        foreach (var (name, head) in new[] { ("main", main), ("archive", archive) })
        {
            bool updated = name == "main" && retried;
            Assert.Equal(head, store.Head(name));
            using var view = store.Open(name);
            await view.VerifyAsync();
            Assert.Equal(duplicates ? updated ? 4 : 6 : updated ? 3 : 1, view.Root.Locations);
            int keys = duplicates ? 4 : updated ? 3 : 1;
            for (byte i = 0; i < keys; ++i)
                Assert.Equal(new byte[] { i }, await view.ReadAsync(Key([i]), 1));
        }
    }

    [Fact]
    public async Task IndexInstallFailureAfterPackMovesPreservesWinnerAndBothRefsThroughRetry()
    {
        var (main, archive) = await SeedAsync(duplicates: true);
        var originals = Directory.GetFiles(Root, "*.pack").ToDictionary(path => path, File.ReadAllBytes);
        string marker = "";
        var interrupted = new RepositoryStore(Root, checkpoint: phase =>
        {
            if (phase != PublicationPoint.PacksReady) return;
            var stage = Assert.Single(Directory.GetDirectories(Root, "gc-work-*"));
            var index = Assert.Single(Directory.GetDirectories(stage, "idx-*"));
            var target = Path.Combine(Root, Path.GetFileName(index));
            Assert.False(Directory.Exists(target));
            marker = Path.Combine(Directory.CreateDirectory(target).FullName, "winner");
            File.WriteAllBytes(marker, [7]);
        });
        await Assert.ThrowsAnyAsync<IOException>(() => interrupted.RepackAsync(main, collapseAlternates: true));
        Assert.Equal(5, Directory.GetFiles(Root, "*.pack").Length);
        await CheckAsync(main, archive, duplicates: true);

        var store = new RepositoryStore(Root);
        Assert.Equal(new CollectionRecovery(1, 2, 0), await store.RecoverCollectionsAsync());
        Assert.Equal(default, await store.RecoverCollectionsAsync());
        await CheckAsync(main, archive, duplicates: true);
        var next = (await store.RepackAsync(main, collapseAlternates: true)).Head;
        // The archive still selects all original packs, including both retirement candidates.
        Assert.Equal(0, await store.SweepAsync(store.Retire(main)));
        await CheckAsync(next, archive, duplicates: true, retried: true);
        Assert.Equal(new byte[] { 7 }, File.ReadAllBytes(marker));
        foreach (var (name, bytes) in originals) Assert.Equal(bytes, File.ReadAllBytes(name));
    }

    [Fact]
    public async Task ReceiptCreateFailureAfterMoveKeepsUnprovenPackAcrossSuccessfulRetry()
    {
        var (main, archive) = await SeedAsync(duplicates: false);
        string ack = "", orphan = "";
        byte[] intact = [];
        var interrupted = new RepositoryStore(Root, checkpoint: phase =>
        {
            if (phase == PublicationPoint.IngestIntentReady)
            {
                var job = Assert.Single(Directory.GetDirectories(Root, "ingest-work-*"));
                var staged = Assert.Single(Directory.GetFiles(Path.Combine(job, "stage"), "*.pack"));
                orphan = Path.Combine(Root, Path.GetFileName(staged));
                ack = Path.Combine(job, Path.GetFileNameWithoutExtension(staged) + ".ack");
                intact = File.ReadAllBytes(staged);
            }
            if (phase == PublicationPoint.IngestMoved)
            {
                Assert.Equal(intact, File.ReadAllBytes(orphan));
                Assert.False(Directory.Exists(ack));
                Directory.CreateDirectory(ack);
                File.WriteAllBytes(Path.Combine(ack, "obstacle"), [8]);
            }
        });
        static async Task Add(PackIngest ingest, CancellationToken token)
        {
            for (byte i = 1; i <= 2; ++i) await ingest.AppendAsync(new byte[] { i }, Key([i]), token);
        }

        var error = await Record.ExceptionAsync(() => interrupted.PublishManagedIngestAsync("main", main, Add));
        Assert.True(error is IOException or UnauthorizedAccessException);
        await CheckAsync(main, archive, duplicates: false);
        var store = new RepositoryStore(Root);
        Assert.Equal(new IngestRecovery(0, 0, 0, 1), await store.RecoverManagedIngestAsync());
        var obstacle = Path.Combine(ack, "obstacle");
        Assert.Equal(new byte[] { 8 }, File.ReadAllBytes(obstacle));
        File.Delete(obstacle);
        Directory.Delete(ack); // Remove only the test's own obstruction.

        var ambiguous = new IngestRecovery(0, 0, 1, 0);
        Assert.Equal(ambiguous, await store.RecoverManagedIngestAsync());
        await CheckAsync(main, archive, duplicates: false);
        var next = (await store.PublishManagedIngestAsync("main", main, Add)).Head;
        Assert.Equal(ambiguous, await store.RecoverManagedIngestAsync());
        Assert.Equal(ambiguous, await store.RecoverManagedIngestAsync());
        await CheckAsync(next, archive, duplicates: false, retried: true);
        Assert.Equal(intact, File.ReadAllBytes(orphan));
        using var view = store.Open(next);
        Assert.DoesNotContain(view.Root.Packs, p => p.PackId.Value.ToHexLower() == Path.GetFileNameWithoutExtension(orphan));
    }
}
