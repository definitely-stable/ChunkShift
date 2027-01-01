using System.Buffers.Binary;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.OverlapLab;

internal static class Program
{
    private const string Name = "main";
    private static readonly RepositoryLimits Limits = new() { Index = new() { SortRows = 512 } };
    private static readonly PackIngestOptions Options = new() { CompressionLevel = 1 };

    private static async Task Main(string[] args)
    {
        if (args is not [var command, var root, "sha" or "blake", "50" or "100", "0" or "1" or "2" or "3"])
            throw new ArgumentException("Expected role path sha|blake 50|100 writer.");
        var suite = args[2] == "sha" ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1;
        using var clock = new Meter();
        object outcome = command switch
        {
            "seed" => await SeedAsync(clock, root, suite).ConfigureAwait(false),
            "writer" => await PublishAsync(clock, root, suite, args[3] == "50", args[4][0] - '0').ConfigureAwait(false),
            "cut" => await InterruptAsync(clock, root, suite).ConfigureAwait(false),
            "recover" => await RecoverAsync(clock, root, suite).ConfigureAwait(false),
            _ => throw new ArgumentException("Unknown role.")
        };
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            outcome, phases = clock.Phases, peakRss = clock.Peak, pid = Environment.ProcessId,
            runtime = Environment.Version.ToString()
        }));
    }

    private static byte[] Payload(int id)
    {
        Span<byte> block = stackalloc byte[8];
        BinaryPrimitives.WriteInt32LittleEndian(block, id);
        byte[] raw = new byte[128];
        if ((id & 1) == 0)
        {
            for (int i = 0; i < raw.Length; i += 4) block[..4].CopyTo(raw.AsSpan(i));
        }
        else
        {
            for (int i = 0; i < 4; i++)
            {
                BinaryPrimitives.WriteInt32LittleEndian(block[4..], i);
                SHA256.HashData(block, raw.AsSpan(i * 32));
            }
        }
        return raw;
    }

    private static ChunkObjectKey Key(HashSuiteId suite, byte[] raw) => new(suite, ChunkDigest.Hash(suite, raw));

    private static async Task AddAsync(PackIngest ingest, HashSuiteId suite, IEnumerable<int> ids, CancellationToken ct)
    {
        foreach (int i in ids)
        {
            var bytes = Payload(i);
            await ingest.AppendAsync(bytes, Key(suite, bytes), ct).ConfigureAwait(false);
        }
    }

    private static async Task RequireLeaseRefusalAsync(RepositoryStore store)
    {
        try
        {
            await store.RecoverManagedIngestAsync().ConfigureAwait(false);
        }
        catch (IOException e) when (e.Message == "Collection lease unavailable, errno 11.")
        {
            return; // Linux EWOULDBLOCK only.
        }
        throw new InvalidDataException("A recovery operation bypassed an active lease.");
    }

    private static async Task<object> SeedAsync(Meter clock, string root, HashSuiteId suite)
    {
        PublicationFiles.CreateCollectible(root, TimeSpan.Zero);
        var store = new RepositoryStore(root, Limits);
        string csm = root + ".csm";
        using (var original = new MemoryStream(Payload(0)))
        using (var file = File.Create(csm))
            await ChunkManifest.CreateAsync(original, file, new() { HashSuite = suite, IncludeBlockIndex = true })
                .ConfigureAwait(false);

        var seed = await store.PublishManagedIngestAsync(Name, null,
            (batch, ct) => AddAsync(batch, suite, Enumerable.Range(0, 8), ct), Options, [csm]).ConfigureAwait(false);
        if (!seed.Changed || seed.Head.Sequence != 1) throw new InvalidDataException("Seed generation missing.");
        clock.Stop("seed");
        clock.Gate("seeded");
        await RequireLeaseRefusalAsync(store).ConfigureAwait(false);
        using var pin = store.Open(Name);
        if (pin.Generation.Head != seed.Head) throw new InvalidDataException("Writers did not pause before CAS.");
        clock.Stop("writerFence");
        clock.Gate("pinned");
        await RequireLeaseRefusalAsync(store).ConfigureAwait(false);
        var old = await CheckAsync(pin, suite).ConfigureAwait(false);
        clock.Stop("readerFenceAndOldView");
        return old;
    }

    private static async Task<object> PublishAsync(Meter clock, string root, HashSuiteId suite, bool partial, int id)
    {
        int intents = 0, installs = 0, staged = 0, swapped = 0, copied = 0, encodes = 0;
        var store = new RepositoryStore(root, Limits, point =>
        {
            switch (point)
            {
                case PublicationPoint.FrameCopied:
                    ++copied;
                    break;
                case PublicationPoint.IngestIntentReady:
                    ++intents;
                    clock.Stop($"prepare{intents}");
                    clock.Gate($"intent{intents}");
                    break;
                case PublicationPoint.IngestInstalled:
                    clock.Stop($"install{++installs}");
                    break;
                case PublicationPoint.RefStaged:
                    clock.Stop($"stage{++staged}");
                    if (staged == 1) clock.Gate("staged");
                    break;
                case PublicationPoint.RefSwapped:
                    ++swapped;
                    break;
            }
        });
        var head = store.Head(Name) ?? throw new InvalidDataException("Missing main.");
        if (head.Sequence != 1) throw new InvalidDataException("Initial ref advanced.");
        var ids = Enumerable.Range(0, 7).Concat(Enumerable.Range(8, partial ? 508 : 1024));
        if (partial) ids = ids.Concat(Enumerable.Range(516 + id * 516, 516));
        var result = await store.PublishManagedIngestAsync(Name, head, async (batch, ct) =>
        {
            await AddAsync(batch, suite, ids.Append(7).Append(0), ct).ConfigureAwait(false);
            encodes = batch.CompressionAttempts;
            clock.Stop("produce");
        }, Options).ConfigureAwait(false);
        clock.Stop("finish");
        return new
        {
            intents, installs, staged, swapped, copied, encodes, result.Rebases, result.Changed,
            result.Head.Sequence, basis = head.Id.Value.ToHexLower(), head = result.Head.Id.Value.ToHexLower()
        };
    }

    private static async Task<object> InterruptAsync(Meter clock, string root, HashSuiteId suite)
    {
        var cut = new IOException("Deliberate interruption after the first orphan return.");
        var store = new RepositoryStore(root, Limits, point =>
        {
            if (point == PublicationPoint.IngestOrphanReturned) throw cut;
        });
        object before;
        using (var view = store.Open(Name)) before = await CheckAsync(view, suite).ConfigureAwait(false);
        clock.Stop("before");
        try
        {
            await store.RecoverManagedIngestAsync().ConfigureAwait(false);
        }
        catch (IOException e) when (ReferenceEquals(e, cut))
        {
            clock.Stop("interrupt");
            return before;
        }
        throw new InvalidDataException("No orphan was returned.");
    }

    private static async Task<object> RecoverAsync(Meter clock, string root, HashSuiteId suite)
    {
        var store = new RepositoryStore(root, Limits);
        object interrupted, clean, rebuilt;
        using (var view = store.Open(Name)) interrupted = await CheckAsync(view, suite).ConfigureAwait(false);
        clock.Stop("interrupted");
        var sweep = await store.RecoverManagedIngestAsync().ConfigureAwait(false);
        clock.Stop("recover");
        if (await store.RecoverManagedIngestAsync().ConfigureAwait(false) != default)
            throw new InvalidDataException("Recovery was not idempotent.");
        clock.Stop("noop");
        clock.Gate("clean");
        using (var view = store.Open(Name))
        {
            clean = await CheckAsync(view, suite).ConfigureAwait(false);
            clock.Stop("clean");
            var result = await store.RebuildAsync(Name, view.Generation.Head).ConfigureAwait(false);
            if (!result.Changed || result.Head.Sequence != view.Generation.Head.Sequence + 1)
                throw new InvalidDataException("Missing rebuilt generation.");
        }
        clock.Stop("rebuild");
        using (var view = new RepositoryStore(root, Limits).Open(Name))
            rebuilt = await CheckAsync(view, suite).ConfigureAwait(false);
        clock.Stop("rebuilt");
        return new { interrupted, clean, rebuilt, sweep.Workspaces, sweep.ReturnedPacks, sweep.Unproven, sweep.Unrecognized };
    }

    private static async Task<object> CheckAsync(RepositoryReadView view, HashSuiteId suite)
    {
        long scratch = await view.ScrubAsync(default).ConfigureAwait(false);
        var raw = Payload(0);
        var actual = await view.ReadAsync(Key(suite, raw), raw.Length).ConfigureAwait(false);
        using var input = new MemoryStream(actual);
        using var csm = await view.OpenManifestAsync(0).ConfigureAwait(false);
        var result = await ChunkManifest.VerifyAsync(input, csm).ConfigureAwait(false);
        var item = view.Root.Manifests.Single();
        if (!result.IsValid || !result.ContentBoundariesVerified || !actual.AsSpan().SequenceEqual(raw) ||
            item.Suite != suite || result.Manifest.ManifestId != item.Id || !result.Manifest.HasBlockIndex ||
            result.Manifest.ChunkCount != 1)
            throw new InvalidDataException("Seed content or CSM changed.");

        // Test-only canonical projection, bounded here by the small fixture.
        var rows = new List<string>();
        view.VisitAll(hit =>
        {
            var frame = hit.Frame;
            if (frame.Key.HashSuite != suite || hit.Pack.HashSuite != suite)
                throw new InvalidDataException("Unexpected suite.");
            var key = frame.Key.ChunkId.Value.ToHexLower();
            var id = hit.Pack.PackId.Value.ToHexLower();
            var digest = hit.Pack.PackDigest.Value.ToHexLower();
            rows.Add(FormattableString.Invariant(
                $"{key} {id} {digest} {frame.Ordinal} {frame.Offset} {frame.RawLength} {frame.StoredLength} {frame.Crc32C} {(ushort)frame.Encoding}\n"));
        }, default);
        if (rows.Count != view.Root.Locations) throw new InvalidDataException("Unexpected projection size.");
        rows.Sort(StringComparer.Ordinal);
        return new
        {
            view.Generation.Head.Sequence, head = view.Generation.Head.Id.Value.ToHexLower(),
            root = view.Root.Id.Value.ToHexLower(), view.Root.Locations, scratch,
            packs = view.Root.Packs.Select(p => p.PackId.Value.ToHexLower()).ToArray(),
            manifest = item.Id.Value.ToHexLower(), csmSha256 = item.Digest.ToHexLower(),
            projection = Convert.ToHexStringLower(SHA256.HashData(Encoding.ASCII.GetBytes(string.Concat(rows))))
        };
    }

    private sealed class Meter : IDisposable
    {
        private readonly Process _process = Process.GetCurrentProcess();
        private long _wall, _allocated;
        private TimeSpan _cpu;
        internal List<object> Phases { get; } = [];
        internal long Peak { get { _process.Refresh(); return _process.PeakWorkingSet64; } }
        internal Meter() => Reset();

        private void Reset()
        {
            _cpu = _process.TotalProcessorTime;
            _allocated = GC.GetTotalAllocatedBytes(precise: true);
            _wall = Stopwatch.GetTimestamp();
        }

        internal void Stop(string phase)
        {
            long wallUs = Stopwatch.GetElapsedTime(_wall).Ticks / 10;
            long allocated = GC.GetTotalAllocatedBytes(precise: true) - _allocated;
            long cpuUs = (_process.TotalProcessorTime - _cpu).Ticks / 10;
            Phases.Add(new { phase, wallUs, cpuUs, allocated });
            Reset();
        }

        internal void Gate(string gate)
        {
            Console.WriteLine(JsonSerializer.Serialize(new { gate }));
            if (Console.ReadLine() != "go") throw new IOException("Barrier abandoned.");
            Stop("wait-" + gate);
        }

        public void Dispose() => _process.Dispose();
    }
}
