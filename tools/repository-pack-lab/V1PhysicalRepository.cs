using System.Diagnostics;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

// Closed physical fixture. Unique values are UInt32 LE 0..N-1. One extra
// physical copy of zero is deliberately outside that count. No payload file,
// index image or expected-key array scales with the whole repository.
internal sealed class V1PhysicalRepository
{
    private static HashSuiteId Suite => HashSuiteIds.Sha256V1;
    private const int MaxPacks = 4096;
    private const int Width = 4;
    private readonly string _root;
    private readonly int _distinct, _frames, _append, _initial;
    private readonly RepositoryLimits _limits;
    private readonly IndexReadMetrics _reads = new();
    private readonly List<Block> _blocks = [];
    private readonly Dictionary<PackId, Block> _expected = [];
    private readonly List<object> _phases = [];
    private readonly List<object> _queries = [];
    private readonly List<object> _events = [];
    private long _priorReadTicks, _priorHashTicks, _priorStructureTicks;
    private bool _firstStage;
    private string _scratch = "";
    private long _priorBytes, _priorParsed, _priorAlloc, _priorTime, _runPeak, _stagePeak, _livePeak;
    private int _runFiles;
    private long _stageTotal, _builtImageBytes;
    private TimeSpan _priorCpu;

    private sealed record Block(PackDescriptor Pack, int Start, int Count)
    {
        internal int Value(int ordinal)
        {
            Require((uint)ordinal < Pack.FrameCount);
            return ordinal == Count ? 0 : checked(Start + ordinal);
        }
    }

    private V1PhysicalRepository(string root, int distinct, int frames, bool accelerated)
    {
        _root = Path.GetFullPath(root);
        _distinct = distinct;
        _frames = frames;
        _append = Math.Min(1024, Math.Min(distinct / 8, frames - 1));
        _initial = distinct - 2 * _append;
        if (TotalPacks > MaxPacks)
            throw new ArgumentException("Choose larger packs. This fixture permits up to 4,096 packs.");
        int rows = Math.Clamp(distinct / 4, 4096, 500_000);
        _limits = new RepositoryLimits
        {
            Index = new()
            {
                Pack = new() { AcceleratedCrc = accelerated },
                MaxSegmentLocations = rows,
                MaxViewBytes = 128L << 20,
                MaxLocations = distinct + 1L,
                MaxPacks = MaxPacks,
                SortRows = rows,
                MergeFanIn = 256,
                MaxTemporaryBytes = 92L * (distinct + 1),
                ReadMetrics = _reads
            }
        };
        _limits.Validate();
    }

