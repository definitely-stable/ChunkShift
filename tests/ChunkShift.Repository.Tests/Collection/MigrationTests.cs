using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Collection;

public sealed class MigrationTests : IDisposable
{
    private readonly string _parent = Directory.CreateTempSubdirectory("repository-migration-").FullName;
    private readonly byte[] _content = new byte[4096];
    private readonly byte[] _shared = [3, 5, 7];
    private readonly byte[] _private = [11, 13];
    private string Legacy => Path.Combine(_parent, "legacy");
    private string Destination => Path.Combine(_parent, "managed");
    private const string Main = "main";
    private const string Release = "release";

    private sealed record History(RepositoryStore Source, Dictionary<string, RepositoryHead> Heads,
        RepositoryHead First, RepositoryHead Second, PackDescriptor Content, PackDescriptor Shared,
        PackDescriptor Private, PackDescriptor Orphan, string Manifest);

    public void Dispose() => Directory.Delete(_parent, recursive: true);

    private static string PathOf(string root, PackDescriptor pack) =>
        Path.Combine(root, pack.PackId.Value.ToHexLower() + ".pack");

    private async Task<PackDescriptor> WriteAsync(byte[] data)
    {
        using var pack = new PackIngest(Legacy, new() { CompressionLevel = 3 });
        await pack.AppendAsync(data, Key(data));
        return Assert.Single((await pack.CompleteAsync()).Packs);
    }

    private async Task<History> SeedAsync()
    {
        Directory.CreateDirectory(Legacy);
        var source = new RepositoryStore(Legacy);
        var content = await WriteAsync(_content);
        var shared = await WriteAsync(_shared);
        var extra = await WriteAsync(_private);
        var manifest = Path.Combine(_parent, "input.csm");
        using (var input = new MemoryStream(_content))
        using (var output = File.Create(manifest))
            await ChunkManifest.CreateAsync(input, output, new() { HashSuite = Sha });
        var first = (await source.PublishAsync(Main, null, [content], [manifest])).Head;
        var second = (await source.PublishAsync(Main, first, [shared, extra])).Head;
        // A fresh index namespace makes the previous projection historical only.
        var current = (await source.RebuildAsync(Main, second)).Head;
        var release = (await source.PublishAsync(Release, null, [content, shared], [manifest])).Head;
        var orphan = await WriteAsync([99]);
        return new(source, new() { [Main] = current, [Release] = release }, first, second,
            content, shared, extra, orphan, manifest);
    }

