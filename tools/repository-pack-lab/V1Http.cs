using System.Globalization;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;

namespace ChunkShift.Repository.PackLab;

internal static partial class V1Segments
{
    internal static async Task<object> HttpAsync(string[] args)
    {
        Check(Hash256.TryParseHexLower(args[2], out var identity), "Invalid catalog.");
        string mode = args[3], probe = args[6];
        var section = default(Hash256);
        Check(mode == "direct" ? args[4] == "-" : Hash256.TryParseHexLower(args[4], out section), "Invalid E2 pin.");
        int parallel = int.Parse(args[5], CultureInfo.InvariantCulture);
        if (args[0] == "index-http-session")
            return await SessionAsync(args, new(identity), new(section), parallel);
        Check(probe is "measure" or "once" or "cancel-before" or "cancel-body" or "cancel-backoff" or "timeout",
            "Unknown HTTP probe.");
        var input = LoadRangeInput(args[7]);
        string? warm = null;
        if (probe == "measure")
        {
            // Warm the same code and file pages but carry no HTTP connections, catalog, images or buffers forward.
            using (var budget = new CancellationTokenSource(TimeSpan.FromSeconds(15)))
            using (var client = new V1HttpTransport(args[1], parallel))
            {
                var warmup = new V1HttpReader(client, parallel, mode);
                var discard = new IndexHit?[input.Queries.Length];
                await warmup.BatchLocateAsync(new(identity), new(section), input.Queries, (i, hit) => discard[i] = hit,
                    budget.Token);
                warm = Witness(input.Queries, discard);
                Check(client.Attempts.All(a => a.Outcome == "ok"), "Warmup transfer failed.");
            }
            GC.Collect();
            GC.WaitForPendingFinalizers();
        }
        using var http = new V1HttpTransport(args[1], parallel) { AttemptMs = probe == "timeout" ? 350 : 3000 };
        var reader = new V1HttpReader(http, parallel, mode);
        var s = await ReadBatchAsync(http, reader, new(identity), new(section), input, false, probe);
        Check(s.Peak <= parallel, "Too many active HTTP transfers.");
        return new
        {
            repositorySha256 = RepositoryDigest(), catalog = args[2], mode, pin = args[4], parallel, probe,
            input.Keys, count = input.Queries.Length, warm, s.Outcome, s.Result, s.DirectoryBytes, s.Ranges, s.Waves,
            s.Staging, s.Resident, s.Verified, s.Opens, s.Attempts, s.Peak, s.Active, http.AttemptMs,
            s.Start, s.Finish, s.Batch
        };
    }

    private static string RepositoryDigest()
    {
        using var assembly = File.OpenRead(typeof(IndexStore).Assembly.Location);
        return Convert.ToHexStringLower(SHA256.HashData(assembly));
    }

    private sealed record Answer(int Hits, string Digest);
    private sealed record HttpSample(string Outcome, Answer? Result, bool DirectoryHit, long DirectoryBytes,
        SectionRange[] Ranges, V1HttpReader.Wave[] Waves, int Staging, long Resident, long Verified, long Opens,
        V1HttpTransport.Attempt[] Attempts, int Peak, int Active, int Connections, Memory Start, Memory Finish, Cost Batch);

    private static async Task<HttpSample> ReadBatchAsync(V1HttpTransport http, V1HttpReader reader,
        CatalogId id, SectionId pin, RangeInput input, bool reuse, string probe)
    {
        using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(limit.Token);
        bool fired = false;
        http.Probe = (slot, backoff) =>
        {
            if (slot != 0 || fired || probe != (backoff ? "cancel-backoff" : "cancel-body")) return;
            fired = true;
            if (backoff) cancel.Cancel();
            else cancel.CancelAfter(15);
        };
        int before = http.Connections;
        var answers = new IndexHit?[input.Queries.Length];
        int hits = 0, previous = -1;
        string outcome = "ok";
        if (probe == "cancel-before") cancel.Cancel();
        var start = Memory.Read();
        var timer = new Timer();
        try
        {
            await reader.BatchLocateAsync(id, pin, input.Queries, (i, hit) =>
            {
                if (i <= previous || hit.Frame.Key != input.Queries[i] || hit.Pack.HashSuite != Suite)
                    throw new InvalidOperationException("Unexpected hit order, duplicate or key mismatch.");
                previous = i;
                answers[i] = hit;
                ++hits;
            }, cancel.Token, reuse);
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested && !limit.IsCancellationRequested)
        {
            outcome = "cancelled";
        }
        catch (V1HttpTransport.Exhausted ex) { outcome = ex.Message; }
        catch (V1HttpTransport.BadResponse) { outcome = "rejected"; }
        catch (InvalidDataException) { outcome = "invalid"; }
        catch (NotSupportedException) { outcome = "invalid"; }
        catch (IndexLimitException) { outcome = "limit"; }
        var batch = timer.Stop();
        var finish = Memory.Read();
        http.Probe = null;
        Check(http.Active == 0, "Transfers survived the batch.");
        // A failed batch has no publishable prefix, even if an earlier wave finished.
        var result = outcome == "ok" ? new Answer(hits, Witness(input.Queries, answers)) : null;
        return new(outcome, result, reader.DirectoryHit, reader.DirectoryBytes, reader.Ranges.ToArray(),
            reader.Waves.ToArray(), reader.Staging, reader.Resident, reader.Verified, reader.Opens,
            http.Attempts.ToArray(), http.Peak, http.Active, http.Connections - before, start, finish, batch);
    }
}
