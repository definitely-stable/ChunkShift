using System.Buffers;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift;
using ChunkShift.Chunking;
using ChunkShift.Hashing;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

const int MiB = 1 << 20;
const int FileMiB = 64;

if (args is ["prepare", var directory])
{
    await PrepareAsync(directory);
    return;
}

if (args.Length != 5 || args[1] is not ("cdc" or "dense"))
{
    throw new ArgumentException("Expected prepare DIR or DIR cdc|dense K W RUN_ID.");
}

string contentPath = Path.Combine(args[0], "content.bin");
string manifestPath = Path.Combine(args[0], args[1] + ".csm");
int files = int.Parse(args[2], CultureInfo.InvariantCulture);
int workers = int.Parse(args[3], CultureInfo.InvariantCulture);
if (files is not (1 or 4 or 16 or 64) || workers is not (0 or 1 or 2 or 4) ||
    (workers > 0 && Environment.ProcessorCount < Math.Max(2, workers)))
{
    throw new ArgumentException("K must be 1/4/16/64, W must be 0/1/2/4 and fit available CPUs.");
}

byte[] manifest = await File.ReadAllBytesAsync(manifestPath);
using var control = new MemoryStream(manifest, writable: false);
ManifestVerificationResult expected = await ChunkManifest.VerifyManifestAsync(control);
if (!expected.IsValid || expected.Manifest.ContentLength != FileMiB * MiB)
{
    throw new InvalidDataException("Invalid control manifest.");
}

using var input = File.OpenRead(contentPath);
string contentDigest = Convert.ToHexString(await SHA256.HashDataAsync(input));
string manifestDigest = Convert.ToHexString(SHA256.HashData(manifest));
var pool = new ObservedPool(workers);
var start = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
var tasks = Enumerable.Range(0, files).Select(_ => VerifyFileAsync()).ToArray();
GC.Collect();
GC.WaitForPendingFinalizers();
GC.Collect();
var before = Snapshot.Take();
start.SetResult();
await Task.WhenAll(tasks).WaitAsync(TimeSpan.FromMinutes(5));
var after = Snapshot.Take();
pool.Check(files, expected.Manifest);
await Task.Delay(1000);
var idle = Snapshot.Take();
GC.Collect();
GC.WaitForPendingFinalizers();
GC.Collect();
var collected = Snapshot.Take();
Console.WriteLine(JsonSerializer.Serialize(new
{
    RunId = args[4], Runtime = RuntimeInformation.FrameworkDescription,
    Architecture = RuntimeInformation.ProcessArchitecture.ToString(),
    Environment.ProcessorCount, Suite = expected.Manifest.HashSuite.Value,
    ContentSha256 = contentDigest, ManifestSha256 = manifestDigest, Case = args[1],
    K = files, W = workers, expected.Manifest.ChunkCount, expected.Manifest.ContentLength,
    InputBytes = expected.Manifest.ContentLength * files, EntryBytes = Unsafe.SizeOf<CsmChunkEntry>(),
    Pool = pool.Report(), Before = before, After = after, IdleMs = 1000, Idle = idle,
    AfterForcedCollections = collected,
}));

async Task VerifyFileAsync()
{
    await start.Task.ConfigureAwait(false);
    pool.Start();
    try
    {
        using FileStream content = workers == 0 ? new StreamPath(contentPath) : File.OpenRead(contentPath);
        using var encoded = new MemoryStream(manifest, writable: false);
        var result = await CsmIntegrityVerifier.VerifyAsync(content, encoded, pool, CancellationToken.None);
        if (!result.IsValid || result.ContentBoundariesVerified ||
            result.Manifest.ManifestId != expected.Manifest.ManifestId ||
            result.Manifest.FileDigest != expected.Manifest.FileDigest ||
            content.Position != content.Length || encoded.Position != encoded.Length)
        {
            throw new InvalidDataException("Verification or position mismatch.");
        }
    }
    finally
    {
        pool.End();
    }
}

static async Task PrepareAsync(string root)
{
    Directory.CreateDirectory(root);
    string path = Path.Combine(root, "content.bin");
    byte[] block = new byte[MiB];
    uint x = 0x01200186;
    for (int i = 0; i < block.Length; i++)
    {
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        block[i] = (byte)x;
    }

    using (var file = File.Create(path))
    {
        for (int i = 0; i < FileMiB; i++)
        {
            await file.WriteAsync(block);
        }
    }

    using var content = File.OpenRead(path);
    using (var cdc = File.Create(Path.Combine(root, "cdc.csm")))
    {
        _ = await ChunkManifest.CreateAsync(content, cdc);
    }

    var profile = ChunkScanConfiguration.ResolveProfileRegistration(null);
    const int size = 1024;
    using (var dense = File.Create(Path.Combine(root, "dense.csm")))
    using (var writer = await CsmEncoderSession.CreateAsync(
        dense, HashSuiteIds.Default, profile.Id, profile.Fingerprint, false, CancellationToken.None))
    {
        for (int i = 0; i < FileMiB * MiB; i += size)
        {
            var id = new ChunkId(HashSuiteHasher.Hash(HashSuiteIds.Default, block.AsSpan(i % MiB, size)));
            await writer.AppendAsync(id, size, CancellationToken.None);
        }
        _ = await writer.CompleteAsync(CancellationToken.None);
    }

    foreach (string name in new[] { "cdc", "dense" })
    {
        using var encoded = File.OpenRead(Path.Combine(root, name + ".csm"));
        content.Position = 0;
        var strict = await ChunkManifest.VerifyAsync(content, encoded);
        content.Position = encoded.Position = 0;
        var integrity = await ChunkManifest.VerifyContentIntegrityAsync(content, encoded);
        if (strict.Failures != (name == "cdc" ? ManifestVerificationFailure.None : ManifestVerificationFailure.Content) ||
            !strict.ContentBoundariesVerified || !integrity.IsValid || integrity.ContentBoundariesVerified)
        {
            throw new InvalidDataException("Incorrect control verdict.");
        }
    }
}

