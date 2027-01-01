using System.Reflection;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Remote;
using static ChunkShift.Repository.RemoteLab.Channel;

namespace ChunkShift.Repository.RemoteLab;

// The harness supplies a fresh working directory, private pipes and a
// disposable loopback provider. Only scalar counters travel back as data.
internal sealed class Program(Uri origin, Fixture fixture)
{
    private static readonly RemoteWritePolicy Writes = new(ConditionalPut: true, RetainHistory: true,
        MaxObjects: 16, MaxBytes: 4 << 20);
    private readonly Grants _reader = new(origin);

    private static async Task<int> Main(string[] args)
    {
        if (args is not ["--pipe" or "--publish" or "--cold-wide" or "--cold-split"] ||
            !Console.IsInputRedirected || !Console.IsOutputRedirected) return 2;
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(150));
            Require(!Directory.EnumerateFileSystemEntries(".").Any());
            var revision = Environment.GetEnvironmentVariable("CHUNKSHIFT_REMOTE_REVISION");
            Require(revision?.Length == 40);
            foreach (var assembly in new[] { typeof(Program).Assembly, typeof(RemotePublisher).Assembly,
                         typeof(ChunkManifest).Assembly })
            {
                string? version = assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion;
                Require(version != null && version.EndsWith("+" + revision, StringComparison.Ordinal));
            }
            Record("runtime", Environment.Version.Major, Environment.Version.Minor, Environment.Version.Build);
            var target = await ReadTargetAsync(timeout.Token).ConfigureAwait(false);
            Require(target.Query.Length == 0 && target.AbsolutePath.EndsWith('/'));
            if (args[0] is "--cold-wide" or "--cold-split")
                await ColdReader.RunAsync(target, args[0] == "--cold-split", timeout.Token).ConfigureAwait(false);
            else
            {
                var fixture = new Fixture(Directory.GetCurrentDirectory());
                Directory.CreateDirectory(fixture.Writer);
                Directory.CreateDirectory(fixture.Cache);
                var head = await new Program(target, fixture).RunAsync(timeout.Token).ConfigureAwait(false);
                // Ephemeral handoff to the local driver only. Never include a URL, validator or object list.
                if (args[0] == "--publish")
                {
                    Require(head.Sequence == 2);
                    Console.WriteLine($"H\tmain\t2\t{head.Id.Value.ToHexLower()}");
                }
            }
            Console.WriteLine("OK");
            return 0;
        }
        catch (Exception error)
        {
            Failure(error);
            return 1;
        }
    }

    private async Task<RepositoryHead> RunAsync(CancellationToken ct)
    {
        Phase = "fixture";
        var first = await fixture.AppendAsync(null, ct).ConfigureAwait(false);
        var g1 = await PublishAsync("publish1", first.Head, null, 6, 6, ct).ConfigureAwait(false);
        var repeat = await PublishAsync("replay1", first.Head, null, 6, 0, ct).ConfigureAwait(false);
        Require(g1.StrongETag == repeat.StrongETag && g1.VerifiedBytes == repeat.VerifiedBytes);

        using var ranges = new Ranges(origin);
        await ranges.ProbeAsync("probe1", first.Added, ct).ConfigureAwait(false);
        long firstMetadata = g1.VerifiedBytes - first.Added.PhysicalBytes;
        using (var cold = OpenCache())
        using (var pin = await PinAsync(cold, "cold1", g1, 0, 5, firstMetadata, ct).ConfigureAwait(false))
            await ranges.RestoreAsync("stream1", pin, first, 13_003, 121_003, 1, false, ct).ConfigureAwait(false);

        RemotePublication g2;
        Image second;
        int split;
        using (var cache = OpenCache())
        using (var held = await PinAsync(cache, "warm1", g1, 5, 0, 0, ct).ConfigureAwait(false))
        {
            Phase = "fixture";
            var sibling = await fixture.MakeSiblingAsync(first.Head, ct).ConfigureAwait(false);
            second = await fixture.AppendAsync(first.Head, ct).ConfigureAwait(false);
            Require(second.Head != sibling);
            split = checked((int)second.Pieces.First(p => p.Location.PackId == second.Added.PackId).Start);
            int shared = second.Pieces.Count(p => p.Location.PackId == first.Added.PackId);
            Require(split > 50_013 && split < first.Bytes.Length && shared > 0 &&
                shared + second.Added.FrameCount == second.Pieces.Length);
            Record("fixture", first.Bytes.Length, second.Bytes.Length, first.Added.FrameCount, second.Added.FrameCount,
                shared, split, first.Added.PhysicalBytes, second.Added.PhysicalBytes, fixture.SharedMetadataBytes);

            g2 = await RaceAsync(g1, sibling, second.Head, ct).ConfigureAwait(false);
            await RejectStaleWriterAsync(g1.Head, sibling, ct).ConfigureAwait(false);
            fixture.RemoveLocalSources();
            await RejectPinAsync(cache, "stalePin", g1.Head, g1.StrongETag, ct).ConfigureAwait(false);
            await RejectPinAsync(cache, "wrongHead", g1.Head, g2.StrongETag, ct).ConfigureAwait(false);
            await ranges.ProbeAsync("probe2", second.Added, ct).ConfigureAwait(false);

            long delta = g2.VerifiedBytes - first.Added.PhysicalBytes - second.Added.PhysicalBytes -
                fixture.SharedMetadataBytes;
            using var pin = await PinAsync(cache, "delta2", g2, 2, 5, delta, ct).ConfigureAwait(false);
            await ranges.RestoreAsync("file1", held, first, 0, first.Bytes.Length, 1, true, ct).ConfigureAwait(false);
            await ranges.RestoreAsync("file2", pin, second, 0, second.Bytes.Length, 2, true, ct).ConfigureAwait(false);
            await ranges.RestoreAsync("split2", pin, second, 0, second.Bytes.Length, 2, true, ct, limited: true)
                .ConfigureAwait(false);
            await ranges.RejectStaleAsync(held, first, second, ct).ConfigureAwait(false);
        }

        using var warm = OpenCache();
        using var current = await PinAsync(warm, "warm2", g2, 7, 0, 0, ct).ConfigureAwait(false);
        await ranges.RestoreAsync("stream2", current, second, split - 50_013, 159_734, 2, false, ct)
            .ConfigureAwait(false);
        return current.Head;
    }

    private async Task<RemotePublication> PublishAsync(string phase, RepositoryHead candidate, RepositoryHead? parent,
        int objects, int created, CancellationToken ct)
    {
        long start = Start(phase);
        var grants = new Grants(origin);
        using var publisher = new RemotePublisher(origin, Writes, grants.SignAsync);
        var result = await publisher.PublishAsync(fixture.Writer, "main", candidate, parent, ct).ConfigureAwait(false);
        bool reused = created == 0;
        Require(result.Head == candidate && result.AlreadyCurrent == reused && result.Created == created &&
            result.Verified == objects && result.VerifiedBytes > 0);
        grants.Check(objects, reused ? 0 : objects, 2, !reused && parent == null ? 1 : 0, parent == null ? 0 : 1);
        grants.Record(phase, result.Created, result.VerifiedBytes, Microseconds(start));
        return result;
    }

    private async Task<RemotePublication> RaceAsync(RemotePublication first, RepositoryHead sibling,
        RepositoryHead second, CancellationToken ct)
    {
        const string phase = "race";
        long start = Start(phase);
        long siblingBytes = fixture.SiblingBytes(sibling, ct);
        Require(siblingBytes == first.VerifiedBytes);
        var grants = new Grants(origin);
        RemotePublication? winner = null;

        // The sibling has already read G1 and uploaded and verified its
        // immutable closure. Advance the ref before signing its final PUT.
        async ValueTask<Uri> Interpose(string key, string? condition, CancellationToken token)
        {
            if (key == Ref && condition != null)
            {
                Require(winner == null && condition == first.StrongETag && grants.Gets == 6);
                winner = await PublishAsync("advance2", second, first.Head, 9, 6, token).ConfigureAwait(false);
                Phase = phase;
            }
            return await grants.SignAsync(key, condition, token).ConfigureAwait(false);
        }

        using var stale = new RemotePublisher(origin, Writes, Interpose, requestTimeout: TimeSpan.FromSeconds(80));
        try
        {
            await stale.PublishAsync(fixture.Sibling, "main", sibling, first.Head, ct).ConfigureAwait(false);
            throw new InvalidDataException("A losing writer reported success.");
        }
        catch (RemotePublicationConflictException) when (winner != null)
        {
            grants.Check(6, 6, 2, 0, 1);
            Require(winner.Value.StrongETag != first.StrongETag);
            Record(phase, grants.Gets, grants.Creates, grants.RefGets, grants.RefUpdates,
                siblingBytes, Microseconds(start));
            return winner.Value;
        }
    }

    private async Task RejectStaleWriterAsync(RepositoryHead first, RepositoryHead sibling, CancellationToken ct)
    {
        const string phase = "staleWriter";
        long start = Start(phase);
        var grants = new Grants(origin);
        using var stale = new RemotePublisher(origin, Writes, grants.SignAsync);
        try
        {
            await stale.PublishAsync(fixture.Sibling, "main", sibling, first, ct).ConfigureAwait(false);
            throw new InvalidDataException("Stale parent accepted.");
        }
        catch (RemotePublicationConflictException)
        {
            grants.Check(0, 0, 1, 0, 0);
            Record(phase, grants.RefGets, Microseconds(start));
        }
    }

    private RemoteMetadataCache OpenCache() =>
        new(fixture.Cache, origin, maxBytes: 8 << 20, maxFiles: 16, maxPins: 2, grant: _reader.SignAsync);

    private async Task<RemoteMetadataPin> PinAsync(RemoteMetadataCache cache, string phase, RemotePublication expected,
        int hits, int downloads, long bytes, CancellationToken ct)
    {
        long start = Start(phase);
        _reader.Reset();
        var pin = await cache.PinAsync("main", expected.Head, expected.StrongETag, ct).ConfigureAwait(false);
        try
        {
            _reader.Check(downloads, 0, 2, 0, 0);
            Require(pin.Head == expected.Head && pin.CacheHits == hits && pin.ImmutableDownloads == downloads &&
                pin.MetadataBytesDownloaded == bytes + 2 * MetadataHttpSource.RefBytes &&
                pin.Manifests.Count == expected.Head.Sequence);
            long elapsed = Microseconds(start);
            long index = _reader.IndexBytes(fixture.Cache);
            Require(downloads == 0 ? index == 0 : index > 0 && index < bytes);
            Record(phase, hits, downloads, _reader.RefGets, pin.MetadataBytesDownloaded, index, elapsed);
            return pin;
        }
        catch
        {
            pin.Dispose();
            throw;
        }
    }

    private async Task RejectPinAsync(RemoteMetadataCache cache, string phase, RepositoryHead oldHead,
        string validator, CancellationToken ct)
    {
        long start = Start(phase);
        _reader.Reset();
        try
        {
            using var pin = await cache.PinAsync("main", oldHead, validator, ct).ConfigureAwait(false);
        }
        catch (InvalidDataException)
        {
            _reader.Check(0, 0, 1, 0, 0);
            Record(phase, _reader.RefGets, Microseconds(start));
            return;
        }
        throw new InvalidDataException("A stale metadata pin was admitted.");
    }
}
