using System.Collections.Concurrent;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Tests;

namespace ChunkShift.Repository.ProgressLab;

internal static class Program
{
    private const string Tag = "\"progress-v1\"";
    private static readonly int[] ThrottleStatuses = [429, 503];
    private static string Digest(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

    public static async Task Main()
    {
        string directory = Directory.CreateTempSubdirectory("progress-").FullName;
        try
        {
            var raw = Enumerable.Range(0, 8192).Select(i => (byte)(37 * i + 11)).ToArray();
            var suite = HashSuiteIds.Sha256V1;
            var id = new PackId(Hash256.FromBytes(SHA256.HashData("progress-v1"u8)));
            string path = Path.Combine(directory, id.Value.ToHexLower() + ".pack");
            PackDescriptor pack;
            using (var file = File.Create(path))
            using (var writer = PackWriter.ForFixture(file, suite, new(), 1 << 20, id))
            {
                await writer.AppendAsync(PackInput.Raw(raw, new(suite, ChunkDigest.Hash(suite, raw)), new()));
                pack = await writer.CompleteAsync();
            }
            string csm = Path.Combine(directory, "input.csm");
            using (var output = File.Create(csm))
            using (var input = new MemoryStream(raw))
                await ChunkManifest.CreateAsync(input, output, new() { HashSuite = suite, IncludeBlockIndex = true });

            var store = new RepositoryStore(directory);
            await store.PublishAsync("main", null, [pack], [csm]);
            using var snapshot = new VerifiedRepositorySnapshot(directory, "main", new());
            using var view = store.Open("main");
            using var manifest = await ManifestWindows.OpenAsync(view, 0);
            byte[] image = File.ReadAllBytes(path);
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                Kind = "fixture", Pack = Digest(image), Key = Digest(raw), Id = id.Value.ToHexLower(),
                Bytes = image.Length, Frequency = Stopwatch.Frequency, Runtime = Environment.Version.ToString(),
                Processors = Environment.ProcessorCount
            }));
            await manifest.ReadAsync(17, 8148, async (window, _) =>
            {
                if (window.Slices.Length != 1 || window.Head != snapshot.Head)
                    throw new InvalidDataException("Expected one pinned occurrence.");
                await MeasureAsync(snapshot, window, image, "baseline", 0);
                foreach (int code in ThrottleStatuses)
                {
                    await MeasureAsync(snapshot, window, image, "recover", code);
                    await MeasureAsync(snapshot, window, image, "watchdog", code);
                    await MeasureAsync(snapshot, window, image, "cancel", code);
                }
                // Outside the requested slice. The complete stored frame must still be verified.
                image[64] ^= 1;
                await MeasureAsync(snapshot, window, image, "corrupt", 0);
            });
        }
        finally
        {
            Directory.Delete(directory, recursive: true);
        }
    }

    private sealed class Sink(Func<long> now) : MemoryStream
    {
        internal long? FirstWrite { get; private set; }
        internal int Writes { get; private set; }
        public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            FirstWrite ??= now();
            ++Writes;
            return base.WriteAsync(buffer, cancellationToken);
        }
    }

    private static async Task MeasureAsync(VerifiedRepositorySnapshot snapshot, ManifestWindow window, byte[] image,
        string mode, int code)
    {
        long start = 0, bound = 0, entered = 0, transportEnd = 0;
        long? signal = null;
        long Now() => Stopwatch.GetElapsedTime(start).Ticks;
        var requests = new ConcurrentQueue<object>();
        var attempts = new ConcurrentQueue<object>();
        using var caller = new CancellationTokenSource();
        await using var server = new RangeLoopback(async (request, stream, token) =>
        {
            long at = Now();
            int status = code == 0 || mode == "recover" && request.Number > 1 ? 206 : code;
            int retryAfter = status != 206 && request.Number > 1 ? 30 : 0;
            requests.Enqueue(new
            {
                At = at, request.Number, request.Line, Range = request.Headers["Range"],
                Match = request.Headers["If-Match"], Status = status, RetryAfter = retryAfter
            });
            if (status == 206)
            {
                await RangeLoopback.RespondAsync(request, stream, image, Tag, null, token);
                return;
            }
            string retry = retryAfter == 0 ? "" : "Retry-After: 30\r\n";
            string reply = FormattableString.Invariant($"HTTP/1.1 {status} Busy\r\n{retry}Content-Length: 0\r\n\r\n");
            await stream.WriteAsync(Encoding.ASCII.GetBytes(reply), token);
        });
        using var http = new HttpRangeSource(server.Uri, Tag, maxConcurrency: 2, maxAttempts: 4,
            timeout: TimeSpan.FromSeconds(60), observe: attempt =>
            {
                attempts.Enqueue(new
                {
                    At = Now(), attempt.Number, attempt.Parts, attempt.Concurrency, attempt.Limit,
                    Outcome = attempt.Outcome.ToString(), Duration = attempt.Elapsed.Ticks
                });
                if (mode == "cancel" && attempt.Number == 2 && attempt.Outcome == RangeOutcome.Throttle)
                {
                    signal = Now();
                    caller.Cancel();
                }
            });
        bool transportCancelled = false;
        int watchdog = mode == "watchdog" ? 4 : 60;
        using var reader = snapshot.BindRanges(pack =>
        {
            bound = Now();
            var endpoint = http.Endpoint(pack);
            return endpoint with
            {
                Read = async (offset, length, destination, token) =>
                {
                    entered = Now();
                    try { await endpoint.Read(offset, length, destination, token); }
                    catch (OperationCanceledException) when (token.IsCancellationRequested)
                    {
                        transportCancelled = true;
                        throw;
                    }
                    finally { transportEnd = Now(); }
                }
            };
        }, new(Parallelism: 1, NoProgress: TimeSpan.FromSeconds(watchdog)));
        using var sink = new Sink(Now);
        RangeResult? result = null;
        string outcome = "ok";
        start = Stopwatch.GetTimestamp();
        try { result = await reader.RestoreAsync(window.Slices, sink, caller.Token); }
        catch (OperationCanceledException e) when (caller.IsCancellationRequested && e.CancellationToken == caller.Token)
        {
            outcome = "caller";
        }
        catch (TimeoutException) { outcome = "timeout"; }
        catch (InvalidDataException) { outcome = "integrity"; }
        long end = Now();
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            Kind = mode, Code = code, WatchdogSeconds = watchdog, Bound = bound, Entered = entered,
            Requests = requests, Attempts = attempts, Signal = signal, TransportCancelled = transportCancelled,
            TransportEnd = transportEnd, sink.FirstWrite, End = end, Outcome = outcome,
            FirstVerified = result?.FirstVerified.Ticks, Unique = result?.UniqueFrames,
            Frames = result?.SelectedFrames, Ranges = result?.Ranges, VerifiedBytes = result?.VerifiedRepositoryBytes,
            Image = Digest(image), Calls = http.Requests, http.Retries, http.ReceivedBytes,
            sink.Writes, Bytes = sink.Length, Output = Digest(sink.ToArray())
        }));
    }
}