    [Fact]
    public async Task MigrationPreservesExactHistoryWithoutImportingOrphansOrSharingMutableFiles()
    {
        var history = await SeedAsync();
        using var pinned = history.Source.Open(history.First);
        await history.Source.MigrateAsync(Destination, history.Heads, TimeSpan.Zero);
        var managed = new RepositoryStore(Destination);
        foreach (var (name, head) in history.Heads)
            Assert.Equal(head, managed.Head(name));
        await Assert.ThrowsAnyAsync<InvalidOperationException>(() => managed.PublishAsync("unregistered", null, []));
        Assert.Null(managed.Head("unregistered"));
        Assert.Equal(PublicationStatus.Historical, managed.Reconcile(Main, history.First));
        Assert.Equal(PublicationStatus.Historical, managed.Reconcile(Main, history.Second));
        Assert.False(File.Exists(PathOf(Destination, history.Orphan)));
        Assert.True(File.Exists(PathOf(Legacy, history.Orphan)));
        Assert.False(File.Exists(Path.Combine(Legacy, "collection.guard")));
        await pinned.VerifyAsync();
        Assert.Equal(_content, await pinned.ReadAsync(Key(_content), _content.Length));

        foreach (var head in history.Heads.Values.Append(history.First).Append(history.Second))
        {
            using var source = history.Source.Open(head);
            using var copy = managed.Open(head);
            Assert.Equal(source.Generation, copy.Generation);
            Assert.Equal(source.Root.Packs.ToArray(), copy.Root.Packs.ToArray());
            Assert.Equal(source.Root.Manifests.ToArray(), copy.Root.Manifests.ToArray());
            await copy.VerifyAsync();
            using var manifest = await copy.OpenManifestAsync(0);
            using var bytes = new MemoryStream();
            await manifest.CopyToAsync(bytes);
            Assert.Equal(await File.ReadAllBytesAsync(history.Manifest), bytes.ToArray());
        }

        // An offline copy must be independent of subsequent source damage.
        Corrupt(PathOf(Legacy, history.Content));
        using var first = managed.Open(history.First);
        await first.VerifyAsync();
        Assert.Equal(_content, await first.ReadAsync(Key(_content), _content.Length));
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public async Task ImportedSharedPackSurvivesUntilEveryRefLeavesItsRetentionWindow(int keep)
    {
        var history = await SeedAsync();
        using var legacy = history.Source.Open(Main);
        await history.Source.MigrateAsync(Destination, history.Heads, TimeSpan.Zero, keepGenerations: keep);
        var managed = new RepositoryStore(Destination);
        var main = history.Heads[Main];
        var release = history.Heads[Release];
        var replacement = await managed.RepackAsync(Main, main, manifestsOnly: true);
        if (keep == 2)
        {
            Assert.Equal(0, await managed.SweepAsync(managed.Retire(Main, main)));
            await managed.RebuildAsync(Main, replacement.Head);
        }

        Assert.Equal(1, await managed.SweepAsync(managed.Retire(Main, main)));
        Assert.False(File.Exists(PathOf(Destination, history.Private)));
        Assert.True(File.Exists(PathOf(Destination, history.Shared)));
        using (var retained = managed.Open(Release))
        {
            Assert.Equal(release, retained.Generation.Head);
            Assert.Equal(_shared, await retained.ReadAsync(Key(_shared), _shared.Length));
        }
        var update = await managed.RepackAsync(Release, release, manifestsOnly: true);
        if (keep == 2)
        {
            Assert.Equal(0, await managed.SweepAsync(managed.Retire(Release, release)));
            using (var retained = managed.Open(release)) await retained.VerifyAsync();
            await managed.RebuildAsync(Release, update.Head);
        }

        Assert.Equal(1, await managed.SweepAsync(managed.Retire(Release, release)));
        Assert.False(File.Exists(PathOf(Destination, history.Shared)));
        foreach (var name in history.Heads.Keys)
        {
            using var copy = managed.Open(name);
            await copy.VerifyAsync();
            Assert.Equal(_content, await copy.ReadAsync(Key(_content), _content.Length));
        }
        // Deleting a migrated file must not invalidate any original reader.
        await legacy.VerifyAsync();
        Assert.Equal(_private, await legacy.ReadAsync(Key(_private), _private.Length));
        Assert.Equal(_shared, await legacy.ReadAsync(Key(_shared), _shared.Length));
    }

    private static void Corrupt(string path)
    {
        var bytes = File.ReadAllBytes(path);
        bytes[bytes.Length / 2] ^= 1;
        File.WriteAllBytes(path, bytes);
    }

    [Theory]
    [InlineData("omitted-ref")]
    [InlineData("missing-ref")]
    [InlineData("stale-head")]
    [InlineData("missing-parent")]
    [InlineData("missing-pack")]
    [InlineData("corrupt-csm")]
    [InlineData("corrupt-pack")]
    [InlineData("corrupt-history-index")]
    [InlineData("corrupt-current-index")]
    public async Task IncompleteInventoryOrDamagedSourceCannotPublishADestination(string fault)
    {
        var history = await SeedAsync();
        var heads = history.Heads;
        switch (fault)
        {
            case "omitted-ref": heads.Remove(Release); break;
            case "missing-ref": File.Delete(Path.Combine(Legacy, "ref-release.head")); break;
            case "stale-head": heads[Main] = history.Second; break;
            case "missing-parent": File.Delete(Path.Combine(Legacy, history.First.Id.Value.ToHexLower() + ".gen")); break;
            case "missing-pack": File.Delete(PathOf(Legacy, history.Shared)); break;
            case "corrupt-csm": Corrupt(Assert.Single(Directory.GetFiles(Legacy, "*.csm"))); break;
            case "corrupt-pack": Corrupt(PathOf(Legacy, history.Private)); break;
            case "corrupt-history-index":
            case "corrupt-current-index":
                using (var view = history.Source.Open(fault == "corrupt-history-index" ? history.First : heads[Main]))
                {
                    var path = Path.Combine(Legacy, "idx-" + view.Generation.IndexSpace.ToHexLower());
                    var index = new IndexStore(path);
                    var id = view.Generation.Catalog;
                    Corrupt(fault == "corrupt-history-index"
                        ? index.PathOf(id)
                        : index.PathOf(index.OpenCatalog(id).Entries[0].Segment.Id));
                }
                break;
            default: throw new ArgumentOutOfRangeException(nameof(fault));
        }

        var error = await Record.ExceptionAsync(() => history.Source.MigrateAsync(Destination, heads, TimeSpan.Zero));
        Assert.True(error is IOException or InvalidOperationException or InvalidDataException or ArgumentException);
        Assert.False(Directory.Exists(Destination));
        Assert.False(File.Exists(Path.Combine(Legacy, "collection.guard")));
    }

    [Fact]
    public async Task CancelledMigrationCannotPublishAndRetryCannotOverwriteAnExistingDirectory()
    {
        var history = await SeedAsync();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            history.Source.MigrateAsync(Destination, history.Heads, TimeSpan.Zero, ct: new(true)));
        Assert.False(Directory.Exists(Destination));
        Directory.CreateDirectory(Destination);
        string sentinel = Path.Combine(Destination, "sentinel");
        await File.WriteAllTextAsync(sentinel, "keep");
        var error = await Record.ExceptionAsync(() =>
            history.Source.MigrateAsync(Destination, history.Heads, TimeSpan.Zero));
        Assert.True(error is IOException or InvalidOperationException or ArgumentException);
        Assert.Equal(sentinel, Assert.Single(Directory.GetFileSystemEntries(Destination)));
        Assert.Equal("keep", await File.ReadAllTextAsync(sentinel));
        foreach (var name in history.Heads.Keys)
        {
            using var original = history.Source.Open(name);
            await original.VerifyAsync();
        }
    }