internal sealed class StreamPath(string path)
    : FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);

internal sealed class ObservedPool(int workerLimit) : ArrayPool<byte>, IIntegrityProbe
{
    private readonly object _gate = new();
    private readonly Dictionary<byte[], int> _leases = [];
    private readonly List<WeakReference<byte[]>> _rented = [];
    private readonly SortedDictionary<int, int> _capacities = [];
    private int _operations, _peakOperations, _returns, _peakLeases;
    private long _requested, _actual, _returned, _activeBytes, _peakBytes, _activeRequest, _peakRequest;
    private int _ranges, _maxDepth, _queueLimit;
    private long _entries, _slots, _content;
    public int WorkerLimit => workerLimit;

    internal void Start()
    {
        lock (_gate)
        {
            _peakOperations = Math.Max(_peakOperations, ++_operations);
        }
    }

    internal void End()
    {
        lock (_gate)
        {
            _operations--;
        }
    }

    public override byte[] Rent(int minimumLength)
    {
        var buffer = Shared.Rent(minimumLength);
        lock (_gate)
        {
            _leases.Add(buffer, minimumLength);
            _rented.Add(new WeakReference<byte[]>(buffer));
            _requested += minimumLength;
            _actual += buffer.Length;
            _activeBytes += buffer.Length;
            _activeRequest += minimumLength;
            _peakLeases = Math.Max(_peakLeases, _leases.Count);
            _peakBytes = Math.Max(_peakBytes, _activeBytes);
            _peakRequest = Math.Max(_peakRequest, _activeRequest);
        }

        return buffer;
    }

    public override void Return(byte[] array, bool clearArray = false)
    {
        lock (_gate)
        {
            if (!_leases.Remove(array, out int requested))
            {
                throw new InvalidOperationException("Duplicate return or foreign lease.");
            }
            _returns++;
            _activeBytes -= array.Length;
            _activeRequest -= requested;
            _returned += array.Length;
        }

        Shared.Return(array, clearArray);
    }

    public void Observe(int records, int capacity, long bytes, int queued, int queueLimit)
    {
        if (queued < 0 || queued > queueLimit || records < 1 || records > capacity || capacity > 4096)
        {
            throw new InvalidOperationException("Range or queue bound violated.");
        }

        lock (_gate)
        {
            _ranges++;
            _entries += records;
            _content += bytes;
            _slots += capacity;
            _capacities[capacity] = _capacities.GetValueOrDefault(capacity) + 1;
            _maxDepth = Math.Max(_maxDepth, queued);
            _queueLimit = Math.Max(_queueLimit, queueLimit);
        }
    }

    internal void Check(int files, ManifestInfo manifest)
    {
        if (_operations != 0 || _leases.Count != 0 || _rented.Count != _returns ||
            _activeBytes != 0 || _activeRequest != 0 || _actual != _returned ||
            _entries != files * manifest.ChunkCount || _content != files * manifest.ContentLength ||
            _queueLimit != 2 * WorkerLimit || (WorkerLimit != 0 && _rented.Count != files * WorkerLimit))
        {
            throw new InvalidOperationException("Incomplete verification or unbalanced leases.");
        }
    }

    internal object Report()
    {
        var alive = new HashSet<byte[]>();
        foreach (var weak in _rented)
        {
            if (weak.TryGetTarget(out var array))
            {
                alive.Add(array);
            }
        }

        return new
        {
            PeakOperations = _peakOperations, Rents = _rented.Count, Returns = _returns,
            RequestedBytes = _requested, IssuedBytes = _actual, ReturnedBytes = _returned,
            PeakLeases = _peakLeases, PeakRequestedBytes = _peakRequest, PeakIssuedBytes = _peakBytes,
            Outstanding = _leases.Count, StillReachableBytes = alive.Sum(static a => (long)a.Length),
            Ranges = _ranges, Records = _entries, FinalCapacities = _capacities,
            FinalSlotBytes = _slots * Unsafe.SizeOf<CsmChunkEntry>(),
            ObservedMaxDepth = _maxDepth, QueueLimit = _queueLimit,
        };
    }
}

internal sealed record Snapshot(
    long Rss, long PeakRss, long Allocated, long Managed, long LastGcLoh,
    int Gen0, int Gen1, int Gen2)
{
    internal static Snapshot Take()
    {
        using var process = Process.GetCurrentProcess();
        return new Snapshot(
            process.WorkingSet64, process.PeakWorkingSet64, GC.GetTotalAllocatedBytes(precise: true),
            GC.GetTotalMemory(forceFullCollection: false), GC.GetGCMemoryInfo().GenerationInfo[3].SizeAfterBytes,
            GC.CollectionCount(0), GC.CollectionCount(1), GC.CollectionCount(2));
    }
}
