// One process measures one operation on one package graph. Compile the same
// sources for 0.1.1 and later. The two optional members are bound before timing.
using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.X86;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift;
using ChunkShift.Primitives;

internal static partial class Program
{
    private static readonly Func<Stream, Stream, CancellationToken, Task<ManifestVerificationResult>>? Integrity =
        typeof(ChunkManifest).GetMethod("VerifyContentIntegrityAsync")
            ?.CreateDelegate<Func<Stream, Stream, CancellationToken, Task<ManifestVerificationResult>>>();
    private static readonly Func<ManifestVerificationResult, bool>? Boundaries =
        typeof(ManifestVerificationResult).GetProperty("ContentBoundariesVerified")?.GetMethod
            ?.CreateDelegate<Func<ManifestVerificationResult, bool>>();

    private static void Check(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidDataException(message);
        }
    }

    private static string Hex(ReadOnlySpan<byte> bytes) => Convert.ToHexString(bytes).ToLowerInvariant();

    private static void Emit(object row) => Console.WriteLine(JsonSerializer.Serialize(row));

    private static async Task Main(string[] args)
    {
        string[] names = [
            "Blake3", "ChunkShift",
#if NET10_0
            "ChunkShift.Patching", "ZstdSharp",
#endif
        ];
        Assembly[] loaded = names.Select(Assembly.Load).ToArray();
        Check((Integrity == null) == (Boundaries == null), "partial verification API");
        Console.WriteLine("ready");
        Emit(new
        {
            kind = "runtime",
            tfm = AppContext.TargetFrameworkName,
            runtime = RuntimeInformation.FrameworkDescription,
            rid = RuntimeInformation.RuntimeIdentifier,
            avx2 = Avx2.IsSupported,
            cpus = Environment.ProcessorCount,
            integrity = Integrity != null,
            assemblies = loaded.Select(a => new
            {
                name = a.GetName().Name, version = a.GetName().Version?.ToString(),
                info = a.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion,
                path = a.Location, sha256 = Hex(SHA256.HashData(File.ReadAllBytes(a.Location))),
            }),
        });

        if (args is [string input, "pilot"])
        {
            await PilotAsync(input);
            return;
        }

        string root = args[0];
        string work = args[1];
        HashSuiteId suite = args[2] switch
        {
            "blake" => HashSuiteIds.Blake3256V1,
            "sha" => HashSuiteIds.Sha256V1,
            _ => throw new ArgumentException("Expected blake or sha"),
        };
        int repeat = int.Parse(args[3], System.Globalization.CultureInfo.InvariantCulture);
        string directory = args[4];
        Check(repeat > 0 && Directory.Exists(directory), "invalid parameters");

        Session session = work.Split('-')[0] switch
        {
#if NET10_0
            "plan" or "make" or "apply" => await PatchingAsync(root, directory, work, suite, repeat),
#endif
            _ => await CoreAsync(root, work, suite, repeat),
        };
        // One full operation per input precedes the timed batch. The tree
        // warms up on a fixed prefix, then reads every file before timing.
        await session.Warm();
        session.PreRead();
        using var process = Process.GetCurrentProcess();
        process.Refresh();
        var rssBefore = process.WorkingSet64;
        long beforeCpu = process.TotalProcessorTime.Ticks;
        int gen0 = GC.CollectionCount(0);
        int gen1 = GC.CollectionCount(1);
        int gen2 = GC.CollectionCount(2);
        long allocation = GC.GetTotalAllocatedBytes(precise: true);
        long start = Stopwatch.GetTimestamp();
        await session.Run();
        double wall = Stopwatch.GetElapsedTime(start).TotalSeconds;
        long allocated = GC.GetTotalAllocatedBytes(precise: true) - allocation;
        gen0 = GC.CollectionCount(0) - gen0;
        gen1 = GC.CollectionCount(1) - gen1;
        gen2 = GC.CollectionCount(2) - gen2;
        process.Refresh();
        double cpu = TimeSpan.FromTicks(process.TotalProcessorTime.Ticks - beforeCpu).TotalSeconds;
        long peak = process.PeakWorkingSet64;
        long rssEnd = process.WorkingSet64;
        long? loh = GC.GetGCMemoryInfo().Index == 0 ? null
            : GC.GetGCMemoryInfo().GenerationInfo[3].SizeAfterBytes;
        long idleStart = Stopwatch.GetTimestamp();
        await Task.Delay(TimeSpan.FromSeconds(1));
        process.Refresh();
        long idle = process.WorkingSet64;
        double idleSeconds = Stopwatch.GetElapsedTime(idleStart).TotalSeconds;
        // Final byte checks, graph verification and evidence serialization
        // occur outside both measurement windows.
        session.Validate();
        var results = session.Results;
        Check(results.All(r => r.Ok), "missing result");
        long count = results.Length;
        long bytes = results.Sum(r => r.Input);
        long output = results.Sum(r => r.Output);
        long chunks = results.Sum(r => r.Chunks);
        double gib = bytes / 1073741824d;
        double[] delays = results.Where(r => r.FirstTicks > 0)
            .Select(r => r.FirstTicks * 1e6 / Stopwatch.Frequency).Order().ToArray();
        using var witness = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (var row in results)
        {
            row.Append(witness);
        }
        Emit(new
        {
            kind = "sample", work, suite = args[2], repeat, count, bytes, chunks, output,
            shortSessions = results.Count(r => r.Chunks <= 64),
            emptySessions = results.Count(r => r.Chunks == 0),
            semantic = Hex(witness.GetHashAndReset()), wall, cpu,
            secondsPerOp = wall / count, opsPerSecond = count / wall,
            wallPerGiB = gib > 0 ? wall / gib : (double?)null,
            cpuPerGiB = gib > 0 ? cpu / gib : (double?)null,
            gibPerSecond = gib / wall,
            firstUs = delays.Length == 0 ? (double?)null : delays[(delays.Length - 1) / 2],
            firstCount = delays.Length, allocated, bytesPerOp = (double)allocated / count,
            gen0, gen1, gen2, lastGcLoh = loh, rssBefore, peak, rssEnd, idle, idleSeconds,
            detail = session.Detail(),
        });
    }

    private sealed record Session(
        Func<Task> Warm, Action PreRead, Func<Task> Run, Result[] Results,
        Action Validate, Func<object?> Detail);

    private readonly record struct Result(
        bool Ok, long Input, long Output, long Chunks, Hash256 Logical, Hash256 Physical, long FirstTicks)
    {
        public void Append(IncrementalHash witness)
        {
            Span<byte> data = stackalloc byte[88];
            System.Buffers.Binary.BinaryPrimitives.WriteInt64LittleEndian(data, Input);
            System.Buffers.Binary.BinaryPrimitives.WriteInt64LittleEndian(data[8..], Output);
            System.Buffers.Binary.BinaryPrimitives.WriteInt64LittleEndian(data[16..], Chunks);
            Logical.CopyTo(data[24..56]);
            Physical.CopyTo(data[56..]);
            witness.AppendData(data);
        }
    }

    private static void PreRead(IEnumerable<string> paths)
    {
        byte[] buffer = new byte[128 * 1024];
        foreach (string path in paths)
        {
            using var source = File.OpenRead(path);
            while (source.Read(buffer) > 0) { }
        }
    }

    private sealed class Sink : Stream
    {
        public long First { get; private set; }
        private long _length;
        public override long Length => _length;
        public override bool CanRead => false;
        public override bool CanWrite => true;
        public override bool CanSeek => false;
        public override long Position { get => _length; set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override void Write(byte[] buffer, int offset, int count) => Record(count);
        public override void Write(ReadOnlySpan<byte> buffer) => Record(buffer.Length);
        public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken token = default)
        {
            token.ThrowIfCancellationRequested();
            Record(buffer.Length);
            return ValueTask.CompletedTask;
        }

        private void Record(int length)
        {
            if (_length == 0 && length != 0)
            {
                First = Stopwatch.GetTimestamp();
            }
            _length += length;
        }

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
    }

    private static async Task<(byte[] Bytes, ManifestInfo Info)> ManifestAsync(
        string path, HashSuiteId suite, bool index, byte[]? memory = null)
    {
        using Stream source = memory == null ? File.OpenRead(path) : new MemoryStream(memory, writable: false);
        using var output = new MemoryStream();
        var info = await ChunkManifest.CreateAsync(source, output,
            new ManifestCreationOptions { HashSuite = suite, IncludeBlockIndex = index });
        Check(source.Length == info.ContentLength && info.PhysicalLength == output.Length, "preparation");
        return (output.ToArray(), info);
    }
}
