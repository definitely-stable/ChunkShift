using System.Collections.Concurrent;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Remote;
using static ChunkShift.Repository.RemoteLab.Channel;

namespace ChunkShift.Repository.RemoteLab;

// One new process and one initially empty private cache per endpoint cap.
// Only the independently pinned head, ref name, origin and grant channel enter.
internal static class ColdReader
{
    private static readonly string Cache = Path.GetFullPath("metadata");
    private static readonly FetchPolicy Policy = new(Parallelism: 2, GapBytes: 0,
        RequestBytes: 4 << 20, PrimaryOnly: true);

    internal static async Task RunAsync(Uri origin, bool split, CancellationToken ct)
    {
        var line = await Console.In.ReadLineAsync(ct).ConfigureAwait(false);
        if (line is not { Length: 71 } || !line.StartsWith("main\t2\t", StringComparison.Ordinal) ||
            !Hash256.TryParseHexLower(line.AsSpan(7), out var id))
            throw new InvalidDataException("Expected a pinned G2 head.");
        var head = new RepositoryHead(new GenerationId(id), 2);
        int limit = split ? 64 << 10 : Policy.RequestBytes;
        Directory.CreateDirectory(Cache);
        var signer = new Grants(origin);
        // Parallel pack requests share a single request/reply pipe. Serialize just the
        // grant exchange, leaving both HTTP slots available for actual transfers.
        using var gate = new SemaphoreSlim(1, 1);
        async ValueTask<Uri> Sign(string key, string? condition, CancellationToken token)
        {
            Require(condition == null);
            await gate.WaitAsync(token).ConfigureAwait(false);
            try { return await signer.SignAsync(key, condition, token).ConfigureAwait(false); }
            finally { gate.Release(); }
        }

        var attempts = new ConcurrentQueue<HttpRangeAttempt>();
        using var source = HttpRangeSource.ForRepository(origin, Sign, maxConcurrency: 2, maxAttempts: 1,
            maxRangeBytes: limit, observe: attempts.Enqueue);
        foreach (bool warm in new[] { false, true })
        {
            var phase = warm ? "warm" : "cold";
            Phase = phase;
            using var cache = new RemoteMetadataCache(Cache, origin, maxBytes: 8 << 20, maxFiles: 16,
                maxPins: 2, grant: Sign);
            signer.Reset();
            long start = Start(phase);
            using var pin = await cache.PinAsync("main", head, ct: ct).ConfigureAwait(false);
            long elapsed = Microseconds(start);
            Require(pin.Head == head && pin.Manifests.Count == 2 && pin.CacheHits == (warm ? 7 : 0) &&
                pin.ImmutableDownloads == (warm ? 0 : 7));
            signer.Check(pin.ImmutableDownloads, 0, 2, 0, 0);
            long index = warm ? 0 : Directory.EnumerateFiles(Cache, "*", SearchOption.AllDirectories)
                .Where(path => Path.GetExtension(path) is ".gic" or ".gix").Sum(path => new FileInfo(path).Length);
            Record(phase, pin.CacheHits, pin.ImmutableDownloads, signer.RefGets,
                pin.MetadataBytesDownloaded, index, elapsed);

            // Select the forward-only manifest by reading the admitted local CSMs.
            // No writer-supplied manifest id, ordinal, size, pack map or chunk list.
            var (ordinal, length) = await ChooseAsync(pin, ct).ConfigureAwait(false);
            await Restore(warm ? "repeat" : "first", pin, ordinal, length, null).ConfigureAwait(false);
            if (!warm) continue;

            Phase = "seeded";
            using var file = File.OpenRead("first.bin");
            var extents = new List<SeedExtent>();
            var suite = pin.Manifests[ordinal].Suite;
            await ChunkScanner.ScanAsync(file, (chunk, bytes, _) =>
            {
                Require(extents.Count < VerifiedPackSession.WindowRequests);
                extents.Add(new(new(suite, chunk.Id), chunk.Offset, bytes.Length));
                return ValueTask.CompletedTask;
            }, new ChunkScanOptions { HashSuite = suite }, ct).ConfigureAwait(false);
            var input = RestoreInput.FromFile(InputKind.ExistingOutput, file.SafeFileHandle, extents.ToArray());
            await Restore("seeded", pin, ordinal, length, new RestoreInputs([input])).ConfigureAwait(false);
        }

        async Task Restore(string phase, RemoteMetadataPin pin, int ordinal, long length, RestoreInputs? inputs)
        {
            attempts.Clear();
            signer.Reset();
            int previous = source.Requests;
            long bytes = source.ReceivedBytes;
            var reads = new ConcurrentQueue<(Hash256 Pack, long Offset, int Length)>();
            RangeEndpoint Bind(RangePack pack)
            {
                Require(pack.Generation == head.Id.Value);
                var endpoint = source.BindRepositoryPack(pack);
                Require(endpoint.Remote && endpoint.MaxReadBytes == limit && endpoint.Batch == null &&
                    endpoint.Proof == null);
                async ValueTask Track(long offset, long total, Memory<byte> output, CancellationToken token)
                {
                    Require(output.Length > 0 && output.Length <= limit && total == pack.Bytes);
                    await endpoint.Read(offset, total, output, token).ConfigureAwait(false);
                    reads.Enqueue((pack.Id, offset, output.Length));
                }
                return endpoint with { Read = Track };
            }

            long start = Start(phase);
            var result = await pin.ToNewFileAsync(ordinal, 0, length, phase + ".bin", Bind,
                Policy, inputs, ct).ConfigureAwait(false);
            long elapsed = Microseconds(start);
            int calls = source.Requests - previous;
            long received = source.ReceivedBytes - bytes;
            signer.Check(calls, 0, 0, 0, 0);
            Require(result.OutputBytes == length && result.Windows == 1 && result.Occurrences == result.WindowKeys &&
                result.WindowKeys > 0 && result.Authenticated == 0 && result.Rejections == 0 &&
                result.Fetched == received && calls == reads.Count && calls == attempts.Count &&
                calls <= 30 && source.Retries == 0 &&
                attempts.All(x => x is { Number: 1, Parts: 1, Outcome: RangeOutcome.Success,
                    Concurrency: 1 or 2, Limit: 2 }));

            // The chosen fixture has two contiguous Raw prefixes. The independent Python
            // oracle also checks their exact lengths against the control, by cap and phase.
            var spans = new List<long>();
            foreach (var group in reads.GroupBy(r => r.Pack))
            {
                long cursor = 64;
                foreach (var read in group.OrderBy(r => r.Offset))
                {
                    Require(read.Offset == cursor);
                    cursor = checked(cursor + read.Length);
                }
                spans.Add(cursor - 64);
            }
            spans.Sort();
            Require(result.Packs == spans.Count && result.Ranges == spans.Count &&
                spans.Sum() == received && spans.Sum(n => 1 + (n - 1) / limit) == calls);
            if (inputs == null)
                Require(result.InputHits == 0 && received == length && spans.Count == 2);
            else
                Require(result.InputHits == result.WindowKeys && calls == 0 && spans.Count == 0);
            int peak = attempts.Select(a => a.Concurrency).DefaultIfEmpty().Max();
            int mask = attempts.Select((a, i) => (a.Concurrency - 1) << i).Sum();
            Record(phase, limit, length, result.Occurrences, result.WindowKeys, result.InputHits,
                result.Packs, result.Ranges, calls, received, spans.FirstOrDefault(), spans.LastOrDefault(),
                result.Authenticated, peak, mask, elapsed);
        }
    }

    private static async Task<(int Ordinal, long Length)> ChooseAsync(RemoteMetadataPin pin, CancellationToken ct)
    {
        int selected = -1;
        long length = 0;
        for (int i = 0; i < pin.Manifests.Count; ++i)
        {
            var descriptor = pin.Manifests[i];
            using var file = File.OpenRead(Path.Combine(Cache, descriptor.Digest.ToHexLower() + ".csm"));
            var check = await ChunkManifest.VerifyManifestAsync(file, ct).ConfigureAwait(false);
            var info = check.Manifest;
            Require(check.IsValid && info.ManifestId == descriptor.Id && info.PhysicalLength == descriptor.Bytes &&
                info.HashSuite == descriptor.Suite);
            if (info.HasBlockIndex) continue;
            Require(selected == -1);
            selected = i;
            length = info.ContentLength;
        }
        Require(selected >= 0 && length is > 0 and <= VerifiedPackSession.WindowBytes);
        return (selected, length);
    }
}