    [Theory]
    [InlineData("changed-head")]
    [InlineData("extra-ref")]
    [InlineData("occupied")]
    [InlineData("cancel")]
    public async Task ChangesAtFinalHandoffCannotPublishOrReplaceDestination(string fault)
    {
        var history = await SeedAsync();
        using var cancel = new CancellationTokenSource();
        var store = new RepositoryStore(Legacy, checkpoint: cut =>
        {
            if (cut != PublicationPoint.MigrationStaged) return;
            switch (fault)
            {
                case "changed-head":
                    File.WriteAllBytes(Path.Combine(Legacy, "ref-main.head"),
                        CatalogGeneration.EncodeRef(Main, history.Second));
                    break;
                case "extra-ref":
                    File.WriteAllBytes(Path.Combine(Legacy, "ref-new.head"),
                        CatalogGeneration.EncodeRef("new", history.First));
                    break;
                case "occupied": Directory.CreateDirectory(Destination); break;
                case "cancel": cancel.Cancel(); break;
            }
        });
        var error = await Record.ExceptionAsync(() =>
            store.MigrateAsync(Destination, history.Heads, TimeSpan.Zero, ct: cancel.Token));
        if (fault == "cancel") Assert.IsAssignableFrom<OperationCanceledException>(error);
        else Assert.IsAssignableFrom<IOException>(error);
        if (fault == "occupied") Assert.Empty(Directory.GetFileSystemEntries(Destination));
        else Assert.False(Directory.Exists(Destination));
        Assert.Empty(Directory.GetDirectories(_parent).Except([Legacy, Destination]));
    }

    [Fact]
    public async Task ManagedMigrationCannotWeakenExistingPolicyOrSkipHistory()
    {
        var history = await SeedAsync();
        var grace = TimeSpan.FromMinutes(1);
        await history.Source.MigrateAsync(Destination, history.Heads, grace, 2);
        var managed = new RepositoryStore(Destination);
        string next = Path.Combine(_parent, "next");
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            managed.MigrateAsync(next, history.Heads, grace, 1));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            managed.MigrateAsync(next, history.Heads, TimeSpan.Zero, 2));
        var limited = new RepositoryStore(Destination, new() { MaxHistory = 2 });
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            limited.MigrateAsync(next, history.Heads, grace, 2));
        Assert.False(Directory.Exists(next));
        await managed.MigrateAsync(next, history.Heads, grace, 2);
        using var restored = new RepositoryStore(next).Open(history.First);
        await restored.VerifyAsync();
    }
}
