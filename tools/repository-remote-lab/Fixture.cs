using System.Buffers.Binary;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.RemoteLab.Channel;

namespace ChunkShift.Repository.RemoteLab;

internal readonly record struct Piece(long Start, RebuiltLocation Location);

internal sealed record Image(byte[] Bytes, ManifestInfo Manifest, Piece[] Pieces, PackDescriptor Added,
    RepositoryHead Head)
{
    internal int Ordinal(Remote.RemoteMetadataPin pin)
    {
        int ordinal = Enumerable.Range(0, pin.Manifests.Count)
            .Single(i => pin.Manifests[i].Id == Manifest.ManifestId);
        Require(pin.Manifests[ordinal].Bytes == Manifest.PhysicalLength &&
            pin.Manifests[ordinal].Suite == Manifest.HashSuite);
        return ordinal;
    }
}

internal sealed class Fixture(string root)
{
    private const int SharedPrefix = 512 << 10;
    private readonly Dictionary<ChunkObjectKey, RebuiltLocation> _locations = [];
    internal string Writer { get; } = Path.Combine(root, "writer");
    internal string Sibling { get; } = Path.Combine(root, "sibling");
    internal string Cache { get; } = Path.Combine(root, "cache");
    internal long SharedMetadataBytes { get; private set; }

    internal static byte[] Payload(bool second)
    {
        var data = new byte[SharedPrefix + (second ? (384 << 10) + 31 : 77)];
        Span<byte> counter = stackalloc byte[8];
        Span<byte> digest = stackalloc byte[32];
        for (int i = 0; i < data.Length; i += digest.Length)
        {
            long block = i / digest.Length;
            if (second && i >= SharedPrefix) block += 1L << 32;
            BinaryPrimitives.WriteInt64LittleEndian(counter, block);
            SHA256.HashData(counter, digest);
            digest[..Math.Min(digest.Length, data.Length - i)].CopyTo(data.AsSpan(i));
        }
        return data;
    }

    internal async Task<Image> AppendAsync(RepositoryHead? basis, CancellationToken ct)
    {
        bool first = basis == null;
        var data = Payload(!first);
        string manifest = Path.Combine(Writer, "input");
        ManifestInfo info;
        var suite = HashSuiteIds.Sha256V1;
        using var source = new MemoryStream(data, writable: false);
        using (var output = File.Create(manifest))
            info = await ChunkManifest.CreateAsync(source, output, new()
            {
                HashSuite = suite, IncludeBlockIndex = first
            }, ct).ConfigureAwait(false);
        Require(info.HasBlockIndex == first && info.ContentLength == data.Length);
        source.Position = 0;
        var chunks = new List<(long Offset, ChunkObjectKey Key)>();
        var newKeys = new HashSet<ChunkObjectKey>();
        using var ingest = new PackIngest(Writer, new() { TargetBytes = 2 << 20 });
        await ChunkScanner.ScanAsync(source, (chunk, bytes, token) =>
        {
            var key = new ChunkObjectKey(suite, chunk.Id);
            chunks.Add((chunk.Offset, key));
            return _locations.ContainsKey(key) || !newKeys.Add(key)
                ? ValueTask.CompletedTask : ingest.AppendAsync(bytes, key, token);
        }, new ChunkScanOptions { HashSuite = suite }, ct).ConfigureAwait(false);
        var batch = await ingest.CompleteAsync(ct).ConfigureAwait(false);
        var added = batch.Packs.Single();
        Require(newKeys.Count == added.FrameCount && chunks.Count == info.ChunkCount);
        foreach (var location in batch.Locations)
        {
            Require(location.Frame.Encoding == PackEncoding.Raw && location.PackId == added.PackId);
            _locations.Add(location.Frame.Key, location);
        }
        var pieces = chunks.Select(chunk => new Piece(chunk.Offset, _locations[chunk.Key])).ToArray();
        var result = await new RepositoryStore(Writer).PublishAsync("main", basis, [added],
            [manifest], ct: ct).ConfigureAwait(false);
        File.Delete(manifest);
        Require(result.Changed && result.Rebases == 0 && result.Head.Sequence == (first ? 1 : 2));
        if (first)
        {
            string segment = Directory.EnumerateFiles(Writer, "*.gix", SearchOption.AllDirectories).Single();
            SharedMetadataBytes = info.PhysicalLength + new FileInfo(segment).Length;
        }
        return new(data, info, pieces, added, result.Head);
    }

    // Clone only the local, private G1 fixture to create a different valid
    // successor. The transport never asks the service for an inventory.
    internal async Task<RepositoryHead> MakeSiblingAsync(RepositoryHead first, CancellationToken ct)
    {
        foreach (string file in Directory.EnumerateFiles(Writer, "*", SearchOption.AllDirectories))
        {
            string destination = Path.Combine(Sibling, Path.GetRelativePath(Writer, file));
            Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
            File.Copy(file, destination);
        }
        var other = await new RepositoryStore(Sibling).RebuildAsync("main", first, ct: ct).ConfigureAwait(false);
        Require(other.Changed && other.Head.Sequence == 2);
        return other.Head;
    }

    internal long SiblingBytes(RepositoryHead head, CancellationToken ct)
    {
        var files = new PublicationFiles(Sibling, new(), null);
        using var view = new RepositoryStore(Sibling).Open(head, ct);
        var index = files.Index(view.Generation.IndexSpace);
        var entries = index.OpenCatalog(view.Generation.Catalog, ct).Entries;
        Require(entries.Length == 1 && view.Root.Packs.Count == 1 && view.Root.Manifests.Count == 1);
        return new FileInfo(files.GenerationPath(head.Id)).Length +
            new FileInfo(files.RootPath(view.Generation.Root)).Length +
            new FileInfo(index.PathOf(view.Generation.Catalog)).Length + entries[0].Segment.Bytes +
            view.Root.PhysicalBytes + view.Root.Manifests[0].Bytes;
    }

    internal void RemoveLocalSources()
    {
        Directory.Delete(Writer, recursive: true);
        Directory.Delete(Sibling, recursive: true);
        Require(!Directory.EnumerateFiles(Cache, "*.pack", SearchOption.AllDirectories).Any());
    }
}