    internal static async Task<int> RunAsync(string[] args, JsonSerializerOptions options)
    {
        try
        {
            Console.WriteLine(JsonSerializer.Serialize(await ExecuteAsync(args), options));
            return 0;
        }
        catch (OperationCanceledException)
        {
            Console.Error.WriteLine("Incomplete stage. The time budget expired.");
            return 1;
        }
        catch (Exception ex) when (ex is IOException or ArgumentException or InvalidDataException or
            FormatException or OverflowException or JsonException)
        {
            Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }

    private static async Task<object> ExecuteAsync(string[] args)
    {
        if (!int.TryParse(args[2], out int distinct) || distinct is < 4096 or > 100_000_000 ||
            !int.TryParse(args[3], out int frames) || frames is < 1024 or > 65_536)
            throw new ArgumentException("Expected 4,096..100M distinct frames and 1,024..65,536 frames per pack.");
        if (args.Length >= 5 && args[4] is not ("portable" or "accelerated"))
            throw new ArgumentException("Expected portable or accelerated CRC32C.");
        var worker = new V1PhysicalRepository(args[1], distinct, frames, args.Length >= 5 && args[4] == "accelerated");
        bool staged = args.Length == 8;
        string? stage = staged ? args[5] : null;
        string? prior = staged ? args[6] : null;
        int? seconds = staged ? int.Parse(args[7], CultureInfo.InvariantCulture) : null;
        bool fresh = !staged || prior == "start";
        if (args[1] == "plan" && !staged) return worker.Budget();
        if (staged && (args[1] == "plan" || seconds is < 1 or > 86_400 || (fresh && stage != "prepare")))
            throw new ArgumentException("Expected a private fixture, stage, receipt or start, and 1..86400 seconds.");
        if (fresh && (Directory.Exists(worker._root) || File.Exists(worker._root)))
            throw new IOException("Use a new private fixture directory.");
        if (!fresh) _ = ParseHash(prior!);

        // One private, previously empty temporary parent. Scope the process-wide
        // change to this single worker so only its sort runs are counted.
        string variable = OperatingSystem.IsWindows() ? "TMP" : "TMPDIR";
        string? original = Environment.GetEnvironmentVariable(variable);
        worker._scratch = Directory.CreateTempSubdirectory("physical-sort-").FullName;
        try
        {
            Environment.SetEnvironmentVariable(variable, worker._scratch);
            Require(Path.TrimEndingDirectorySeparator(Path.GetTempPath()) == worker._scratch);
            if (fresh) Directory.CreateDirectory(worker._root);
            using var guard = !staged ? null : new FileStream(Path.Combine(worker._root, ".physical.lock"),
                fresh ? FileMode.CreateNew : FileMode.Open, FileAccess.ReadWrite, FileShare.None);
            using var budget = seconds is { } s ? new CancellationTokenSource(TimeSpan.FromSeconds(s)) : null;
            worker._ct = budget?.Token ?? default;
            if (staged) worker._uncommitted = [];
            try
            {
                return await worker.ExerciseAsync(stage, prior, seconds);
            }
            finally
            {
                // Only names created exclusively by this invocation, under
                // the held private fixture lock. A completed receipt clears
                // the list. Never remove previously confirmed packs.
                if (worker._uncommitted != null)
                    foreach (string file in worker._uncommitted) File.Delete(file);
            }
        }
        finally
        {
            foreach (var view in worker._views) view.Dispose();
            Environment.SetEnvironmentVariable(variable, original);
            if (!Directory.EnumerateFileSystemEntries(worker._scratch).Any()) Directory.Delete(worker._scratch);
        }
    }

    private object Budget()
    {
        long packs = TotalPacks;
        long count = _distinct + 1L;
        var index = _limits.Index;
        // A dense G5 rebuild can cut early at the only duplicate key.
        // G3 has two deltas above G1. G4 may retain an untouched range
        // between compaction windows, so the dense bound alone is unsafe.
        // Each of at most two windows grows by at most one segment
        // (2,049 appended locations plus one early cut fit in 4,096).
        long dense = 1 + (count - 1) / (index.MaxSegmentLocations - 1);
        long initial = 1 + (_initial - 1L) / index.MaxSegmentLocations;
        long segments = Math.Max(dense, initial + 2);
        long packBytes = 64 * count + 168 * packs;
        long image = 62 * count + segments * (96 + 76 * packs);
        return new
        {
            distinct = _distinct, framesPerPack = _frames, packs, locations = count, packBytes,
            fullImageUpperBytes = image,
            repositoryAllowanceBytes = packBytes + 3 * image + (64L << 20),
            index.MaxSegmentLocations, index.MaxViewBytes, index.SortRows, index.MergeFanIn,
            index.MaxTemporaryBytes, _limits.MaxAdmissionMapBytes,
            maxCohortFrames = Cohort, maxQueries = 1_000_000, rssReviewBytes = 1L << 30
        };
    }

    // A private checkpoint belongs to this lab only. No production reader
    // recognizes it. A caller must supply the digest from the last successful
    // command, the exact profile and the next named operation.
    private sealed record Checkpoint(string Directory, int Distinct, int Capacity, bool Accelerated,
        string Next, string[] Packs, string[] Generations, string? Projection, string? Digest);

    private readonly List<RepositoryReadView> _views = [];
    private CancellationToken _ct;
    private List<string>? _uncommitted;
    private string? _baseline, _digest;
    private int BasePacks => (_initial + _frames - 1) / _frames;
    private int TotalPacks => BasePacks + 2;
    private int Cohort => Math.Clamp(_distinct / 4, _frames, 1_000_000);
    private string ReceiptPath => Path.Combine(_root, ".physical.json");

    private (int First, int Count, bool Extra) Shape(int i)
    {
        Require((uint)i < TotalPacks);
        if (i < BasePacks) return (i * _frames, Math.Min(_frames, _initial - i * _frames), false);
        return (_initial + (i - BasePacks) * _append, _append, i == BasePacks + 1);
    }

    private PackId Identity(int i) =>
        V1Scale.Id(FormattableString.Invariant($"physical-{_distinct}-{_frames}"), i);

    private static Hash256 ParseHash(string text) => Hash256.TryParseHexLower(text, out var value)
        ? value : throw new InvalidDataException("Expected a complete lower-case SHA-256 pin.");

    private void Resume(RepositoryStore writer, string stage, string pin)
    {
        byte[] receipt;
        using (var file = File.OpenRead(ReceiptPath))
        {
            Require(file.Length is > 0 and <= 512 * 1024);
            receipt = new byte[file.Length];
            file.ReadExactly(receipt);
        }
        Require(Hash(receipt) == ParseHash(pin));
        var state = JsonSerializer.Deserialize<Checkpoint>(receipt) ?? throw new InvalidDataException("No checkpoint.");
        Require(state.Directory == _root && state.Distinct == _distinct && state.Capacity == _frames &&
            state.Accelerated == _limits.Index.Pack.AcceleratedCrc && state.Next == stage);
        int heads = stage switch
        {
            "prepare" or "publish" => 0,
            "append" => 1,
            "compact" => 3,
            "baseline" or "recover" => 4,
            "projection" or "verify" or "history" or "queries" => 5,
            _ => throw new InvalidDataException("Unexpected stage.")
        };
        Require(state.Generations.Length == heads && state.Packs.Length > 0 &&
            (stage == "prepare" ? state.Packs.Length < TotalPacks : state.Packs.Length == TotalPacks));
        Require((state.Projection != null) == (heads == 5 || stage == "recover") &&
            (state.Digest != null) == (stage is "history" or "queries"));
        _baseline = state.Projection;
        _digest = state.Digest;
        foreach (string id in state.Generations)
        {
            var head = new RepositoryHead(new GenerationId(ParseHash(id)), _views.Count + 1);
            Remember(writer.Open(head, _ct));
        }
        Require(writer.Head("main") == _views.LastOrDefault()?.Generation.Head);
        Require(Directory.EnumerateFiles(_root, "*.pack").Count() == state.Packs.Length);
        // All predecessor bytes must still match. No cached timestamps,
        // spills, file names or caller-supplied list may establish identity.
        for (int i = 0; i < state.Packs.Length; i++)
        {
            _ct.ThrowIfCancellationRequested();
            var (first, count, extra) = Shape(i);
            var id = Identity(i);
            int frames = count + (extra ? 1 : 0);
            using var file = File.OpenRead(PackPath(id));
            long bytes = 168L + 64L * frames;
            var digest = ParseHash(state.Packs[i]);
            Require(file.Length == bytes && Hash256.FromBytes(SHA256.HashData(file)) == digest);
            Remember(new Block(new(id, new(digest), Suite, bytes, frames), first, count));
        }
        foreach (var view in _views)
        {
            int packs = view.Generation.Head.Sequence switch { 1 => BasePacks, 2 => BasePacks + 1, _ => TotalPacks };
            Require(view.Root.Packs.Count == packs);
            foreach (var p in view.Root.Packs) Require(_expected[p.PackId].Pack == p);
        }
        Record("resume");
    }

    private string Save(string next, bool first)
    {
        var state = new Checkpoint(_root, _distinct, _frames, _limits.Index.Pack.AcceleratedCrc, next,
            _blocks.Select(b => b.Pack.PackDigest.Value.ToHexLower()).ToArray(),
            _views.Select(v => v.Generation.Head.Id.Value.ToHexLower()).ToArray(), _baseline, _digest);
        byte[] receipt = JsonSerializer.SerializeToUtf8Bytes(state);
        Require(receipt.Length <= 512 * 1024);
        string file = StagingPath();
        using (var output = PublicationFiles.Create(file))
        {
            _uncommitted!.Add(file);
            output.Write(receipt);
            output.Flush(flushToDisk: true);
        }
        _ct.ThrowIfCancellationRequested();
        File.Move(file, ReceiptPath, overwrite: !first);
        _uncommitted.Clear();
        return Hash(receipt).ToHexLower();
    }

    private void Remember(Block block)
    {
        _blocks.Add(block);
        _expected.Add(block.Pack.PackId, block);
    }

    private RepositoryReadView Remember(RepositoryReadView view)
    {
        var parent = _views.LastOrDefault()?.Generation.Head.Id;
        _views.Add(view);
        Require(view.Generation.Parent == parent && view.Generation.Head.Sequence == _views.Count);
        return view;
    }

    private async Task PrepareAsync(bool split)
    {
        int begin = _blocks.Count, frames = 0;
        while (_blocks.Count < TotalPacks)
        {
            var (first, count, extra) = Shape(_blocks.Count);
            int size = count + (extra ? 1 : 0);
            if (split && frames + size > Cohort) break;
            await CreateAsync(first, count, extra);
            if (_blocks.Count == begin + 1) Event("firstPack");
            frames += size;
        }
        Require(frames > 0);
        if (split)
        {
            // Validate the entire new cohort before an immutable receipt
            // can be returned. Publication will verify every pack again.
            byte[] buffer = new byte[168 + 64 * _frames];
            for (int i = begin; i < _blocks.Count; i++)
            {
                _ct.ThrowIfCancellationRequested();
                var block = _blocks[i];
                using var input = File.OpenRead(PackPath(block.Pack.PackId));
                Require(input.Length == block.Pack.PhysicalBytes);
                int bytes = checked((int)input.Length);
                input.ReadExactly(buffer.AsSpan(0, bytes));
                VerifyPack(buffer.AsSpan(0, bytes), block);
            }
        }
        Record("create", detail: new { firstPack = begin, frames, packs = _blocks.Count - begin });
    }

    private async Task<object> ExerciseAsync(string? stage, string? prior, int? seconds)
    {
        Require(Crc("123456789"u8) == 0xe3069283);
        using var process = Process.GetCurrentProcess();
        _priorCpu = process.TotalProcessorTime;
        _priorAlloc = GC.GetTotalAllocatedBytes();
        _priorTime = Stopwatch.GetTimestamp();
        long start = _priorTime;
        var writer = new RepositoryStore(_root, _limits, Observe);
        if (stage != null && prior != "start") Resume(writer, stage, prior!);

        string next = stage ?? "prepare";
        do
        {
            _ct.ThrowIfCancellationRequested();
            switch (next)
            {
                case "prepare":
                    await PrepareAsync(stage != null);
                    next = _blocks.Count < TotalPacks ? "prepare" : "publish";
                    break;
                case "publish":
                    await PublishAsync(writer);
                    next = "append";
                    break;
                case "append":
                    await AppendAsync(writer);
                    next = "compact";
                    break;
                case "compact":
                    await CompactAsync(writer);
                    next = "baseline";
                    break;
                case "baseline":
                    _baseline = Projection(_views[3], compareWire: false);
                    Record("baseline", _views[3], new { projection = _baseline });
                    next = "recover";
                    break;
                case "recover":
                    await RecoverAsync();
                    Require(_runPeak == _limits.Index.MaxTemporaryBytes &&
                        _runFiles == 1 + _distinct / _limits.Index.SortRows);
                    next = "projection";
                    break;
                case "projection":
                    Require(Projection(_views[4], compareWire: true) == _baseline);
                    Record("verifyProjection", _views[4]);
                    next = "verify";
                    break;
                case "verify":
                    _digest = VerifyStream();
                    Record("verifyPacks", _views[4]);
                    next = "history";
                    break;
                case "history":
                    await HistoryAsync(writer);
                    next = "queries";
                    break;
                case "queries":
                    MeasureQueries();
                    Record("queries", _views[4]);
                    next = "done";
                    break;
                default:
                    throw new InvalidDataException("Unknown physical stage.");
            }
        } while (stage == null && next != "done");

        Require(!Directory.EnumerateFileSystemEntries(_scratch).Any() &&
            !Directory.EnumerateFiles(_root, "*.tmp", SearchOption.AllDirectories).Any());
        _ct.ThrowIfCancellationRequested();
        process.Refresh();
        Require(writer.Head("main") == _views.LastOrDefault()?.Generation.Head);
        if (stage != null)
        {
            Require(process.PeakWorkingSet64 <= 1L << 30);
            Require(Stopwatch.GetElapsedTime(start).TotalSeconds <= seconds!.Value);
        }
        string? checkpoint = stage == null ? null : Save(next, prior == "start");
        long disk = Directory.EnumerateFiles(_root, "*", SearchOption.AllDirectories).Sum(p => new FileInfo(p).Length);
        return new
        {
            runtime = Environment.Version.ToString(), architecture = RuntimeInformation.ProcessArchitecture.ToString(),
            processors = Environment.ProcessorCount,
            crcBackend = _limits.Index.Pack.AcceleratedCrc ? RawPackCrc32C.AcceleratedBackend : "portable",
            stage, next, checkpoint, prior, seconds, prepared = _blocks.Count,
            budget = Budget(), phases = _phases, events = _events, queries = _queries,
            peakSortBytes = _runPeak, peakSortFiles = _runFiles, peakStagedIndexBytes = _stagePeak,
            peakSimultaneousSortAndIndexTempBytes = _livePeak,
            peakRss = process.PeakWorkingSet64, elapsedMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds,
            retainedFileBytes = disk, restoredBytes = _digest == null ? 0 : Width * (long)_distinct,
            sha256 = _digest, projection = _baseline
        };
    }

    private async Task PublishAsync(RepositoryStore writer)
    {
        var first = await writer.PublishAsync("main", null,
            _blocks.Take(_blocks.Count - 2).Select(b => b.Pack), maxAttempts: 1, ct: _ct);
        var pinned = Remember(writer.Open(first.Head, _ct));
        Require(first.Changed && first.Head.Sequence == 1 && pinned.Root.Locations == _initial);
        Record("publish", pinned, Describe(pinned));
    }

    private async Task AppendAsync(RepositoryStore writer)
    {
        var pinned = _views[0];
        var first = pinned.Generation;
        // Stage both additions on G1. The nested writer wins after G3's
        // first candidate is immutable but before its compare-and-swap.
        PublicationResult? winner = null;
        void Race(PublicationPoint point)
        {
            Observe(point);
            if (point == PublicationPoint.GenerationInstalled && winner == null)
                winner = writer.PublishAsync("main", first.Head, [_blocks[^2].Pack], maxAttempts: 1, ct: _ct)
                    .GetAwaiter().GetResult();
        }
        var loser = new RepositoryStore(_root, _limits, Race);
        var result = await loser.PublishAsync("main", first.Head, [_blocks[^1].Pack], maxAttempts: 3, ct: _ct);
        Require(winner is { Changed: true, Head.Sequence: 2 } &&
            result is { Changed: true, Rebases: 1, Head.Sequence: 3 });
        var middle = Remember(writer.Open(winner!.Value.Head, _ct));
        var appended = Remember(writer.Open("main", _ct));
        Require(middle.Root.Locations == _initial + _append &&
            appended.Root.Locations == _distinct + 1L && appended.Generation.Head == result.Head);
        Record("appendRace", appended, new { result.Rebases, winner.Value.InheritedLocations, index = Describe(appended) });
        Require(pinned.Locate(Key(_initial)).Length == 0 && middle.Locate(Key(_distinct - 1)).Length == 0);
        await SampleAsync(pinned, 0, 1);
        await SampleAsync(middle, _initial, 1);
        await SampleAsync(appended, 0, 2);
        Record("priorReaders", pinned);
    }

    private async Task CompactAsync(RepositoryStore writer)
    {
        var appended = _views[2];
        long beforeRead = _reads.ImageBytes, beforeStage = _stageTotal;
        var installed = Directory.GetFiles(Space(appended), "*.gix").ToHashSet(StringComparer.Ordinal);
        var timestamps = _blocks.Select(b => File.GetLastWriteTimeUtc(PackPath(b.Pack.PackId))).ToArray();
        var compact = await writer.CompactAsync("main", appended.Generation.Head, maxAttempts: 1, ct: _ct);
        var stable = Remember(writer.Open("main", _ct));
        Require(compact.Changed && compact.Head.Sequence == 4 && stable.Generation.Head == compact.Head &&
            stable.Root.Id == appended.Root.Id && stable.Generation.IndexSpace == appended.Generation.IndexSpace);
        Require(timestamps.SequenceEqual(_blocks.Select(b => File.GetLastWriteTimeUtc(PackPath(b.Pack.PackId)))));
        long written = Directory.GetFiles(Space(stable), "*.gix").Where(p => !installed.Contains(p))
            .Sum(p => new FileInfo(p).Length);
        Record("compact", stable, new
        {
            inputImageBytes = _builtImageBytes - beforeRead, stagedImageBytes = _stageTotal - beforeStage,
            installedImageBytes = written, index = Describe(stable)
        });
    }

    private async Task RecoverAsync()
    {
        var stable = _views[3];
        // Simulate loss in this freshly created fixture only. Restore the
        // quarantined namespace after rebuilding so all five heads can reopen.
        string prior = Space(stable), offline = Path.Combine(_root, "offline");
        Directory.Move(prior, offline);
        RepositoryReadView recovered;
        try
        {
            var fresh = new RepositoryStore(_root, _limits, Observe);
            try
            {
                using var unexpected = fresh.Open("main");
                throw new InvalidDataException("A fresh open accepted a missing index namespace.");
            }
            catch (DirectoryNotFoundException) { }
            var rebuild = await fresh.RebuildAsync("main", stable.Generation.Head, maxAttempts: 1, ct: _ct);
            recovered = Remember(new RepositoryStore(_root, _limits).Open("main", _ct));
            Require(rebuild.Changed && rebuild.Head.Sequence == 5 && recovered.Generation.Head == rebuild.Head &&
                recovered.Generation.IndexSpace != stable.Generation.IndexSpace && recovered.Root.Id == stable.Root.Id);
        }
        finally { Directory.Move(offline, prior); }

        Record("recover", recovered, Describe(recovered));
    }

    private async Task HistoryAsync(RepositoryStore writer)
    {
        foreach (var old in _views.Take(4))
        {
            using var historical = writer.Open(old.Generation.Head);
            Require(historical.Root.Id == old.Root.Id &&
                writer.Reconcile("main", old.Generation.Head) == PublicationStatus.Historical);
            await SampleAsync(historical, 0, old.Generation.Head.Sequence < 3 ? 1 : 2);
        }
        Record("history", _views[4]);
    }

    private string PackPath(PackId id) => Path.Combine(_root, id.Value.ToHexLower() + ".pack");
    private string Space(RepositoryReadView view) =>
        Path.Combine(_root, "idx-" + view.Generation.IndexSpace.ToHexLower());

    private string StagingPath() => Path.Combine(_root, $".physical-{Guid.NewGuid():N}.writing");

    private async Task CreateAsync(int first, int count, bool extra)
    {
        var id = Identity(_blocks.Count);
        string target = PackPath(id);
        string path = _uncommitted == null ? target : StagingPath();
        PackDescriptor pack;
        using (var output = PublicationFiles.Create(path))
        {
            _uncommitted?.Add(path);
            using var writer = PackWriter.ForFixture(output, Suite, _limits.Index.Pack, 8L << 20, id);
            byte[] raw = new byte[Width];
            for (int i = 0; i < count + (extra ? 1 : 0); ++i)
            {
                int value = i == count ? 0 : first + i;
                WriteInt32LittleEndian(raw, value);
                await writer.AppendAsync(PackInput.Raw(raw, Key(value), _limits.Index.Pack), _ct);
            }
            pack = await writer.CompleteAsync(_ct);
        }
        Require(pack.FrameCount == count + (extra ? 1 : 0) && pack.PhysicalBytes == 168 + 64L * pack.FrameCount);
        if (_uncommitted != null)
        {
            File.Move(path, target);
            _uncommitted[^1] = target;
        }
        Remember(new Block(pack, first, count));
    }

    private void Observe(PublicationPoint point)
    {
        // With all runs fitting one merge fan-in, every live input run exists
        // when the first GIX is staged and remains until the merge completes.
        if (point is PublicationPoint.PacksReady or PublicationPoint.IndexReady or
            PublicationPoint.IndexAdmitted or PublicationPoint.DependenciesChecked ||
            (point == PublicationPoint.SegmentStaged && !_firstStage))
            Event(point.ToString());
        if (point == PublicationPoint.IndexReady)
        {
            _builtImageBytes = _reads.ImageBytes;
            _firstStage = false;
        }
        if (point != PublicationPoint.SegmentStaged) return;
        _firstStage = true;
        var runs = Directory.GetFiles(_scratch, "*.run", SearchOption.AllDirectories);
        long bytes = runs.Sum(path => new FileInfo(path).Length);
        long staged = Directory.EnumerateFiles(_root, "*.tmp", SearchOption.AllDirectories)
            .Sum(path => new FileInfo(path).Length);
        Require(staged > 0 && bytes <= _limits.Index.MaxTemporaryBytes && runs.Length <= _limits.Index.MergeFanIn);
        _stageTotal += staged;
        _runPeak = Math.Max(_runPeak, bytes);
        _runFiles = Math.Max(_runFiles, runs.Length);
        _stagePeak = Math.Max(_stagePeak, staged);
        _livePeak = Math.Max(_livePeak, bytes + staged);
    }

    private object Describe(RepositoryReadView view)
    {
        var index = new IndexStore(Space(view), _limits.Index);
        var catalog = index.OpenCatalog(view.Generation.Catalog);
        var entries = catalog.Entries.ToArray();
        long bytes = entries.Sum(e => e.Segment.Bytes);
        long tables = entries.Sum(e => 76L * e.Segment.Packs);
        long keys = entries.Sum(e => (long)e.Segment.Keys);
        long extras = entries.Sum(e => (long)e.Segment.Extras);
        Require(bytes == entries.Length * 96L + tables + 62 * keys + 34 * extras);
        Require(catalog.Locations == view.Root.Locations && keys + extras == catalog.Locations);
        return new
        {
            catalogBytes = catalog.Bytes, segments = entries.Length,
            deltas = entries.Count(e => e.Level == 0), keys, extras, indexBytes = bytes,
            packTableBytes = tables, packTableRows = tables / 76, bytesPerLocation = (double)bytes / catalog.Locations,
            maxResidentImageBytes = new GlobalIndex(index, catalog).MaximumResidentBytes
        };
    }

    private void Event(string name)
    {
        using var process = Process.GetCurrentProcess();
        _events.Add(new
        {
            phaseIndex = _phases.Count, name,
            elapsedMs = Stopwatch.GetElapsedTime(_priorTime).TotalMilliseconds,
            cpuMs = (process.TotalProcessorTime - _priorCpu).TotalMilliseconds
        });
    }

    private void Record(string phase, RepositoryReadView? view = null, object? detail = null)
    {
        using var process = Process.GetCurrentProcess();
        long now = Stopwatch.GetTimestamp(), allocated = GC.GetTotalAllocatedBytes();
        var cpu = process.TotalProcessorTime;
        _phases.Add(new
        {
            phase, elapsedMs = Stopwatch.GetElapsedTime(_priorTime, now).TotalMilliseconds,
            cpuMs = (cpu - _priorCpu).TotalMilliseconds, rss = process.WorkingSet64,
            peak = process.PeakWorkingSet64, allocatedBytes = allocated - _priorAlloc,
            faults = Faults(), segmentImageBytes = _reads.ImageBytes - _priorBytes,
            segmentParsedBytes = _reads.ParsedBytes - _priorParsed,
            imageReadIncludingHashMs = Stopwatch.GetElapsedTime(_priorReadTicks, _reads.ReadTicks).TotalMilliseconds,
            imageHashMs = Stopwatch.GetElapsedTime(_priorHashTicks, _reads.HashTicks).TotalMilliseconds,
            imageStructureMs = Stopwatch.GetElapsedTime(_priorStructureTicks, _reads.StructureTicks).TotalMilliseconds,
            sequence = view?.Generation.Head.Sequence, generation = view?.Generation.Head.Id.Value.ToHexLower(),
            root = view?.Root.Id.Value.ToHexLower(), catalog = view?.Generation.Catalog.Value.ToHexLower(),
            locations = view?.Root.Locations, packs = view?.Root.Packs.Count, packBytes = view?.Root.PhysicalBytes,
            detail
        });
        Console.Error.WriteLine(FormattableString.Invariant($"{phase} {Stopwatch.GetElapsedTime(_priorTime, now).TotalSeconds:F2}s"));
        (_priorTime, _priorCpu, _priorAlloc) = (now, cpu, allocated);
        (_priorBytes, _priorParsed) = (_reads.ImageBytes, _reads.ParsedBytes);
        (_priorReadTicks, _priorHashTicks, _priorStructureTicks) =
            (_reads.ReadTicks, _reads.HashTicks, _reads.StructureTicks);
    }

    private static object? Faults()
    {
        if (!OperatingSystem.IsLinux()) return null;
        string stat = File.ReadAllText("/proc/self/stat");
        string[] fields = stat[(stat.LastIndexOf(')') + 2)..].Split(' ');
        return new
        {
            minor = long.Parse(fields[7], CultureInfo.InvariantCulture),
            major = long.Parse(fields[9], CultureInfo.InvariantCulture)
        };
    }

    private async Task SampleAsync(RepositoryReadView view, int value, int expected)
    {
        var key = Key(value);
        var hits = view.Locate(key);
        Require(hits.Length == expected && hits.Select(h => h.Pack.PackId).Distinct().Count() == expected);
        int seen = 0;
        view.BatchLocate([key], (i, hit) => Require(i == 0 && hits[seen++] == hit));
        Require(seen == expected);
        foreach (var hit in hits)
        {
            Require(CheckLocation(hit) == value);
            using var reader = await view.OpenPackAsync(hit.Pack.PackId);
            byte[] data = await reader.ReadAsync(hit, Width);
            Require(data.Length == Width && ReadInt32LittleEndian(data) == value);
        }
    }

    private void MeasureQueries()
    {
        long opened = Stopwatch.GetTimestamp();
        using var view = new RepositoryStore(_root, _limits).Open("main");
        _queries.Add(new { operation = "open", elapsedMs = Stopwatch.GetElapsedTime(opened).TotalMilliseconds });
        var store = new IndexStore(Space(view), _limits.Index);
        var catalog = store.OpenCatalog(view.Generation.Catalog);
        var point = new GlobalIndex(store, catalog);
        IndexHit[]? zero = null;
        foreach (int value in new[] { 0, 0, _distinct })
        {
            long prior = point.SegmentsOpened, bytes = point.BytesOpened;
            var key = Key(value);
            long start = Stopwatch.GetTimestamp();
            var hits = point.Locate(key);
            double elapsedMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
            Require(hits.Length == (value == 0 ? 2 : 0) && hits.All(h => CheckLocation(h) == value));
            if (value == 0)
            {
                Require(IndexOrder.Compare(hits[0].Pack.PackId.Value, hits[1].Pack.PackId.Value) < 0);
                zero ??= hits;
                Require(zero.AsSpan().SequenceEqual(hits));
            }
            _queries.Add(new
            {
                operation = "point", value, elapsedMs, matches = hits.Length,
                opens = point.SegmentsOpened - prior, bytes = point.BytesOpened - bytes
            });
        }

        ReadOnlySpan<int> sizes = [1000, 10_000, 1_000_000];
        foreach (int count in sizes)
        {
            if (count > _distinct) continue;
            _ct.ThrowIfCancellationRequested();
            var queries = new ChunkObjectKey[count];
            var values = new int[count];
            for (int i = 0; i < count; ++i)
            {
                if ((i & 4095) == 0) _ct.ThrowIfCancellationRequested();
                int value = i > 0 && i % 17 == 0 ? _distinct + i : (int)((long)i * _distinct / count);
                queries[i] = Key(value);
                values[i] = value;
            }
            Array.Sort(queries, values, Comparer<ChunkObjectKey>.Create(IndexOrder.Compare));
            var cursor = new GlobalIndex(store, catalog);
            var seen = new byte[count];
            int matches = 0, previous = -1;
            long start = Stopwatch.GetTimestamp();
            cursor.BatchLocate(queries, (i, hit) =>
            {
                Require((uint)i < (uint)count && i >= previous);
                Require(hit.Frame.Key == queries[i] && CheckLocation(hit) == values[i]);
                if (values[i] == 0) Require(zero![i == previous ? 1 : 0] == hit);
                previous = i;
                byte bit = hit.Pack == _blocks[^1].Pack && values[i] == 0 ? (byte)2 : (byte)1;
                Require((seen[i] & bit) == 0);
                seen[i] |= bit;
                ++matches;
            }, _ct);
            double elapsedMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
            for (int i = 0; i < count; ++i)
                Require(seen[i] == (values[i] == 0 ? 3 : values[i] >= _distinct ? 0 : 1));
            _queries.Add(new
            {
                operation = "batch", count, matches, elapsedMs, opens = cursor.SegmentsOpened,
                bytes = cursor.BytesOpened, resident = cursor.ResidentImageBytes
            });
        }
    }

    private int CheckLocation(IndexHit hit)
    {
        var block = _expected[hit.Pack.PackId];
        var frame = hit.Frame;
        int value = block.Value(frame.Ordinal);
        Span<byte> data = stackalloc byte[Width];
        WriteInt32LittleEndian(data, value);
        Require(block.Pack == hit.Pack && frame.Offset == 64L + Width * frame.Ordinal &&
            frame.Encoding == PackEncoding.Raw && frame.RawLength == Width && frame.StoredLength == Width &&
            frame.Crc32C == Crc(data) && frame.Key == Key(value));
        return value;
    }

    private string Projection(RepositoryReadView view, bool compareWire)
    {
        Require(view.Root.Packs.Count == _expected.Count && view.Root.Locations == _distinct + 1L);
        foreach (var pack in view.Root.Packs) Require(_expected[pack.PackId].Pack == pack);
        var store = new IndexStore(Space(view), _limits.Index);
        var oracle = compareWire ? new SegmentCursor(store, store.OpenCatalog(view.Generation.Catalog), _expected) : null;
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        byte[] batch = new byte[512 * LocationSort.Stride];
        int used = 0, count = 0;
        view.VisitAll(hit =>
        {
            if (oracle != null) oracle.Accept(hit, CheckLocation(hit));
            LocationSort.Encode(new(hit.Pack.PackId, hit.Frame), batch.AsSpan(used, LocationSort.Stride));
            used += LocationSort.Stride;
            if (used == batch.Length)
            {
                hash.AppendData(batch);
                used = 0;
            }
            ++count;
        }, _ct);
        Require(count == _distinct + 1);
        oracle?.Complete(_distinct);
        hash.AppendData(batch.AsSpan(0, used));
        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }

    // Independent decoder for this fixed SHA-256/Raw fixture. It never uses a
    // production GIX row accessor. Hold one bounded segment beside VisitAll,
    // advance the sparse extra lane separately and compare every field.
    private sealed class SegmentCursor(IndexStore store, IndexCatalog catalog, Dictionary<PackId, Block> expected)
    {
        private readonly SegmentSlot[] _slots = catalog.Entries.ToArray();
        private int _slot, _keys, _extras, _locations, _primary, _copy, _distinct, _duplicates;
        private byte[] _image = [];
        private Block[] _table = [];
        private bool[] _used = [];
        private Hash256 _previous;
        private int _lastPack;

        internal void Accept(IndexHit hit, int value)
        {
            if (_primary + _copy == _locations) Load();
            ReadOnlySpan<byte> image = _image;
            int parent = 64 + 32 * _keys;
            bool extra = _copy < _extras && ReadUInt32LittleEndian(image[(parent + 4 * _copy)..]) == _primary - 1;
            int row = extra ? _keys + _copy++ : _primary++;
            Require(_primary <= _keys && _primary > 0);
            var key = image.Slice(64 + (_primary - 1) * 32, 32);
            Require(Hash256.FromBytes(key) == hit.Frame.Key.ChunkId.Value);

            var columns = image[(parent + 4 * _extras)..];
            int pack = checked((int)ReadUInt32LittleEndian(columns[(4 * row)..]));
            Require((uint)pack < _table.Length && _table[pack].Pack == hit.Pack);
            _used[pack] = true;
            if (extra)
            {
                Require(value == 0 && pack > _lastPack && _previous == hit.Frame.Key.ChunkId.Value);
                ++_duplicates;
            }
            else
            {
                Require(_distinct == 0 || Before(_previous, key));
                ++_distinct;
                _previous = hit.Frame.Key.ChunkId.Value;
            }
            _lastPack = pack;
            int n = _locations;
            var frame = hit.Frame;
            Require(ReadUInt32LittleEndian(columns[(4 * n + 4 * row)..]) == frame.Ordinal &&
                ReadUInt64LittleEndian(columns[(8 * n + 8 * row)..]) == (ulong)frame.Offset &&
                ReadUInt32LittleEndian(columns[(16 * n + 4 * row)..]) == Width &&
                ReadUInt32LittleEndian(columns[(20 * n + 4 * row)..]) == Width &&
                ReadUInt32LittleEndian(columns[(24 * n + 4 * row)..]) == frame.Crc32C &&
                ReadUInt16LittleEndian(columns[(28 * n + 2 * row)..]) == 0);
        }

        private void Load()
        {
            Require(_slot < _slots.Length && _used.All(v => v));
            var slot = _slots[_slot++];
            var d = slot.Segment;
            Require(slot.Level == 1 && d.Suite == Suite && d.Extras <= 1);
            _keys = d.Keys;
            _extras = d.Extras;
            _locations = checked(_keys + _extras);
            _primary = _copy = 0;
            int bytes = checked(96 + 62 * _keys + 34 * _extras + 76 * d.Packs);
            Require(bytes <= store.Limits.MaxSegmentBytes && d.Packs <= expected.Count);
            if (_image.Length < bytes) _image = new byte[bytes];
            Span<byte> image = _image.AsSpan(0, bytes);
            using var file = File.OpenRead(store.PathOf(d.Id));
            Require(file.Length == bytes);
            file.ReadExactly(image);
            Require(image[..8].SequenceEqual("CSGIDX01"u8) &&
                ReadUInt16LittleEndian(image[8..]) == 1 && ReadUInt16LittleEndian(image[10..]) == 64 &&
                ReadUInt32LittleEndian(image[12..]) == 2 && ReadUInt32LittleEndian(image[16..]) == _keys &&
                ReadUInt32LittleEndian(image[20..]) == _extras && ReadUInt32LittleEndian(image[24..]) == d.Packs &&
                image[28..64].IndexOfAnyExcept((byte)0) < 0 && Hash(image[..^32]) == d.Id.Value &&
                Hash256.FromBytes(image[^32..]) == d.Id.Value && Hash256.FromBytes(image[64..96]) == d.First &&
                Hash256.FromBytes(image.Slice(64 + 32 * (_keys - 1), 32)) == d.Last);
            _table = new Block[d.Packs];
            _used = new bool[d.Packs];
            int start = bytes - 32 - 76 * d.Packs;
            for (int i = 0; i < d.Packs; ++i)
            {
                ReadOnlySpan<byte> row = image.Slice(start + 76 * i, 76);
                var block = expected[new PackId(Hash256.FromBytes(row[..32]))];
                Require((i == 0 || Before(_table[i - 1].Pack.PackId.Value, row[..32])) &&
                    Hash256.FromBytes(row[32..64]) == block.Pack.PackDigest.Value &&
                    ReadUInt64LittleEndian(row[64..]) == (ulong)block.Pack.PhysicalBytes &&
                    ReadUInt32LittleEndian(row[72..]) == block.Pack.FrameCount);
                _table[i] = block;
            }
        }

        internal void Complete(int distinct) =>
            Require(_slot == _slots.Length && _used.All(v => v) && _primary == _keys && _copy == _extras &&
                _distinct == distinct && _duplicates == 1);

        private static bool Before(Hash256 previous, ReadOnlySpan<byte> next)
        {
            Span<byte> bytes = stackalloc byte[32];
            previous.CopyTo(bytes);
            return bytes.SequenceCompareTo(next) < 0;
        }
    }

    // Read each physical image once in ingest order. The expected UInt32
    // sequence fixes every byte, including the duplicate at the very end.
    // The logical output digest excludes that second physical copy.
    private string VerifyStream()
    {
        byte[] image = new byte[168 + 64 * _frames];
        using var output = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        int next = 0;
        foreach (var block in _blocks)
        {
            _ct.ThrowIfCancellationRequested();
            Require(block.Start == next);
            int length = checked((int)block.Pack.PhysicalBytes);
            using var source = File.OpenRead(PackPath(block.Pack.PackId));
            Require(source.Length == length);
            source.ReadExactly(image.AsSpan(0, length));
            VerifyPack(image.AsSpan(0, length), block);
            output.AppendData(image, 64, block.Count * Width);
            next += block.Count;
        }
        Require(next == _distinct);
        return Convert.ToHexStringLower(output.GetHashAndReset());
    }

    private static void VerifyPack(ReadOnlySpan<byte> pack, Block block)
    {
        int n = block.Pack.FrameCount;
        int directory = 64 + Width * n, hashes = directory + 24 * n, footer = hashes + 36 * n;
        Require(pack.Length == footer + 104 && Hash(pack) == block.Pack.PackDigest.Value &&
            pack[..8].SequenceEqual("CSHPACK1"u8) && ReadUInt16LittleEndian(pack[8..]) == 1 &&
            ReadUInt16LittleEndian(pack[10..]) == 64 && ReadUInt32LittleEndian(pack[12..]) == 2 &&
            Hash256.FromBytes(pack[16..48]) == block.Pack.PackId.Value &&
            pack[48..64].IndexOfAnyExcept((byte)0) < 0);
        var foot = pack[footer..];
        Require(foot[..8].SequenceEqual("CSHPKFT1"u8) && ReadUInt32LittleEndian(foot[8..]) == n &&
            ReadUInt32LittleEndian(foot[12..]) == Crc(pack[directory..footer], ~Crc(pack[..64])) &&
            ReadUInt64LittleEndian(foot[16..]) == (ulong)(Width * n) &&
            ReadUInt64LittleEndian(foot[24..]) == (ulong)directory && ReadUInt64LittleEndian(foot[32..]) == (ulong)(24 * n) &&
            ReadUInt64LittleEndian(foot[40..]) == (ulong)hashes && ReadUInt64LittleEndian(foot[48..]) == (ulong)(36 * n) &&
            ReadUInt64LittleEndian(foot[56..]) == 0 && foot[64..72].SequenceEqual("CSHPKTR1"u8) &&
            ReadUInt64LittleEndian(foot[72..]) == (ulong)footer && ReadUInt32LittleEndian(foot[80..]) == 64 &&
            ReadUInt32LittleEndian(foot[84..]) == 1 && ReadUInt64LittleEndian(foot[88..]) == (ulong)pack.Length &&
            ReadUInt32LittleEndian(foot[96..]) == Crc(foot[..96]) && ReadUInt32LittleEndian(foot[100..]) == 0);
        for (int i = 0; i < n; ++i)
        {
            var raw = pack.Slice(64 + Width * i, Width);
            var row = pack.Slice(directory + 24 * i, 24);
            Require(ReadUInt32LittleEndian(raw) == block.Value(i) &&
                ReadUInt64LittleEndian(row) == (ulong)(64 + Width * i) &&
                ReadUInt32LittleEndian(row[8..]) == Width && ReadUInt32LittleEndian(row[12..]) == Width &&
                ReadUInt32LittleEndian(row[16..]) == Crc(raw) && ReadUInt32LittleEndian(row[20..]) == 0);
            int position = hashes + 36 * i;
            var hash = pack.Slice(position, 32);
            int ordinal = checked((int)ReadUInt32LittleEndian(pack[(position + 32)..]));
            // Strict hashes and a valid four-byte preimage for each of the
            // N ordinals prove a permutation without a second ordinal table.
            Require(ordinal < n && (i == 0 || pack.Slice(position - 36, 32).SequenceCompareTo(hash) < 0) &&
                Hash(pack.Slice(64 + Width * ordinal, Width)) == Hash256.FromBytes(hash));
        }
    }

    private static ChunkObjectKey Key(int value)
    {
        Span<byte> raw = stackalloc byte[Width];
        WriteInt32LittleEndian(raw, value);
        return new(Suite, new ChunkId(Hash(raw)));
    }

    private static Hash256 Hash(ReadOnlySpan<byte> data)
    {
        Span<byte> hash = stackalloc byte[32];
        SHA256.HashData(data, hash);
        return Hash256.FromBytes(hash);
    }

    private static readonly uint[] Table = Enumerable.Range(0, 256).Select(i =>
    {
        uint value = (uint)i;
        for (int bit = 0; bit < 8; ++bit) value = value >> 1 ^ ((value & 1) == 0 ? 0u : 0x82f63b78u);
        return value;
    }).ToArray();

    private static uint Crc(ReadOnlySpan<byte> data, uint crc = uint.MaxValue)
    {
        foreach (byte value in data) crc = Table[(byte)(crc ^ value)] ^ (crc >> 8);
        return ~crc;
    }

    private static void Require(bool ok, [CallerArgumentExpression(nameof(ok))] string? detail = null)
    {
        if (!ok) throw new InvalidDataException($"Physical repository invariant failed: {detail}");
    }
}
