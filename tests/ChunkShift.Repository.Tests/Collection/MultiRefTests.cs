using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Collection;

public sealed class MultiRefTests : IDisposable
{
    private readonly string _parent = Directory.CreateTempSubdirectory("gc-refs-").FullName;
    private string Root => Path.Combine(_parent, "store");
    private string Guard => Path.Combine(Root, "collection.guard");
    public void Dispose() => Directory.Delete(_parent, true);

    private async Task<PackDescriptor> WriteAsync(byte value)
    {
        byte[] bytes = [value];
        using var pack = new PackIngest(Root, new());
        await pack.AppendAsync(bytes, Key(bytes));
        return Assert.Single((await pack.CompleteAsync()).Packs);
    }

    [Fact]
    public async Task ReintroducingPackOnAnotherRefInvalidatesReceipt()
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["beta", "alpha"]);
        var store = new RepositoryStore(Root);
        var old = (await store.PublishAsync("alpha", null, [await WriteAsync(1), await WriteAsync(1)])).Head;
        var current = (await store.RepackAsync("alpha", old, collapseAlternates: true)).Head;
        Assert.Throws<FileNotFoundException>(() => store.Retire("alpha", old));
        Assert.Throws<InvalidOperationException>(() => store.BeginWriter());
        var other = (await store.PublishAsync("beta", null, [await WriteAsync(2)])).Head;
        var ticket = store.Retire("alpha", old);
        PackDescriptor removed;
        using (var prior = store.Open(old))
        using (var active = store.Open(current))
            removed = Assert.Single(prior.Root.Packs.Except(active.Root.Packs));

        await store.PublishAsync("beta", other, [removed]);
        await Assert.ThrowsAsync<PublicationConflictException>(() => store.SweepAsync(ticket));
        Assert.Equal(0, await store.SweepAsync(store.Retire("alpha", old)));
        using var restored = store.Open("beta");
        await restored.VerifyAsync();
        Assert.Equal(new byte[] { 1 }, await restored.ReadAsync(Key([1]), 1));
    }

    [Fact]
    public async Task DamageOnUnrelatedRefPreventsDeletion()
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["main", "backup"]);
        var store = new RepositoryStore(Root);
        var old = (await store.PublishAsync("main", null, [await WriteAsync(1), await WriteAsync(1)])).Head;
        await store.RepackAsync(old, collapseAlternates: true);
        var unique = await WriteAsync(2);
        await store.PublishAsync("backup", null, [unique]);
        var receipt = store.Retire(old);
        File.Delete(Path.Combine(Root, unique.PackId.Value.ToHexLower() + ".pack"));
        await Assert.ThrowsAnyAsync<IOException>(() => store.SweepAsync(receipt));
        using var prior = store.Open(old);
        await prior.VerifyAsync();
    }

    [Fact]
    public void ExistingVersionOneGuardStillProtectsOnlyMain()
    {
        Directory.CreateDirectory(Root);
        var image = new byte[52];
        "CSGC0001"u8.CopyTo(image);
        BinaryPrimitives.WriteInt32LittleEndian(image.AsSpan(16), 2);
        SHA256.HashData(image.AsSpan(0, 20), image.AsSpan(20));
        File.WriteAllBytes(Guard, image);
        var store = new RepositoryStore(Root);
        using var pin = store.BeginWriter();
        Assert.Throws<InvalidOperationException>(() => store.BeginWriter("extra"));
    }

    [Theory]
    [InlineData(20, 0)]
    [InlineData(20, 1)]
    [InlineData(21, 2)]
    [InlineData(22, 255)]
    [InlineData(23, 255)]
    [InlineData(23, 'b')]
    [InlineData(23, 'c')]
    public void RejectsNonCanonicalInventoryWithValidDigest(int offset, int value)
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["b", "a"]);
        var bytes = File.ReadAllBytes(Guard);
        bytes[offset] = (byte)value;
        SHA256.HashData(bytes.AsSpan(0, bytes.Length - 32), bytes.AsSpan(bytes.Length - 32));
        File.WriteAllBytes(Guard, bytes);
        Assert.Throws<InvalidDataException>(() => new RepositoryStore(Root).BeginWriter("b"));
    }

    [Fact]
    public void InventoryIsBoundedUniqueAndNonempty()
    {
        Assert.Throws<ArgumentException>(() => PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, []));
        Assert.Throws<ArgumentException>(() => PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["a", "a"]));
        var all = Enumerable.Range(0, 257).Select(i => $"ref-{i}").ToArray();
        Assert.Throws<ArgumentException>(() => PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, all));
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, all[..256]);
        using var pin = new RepositoryStore(Root).BeginWriter("ref-255");
    }
}
