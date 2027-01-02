using System.Reflection;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Remote;
using static ChunkShift.Repository.RemoteLab.Channel;

namespace ChunkShift.Repository.RemoteLab;

internal sealed partial class Program(Uri origin)
{
    private static readonly RepositoryLimits Split = new() { Index = new() { MaxSegmentLocations = 1 } };
    private static readonly string Writer = Path.GetFullPath("writer");
    private const int Offset = 13, Length = 257;
    private readonly Grants _reader = new(origin);
    private int _ordinal;
    private int _firstBytes;
    private PackDescriptor _pack;

    private static async Task<int> Main(string[] args)
    {
        if (args is not ["--scope"] || !Console.IsInputRedirected || !Console.IsOutputRedirected) return 2;
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(150));
            Require(!Directory.EnumerateFileSystemEntries(".").Any() && Environment.ProcessorCount == 1);
            string? revision = Environment.GetEnvironmentVariable("CHUNKSHIFT_REMOTE_REVISION");
            Require(revision?.Length == 40);
            foreach (var assembly in new[] { typeof(Program).Assembly, typeof(RemotePublisher).Assembly,
                         typeof(ChunkManifest).Assembly })
            {
                string? version = assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion;
                Require(version != null && version.EndsWith("+" + revision, StringComparison.Ordinal));
            }
            Record("runtime", Environment.Version.Major, Environment.Version.Minor, Environment.Version.Build);
            var origin = await ReadTargetAsync(timeout.Token).ConfigureAwait(false);
            Require(origin.Query.Length == 0 && origin.AbsolutePath.EndsWith('/'));
            await new Program(origin).RunAsync(timeout.Token).ConfigureAwait(false);
            Console.WriteLine("OK");
            return 0;
        }
        catch (Exception error)
        {
            Failure(error);
            return 1;
        }
    }

    // Tell the signer which request budget to enforce before it sees any key.
    private static long Begin(string name)
    {
        Console.WriteLine($"P\t{name}");
        return Start(name);
    }

    private async Task RunAsync(CancellationToken ct)
    {
        var head = await PrepareAsync(ct).ConfigureAwait(false);
        var first = await PublishAsync("publish1", head, null, ct).ConfigureAwait(false);
        var replay = await PublishAsync("replay1", head, null, ct).ConfigureAwait(false);
        Require(first.StrongETag == replay.StrongETag && first.VerifiedBytes == replay.VerifiedBytes);

        using (var cache = Open("full"))
        using (var pin = await AdmitAsync("full", cache, first, ct).ConfigureAwait(false))
            await ReadAsync("baseline", pin, ct).ConfigureAwait(false);

        using (var cache = Open("selected"))
        {
            await RejectReceiptsAsync(cache, first, ct).ConfigureAwait(false);
            using var pin = await AdmitAsync("cold", cache, first, ct).ConfigureAwait(false);
            await RejectScopeAsync(pin, ct).ConfigureAwait(false);
            await ReadAsync("stream", pin, ct).ConfigureAwait(false);
            await RejectVersionAsync(pin, first, ct).ConfigureAwait(false);
        }
        using (var cache = Open("selected"))
        using (var pin = await AdmitAsync("warm", cache, replay, ct).ConfigureAwait(false))
            await ReadAsync("file", pin, ct).ConfigureAwait(false);

        await MoveAsync(first, ct).ConfigureAwait(false);
    }

    private async Task<RepositoryHead> PrepareAsync(CancellationToken ct)
    {
        Phase = "fixture";
        Directory.CreateDirectory(Writer);
        byte[] source = Fixture.Payload(false);
        var suite = HashSuiteIds.Sha256V1;
        using var ingest = new PackIngest(Writer, new() { TargetBytes = 2 << 20 });
        using var input = new MemoryStream(source, writable: false);
        await ChunkScanner.ScanAsync(input, (chunk, bytes, token) =>
            ingest.AppendAsync(bytes, new(suite, chunk.Id), token),
            new ChunkScanOptions { HashSuite = suite }, ct).ConfigureAwait(false);
        var batch = await ingest.CompleteAsync(ct).ConfigureAwait(false);
        _pack = batch.Packs.Single();
        Require(_pack.FrameCount == 6 && batch.Locations.All(l => l.Frame.Encoding == PackEncoding.Raw));
        _firstBytes = batch.Locations.Single(l => l.Frame.Offset == 64).Frame.RawLength;
        Require(Offset + Length < _firstBytes);

        async Task<ManifestInfo> WriteAsync(string name, int count, bool indexed)
        {
            using var bytes = new MemoryStream(source, 0, count, writable: false);
            using var output = File.Create(name);
            return await ChunkManifest.CreateAsync(bytes, output, new()
            {
                IncludeBlockIndex = indexed, HashSuite = suite
            }, ct).ConfigureAwait(false);
        }
        string full = Path.Combine(Writer, "indexed"), prefix = Path.Combine(Writer, "prefix");
        var selected = await WriteAsync(full, source.Length, true).ConfigureAwait(false);
        var other = await WriteAsync(prefix, _firstBytes, false).ConfigureAwait(false);
        Require(selected.HasBlockIndex && selected.ChunkCount == 6 && !other.HasBlockIndex && other.ChunkCount == 1);
        var store = new RepositoryStore(Writer, Split);
        var result = await store.PublishAsync("main", null, [_pack], [full, prefix], ct: ct).ConfigureAwait(false);
        using var view = store.Open(result.Head, ct);
        Require(result.Changed && result.Head.Sequence == 1 && view.Root.Manifests.Count == 2);
        _ordinal = Enumerable.Range(0, 2).Single(i => view.Root.Manifests[i].Id == selected.ManifestId);
        Record("fixture", source.Length, _pack.FrameCount, _pack.PhysicalBytes, _firstBytes,
            selected.PhysicalLength, other.PhysicalLength, _ordinal);
        return result.Head;
    }

    private async Task<RemotePublication> PublishAsync(string phase, RepositoryHead head, RepositoryHead? parent,
        CancellationToken ct)
    {
        long start = Begin(phase);
        var signer = new Grants(origin);
        using var publisher = new RemotePublisher(origin, new(true, true, MaxObjects: 16, MaxBytes: 4 << 20),
            signer.SignAsync, Split);
        var proof = await publisher.PublishAsync(Writer, "main", head, parent, ct).ConfigureAwait(false);
        bool reused = phase == "replay1";
        Require(proof.Receipt != null && proof.Head == head && proof.Verified == 12 && proof.AlreadyCurrent == reused);
        signer.Check(12, reused ? 0 : 12, 2, phase == "publish1" ? 1 : 0, parent == null ? 0 : 1);
        signer.Record(phase, proof.Created, proof.VerifiedBytes, Microseconds(start));
        return proof;
    }

    private RemoteMetadataCache Open(string directory, RemoteObjectGrant? grant = null) =>
        new(Directory.CreateDirectory(directory).FullName, origin, maxBytes: 8 << 20,
            maxFiles: directory == "full" ? 16 : 5, maxPins: 1, limits: Split, grant: grant ?? _reader.SignAsync);

    private Task<RemoteMetadataPin> SelectAsync(RemoteMetadataCache cache, RemotePublication proof, CancellationToken ct) =>
        cache.PinRangeAsync("main", proof, _ordinal, Offset, Length, ct);

    private async Task<RemoteMetadataPin> AdmitAsync(string phase, RemoteMetadataCache cache,
        RemotePublication proof, CancellationToken ct)
    {
        _reader.Reset();
        long start = Begin(phase);
        var pin = phase == "full"
            ? await cache.PinAsync("main", proof.Head, proof.StrongETag, ct).ConfigureAwait(false)
            : await SelectAsync(cache, proof, ct).ConfigureAwait(false);
        try
        {
            Require(pin.Head == proof.Head && pin.Manifests.Count == 2);
            _reader.Check(pin.ImmutableDownloads, 0, 2, 0, 0);
            Record(phase, pin.CacheHits, pin.ImmutableDownloads, _reader.RefGets, pin.MetadataBytesDownloaded,
                Microseconds(start));
            return pin;
        }
        catch
        {
            pin.Dispose();
            throw;
        }
    }

    private static async Task RejectAsync<T>(Func<Task> operation) where T : Exception
    {
        try { await operation().ConfigureAwait(false); }
        catch (T) { return; }
        throw new InvalidDataException("A negative control succeeded.");
    }

    private async Task RejectReceiptsAsync(RemoteMetadataCache cache, RemotePublication proof, CancellationToken ct)
    {
        Begin("guards");
        _reader.Reset();
        foreach (var invalid in new[] { proof with { Receipt = null }, proof with { Head = default },
                     proof with { StrongETag = "\"different\"" } })
            await RejectAsync<ArgumentException>(() => SelectAsync(cache, invalid, ct)).ConfigureAwait(false);
        await RejectAsync<ArgumentException>(() =>
            cache.PinRangeAsync("other", proof, _ordinal, Offset, Length, ct)).ConfigureAwait(false);
        _reader.Check(0, 0, 0, 0, 0);
        Record("guards", 4, _reader.Gets, _reader.RefGets);
    }

    private async Task MoveAsync(RemotePublication first, CancellationToken ct)
    {
        Phase = "rebuild";
        var second = await new RepositoryStore(Writer, Split).RebuildAsync("main", first.Head, ct: ct).ConfigureAwait(false);
        Require(second.Changed && second.Head.Sequence == 2);
        RemotePublication? winner = null;

        async ValueTask<Uri> Interpose(string key, string? condition, CancellationToken token)
        {
            Require(condition == null);
            if (key == Ref && _reader.RefGets == 1 && winner == null)
            {
                _reader.Check(5, 0, 1, 0, 0);
                winner = await PublishAsync("advance2", second.Head, first.Head, token).ConfigureAwait(false);
                Require(first.StrongETag != winner.Value.StrongETag);
                Begin("moved");
            }
            return await _reader.SignAsync(key, condition, token).ConfigureAwait(false);
        }

        using var cache = Open("recovered", Interpose);
        _reader.Reset();
        long start = Begin("moving");
        await RejectAsync<InvalidDataException>(() => SelectAsync(cache, first, ct)).ConfigureAwait(false);
        _reader.Check(5, 0, 2, 0, 0);
        var current = winner ?? throw new InvalidDataException("No ref advanced.");
        Record("moved", _reader.Gets, _reader.RefGets, Microseconds(start));
        cache.Clear();
        Directory.Delete(Writer, recursive: true);

        _reader.Reset();
        start = Begin("stale");
        await RejectAsync<InvalidDataException>(() => SelectAsync(cache, first, ct)).ConfigureAwait(false);
        _reader.Check(0, 0, 1, 0, 0);
        Record("stale", _reader.Gets, _reader.RefGets, Microseconds(start));
        using var pin = await AdmitAsync("current", cache, current, ct).ConfigureAwait(false);
        await ReadAsync("after", pin, ct).ConfigureAwait(false);
    }
}
