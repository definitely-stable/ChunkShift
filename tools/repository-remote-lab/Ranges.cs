using System.Collections.Concurrent;
using System.Net;
using System.Net.Http.Headers;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using ChunkShift.Repository.Remote;
using static ChunkShift.Repository.RemoteLab.Channel;

namespace ChunkShift.Repository.RemoteLab;

internal sealed class Ranges(Uri origin) : IDisposable
{
    private const int RequestBytes = 64 << 10;
    private static readonly FetchPolicy Policy = new(Parallelism: 2, GapBytes: 0,
        RequestBytes: RequestBytes, PrimaryOnly: true);
    private sealed record Source(PackDescriptor Descriptor, Uri Target, string Validator);
    private readonly Dictionary<Hash256, Source> _sources = [];
    private readonly ConcurrentQueue<HttpRangeAttempt> _attempts = new();
    private readonly HttpClient _probe = new(new SocketsHttpHandler
    {
        AllowAutoRedirect = false,
        AutomaticDecompression = DecompressionMethods.None,
        UseProxy = false,
        UseCookies = false,
        MaxResponseDrainSize = 0,
        ActivityHeadersPropagator = null
    }) { Timeout = TimeSpan.FromSeconds(15) };
    private HttpRangeSource? _http;

    public void Dispose()
    {
        _http?.Dispose();
        _probe.Dispose();
    }

    // Publication returns the ref validator. Acquire a separate opaque
    // validator per newly added pack, accounting for this byte outside restore.
    internal async Task ProbeAsync(string phase, PackDescriptor pack, CancellationToken ct)
    {
        long start = Start(phase);
        var grants = new Grants(origin);
        var uri = await grants.SignAsync(pack.PackId.Value.ToHexLower() + ".pack", null, ct).ConfigureAwait(false);
        using var request = new HttpRequestMessage(HttpMethod.Get, uri);
        request.Headers.Range = new RangeHeaderValue(0, 0);
        request.Headers.AcceptEncoding.Add(new StringWithQualityHeaderValue("identity"));
        using var response = await _probe.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, ct)
            .ConfigureAwait(false);
        var headers = response.Content.Headers;
        var tag = response.Headers.ETag?.Tag;
        Require(response.StatusCode == HttpStatusCode.PartialContent &&
            headers.ContentRange is { Unit: "bytes", From: 0, To: 0 } range && range.Length == pack.PhysicalBytes &&
            headers.ContentLength == 1 && !headers.Contains("Content-Encoding") &&
            !response.Headers.Contains("Transfer-Encoding") &&
            response.Headers.NonValidated.TryGetValues("ETag", out var tags) && tags.Count == 1 &&
            tags.ToString() == tag && MetadataHttpSource.RefValidator(tag) != null);
        using var body = await response.Content.ReadAsStreamAsync(ct).ConfigureAwait(false);
        var one = new byte[1];
        Require(await body.ReadAsync(one, ct).ConfigureAwait(false) == 1 && one[0] == (byte)'C' &&
            await body.ReadAsync(one, ct).ConfigureAwait(false) == 0);
        grants.Check(1, 0, 0, 0, 0);
        _sources.Add(pack.PackId.Value, new(pack, uri, tag!));
        _http ??= new HttpRangeSource(uri, tag!, maxConcurrency: 2, maxAttempts: 1,
            maxRangeBytes: RequestBytes, observe: _attempts.Enqueue);
        Record(phase, 1, (int)response.StatusCode, 1, Microseconds(start));
    }

    private readonly record struct Extent(Hash256 Pack, long Offset, int Length);

    // Independent of the range planner. Compare exact unions of physical
    // frame extents and actual reads. Reject overlaps even if totals agree.
    private static IEnumerable<Extent> Union(IEnumerable<Extent> source)
    {
        Extent? pending = null;
        foreach (var item in source.OrderBy(x => x.Pack.ToHexLower(), StringComparer.Ordinal).ThenBy(x => x.Offset))
        {
            Require(item.Offset >= 0 && item.Length > 0);
            if (pending is { } prior)
            {
                if (prior.Pack == item.Pack)
                {
                    long end = checked(prior.Offset + prior.Length);
                    Require(item.Offset >= end);
                    if (item.Offset == end)
                    {
                        pending = prior with { Length = checked(prior.Length + item.Length) };
                        continue;
                    }
                }
                yield return prior;
            }
            pending = item;
        }
        if (pending is { } last) yield return last;
    }

    internal async Task RestoreAsync(string phase, RemoteMetadataPin pin, Image image,
        int offset, int length, int packCount, bool file, CancellationToken ct)
    {
        Phase = phase;
        var http = _http!;
        var actual = new ConcurrentQueue<Extent>();
        var pieces = image.Pieces.Where(p => p.Start < offset + length &&
            p.Start + p.Location.Frame.RawLength > offset).ToArray();
        var distinct = pieces.DistinctBy(p => p.Location.Frame.Key).ToArray();
        var expected = Union(distinct.Select(p => new Extent(p.Location.PackId.Value,
            p.Location.Frame.Offset, p.Location.Frame.StoredLength))).ToArray();
        Require(expected.Select(x => x.Pack).Distinct().Count() == packCount);

        RangeEndpoint Bind(RangePack pack)
        {
            var target = _sources[pack.Id];
            var descriptor = target.Descriptor;
            Require(pack == new RangePack(pin.Head.Id.Value, descriptor.PackId.Value, descriptor.PackDigest.Value,
                descriptor.HashSuite, descriptor.PhysicalBytes, descriptor.FrameCount));
            var endpoint = http.BindPack(pack, target.Target, target.Validator, multipart: false);
            Require(endpoint.Remote && endpoint.Batch == null && endpoint.Proof == null);
            async ValueTask Read(long start, long total, Memory<byte> output, CancellationToken token)
            {
                Require(total == pack.Bytes && output.Length <= RequestBytes);
                await endpoint.Read(start, total, output, token).ConfigureAwait(false);
                actual.Enqueue(new(pack.Id, start, output.Length));
            }
            return endpoint with { Read = Read };
        }

        string path = phase + ".bin";
        int ordinal = image.Ordinal(pin);
        _attempts.Clear();
        int requests = http.Requests;
        long before = http.ReceivedBytes;
        using var output = new MemoryStream();
        long started = Start(phase);
        var summary = file
            ? await pin.ToNewFileAsync(ordinal, offset, length, path, Bind, Policy, ct: ct).ConfigureAwait(false)
            : await pin.ToStreamAsync(ordinal, offset, length, output, Bind, Policy, ct: ct).ConfigureAwait(false);
        long elapsed = Microseconds(started);
        byte[] bytes = file ? await File.ReadAllBytesAsync(path, ct).ConfigureAwait(false) : output.ToArray();
        Require(bytes.AsSpan().SequenceEqual(image.Bytes.AsSpan(offset, length)));
        if (!file) await File.WriteAllBytesAsync(path, bytes, ct).ConfigureAwait(false);

        int calls = http.Requests - requests;
        long received = http.ReceivedBytes - before;
        Require(expected.SequenceEqual(Union(actual)) && expected.Sum(x => x.Length) == received &&
            expected.Sum(x => 1 + (x.Length - 1) / RequestBytes) == calls && calls == actual.Count &&
            _attempts.Count == calls && http.Retries == 0 &&
            _attempts.All(x => x is { Number: 1, Parts: 1, Outcome: RangeOutcome.Success, Concurrency: 1 or 2 }));
        Require(summary.OutputBytes == length && summary.Windows == 1 && summary.Occurrences == pieces.Length &&
            summary.WindowKeys == distinct.Length && summary.InputHits == 0 && summary.Packs == packCount &&
            summary.Ranges == expected.Length && summary.Fetched == received && summary.Authenticated == 0 &&
            summary.Rejections == 0);
        Record(phase, offset, length, summary.Occurrences, summary.WindowKeys, summary.Packs, summary.Ranges,
            calls, received, summary.Authenticated, _attempts.Max(x => x.Concurrency), elapsed);
    }

    internal async Task RejectStaleAsync(RemoteMetadataPin held, Image first, Image second, CancellationToken ct)
    {
        const string phase = "wrongVersion";
        const string path = "rejected.bin";
        long start = Start(phase);
        var old = _sources[first.Added.PackId.Value];
        var other = _sources[second.Added.PackId.Value];
        Require(old.Validator != other.Validator);
        var http = _http!;
        _attempts.Clear();
        int requests = http.Requests;
        long received = http.ReceivedBytes;
        try
        {
            await held.ToNewFileAsync(first.Ordinal(held), 0, 1, path,
                p => http.BindPack(p, old.Target, other.Validator, multipart: false), Policy, ct: ct)
                .ConfigureAwait(false);
            throw new InvalidDataException("Stale transport validator accepted.");
        }
        catch (HttpRequestException e) when (e.StatusCode == HttpStatusCode.PreconditionFailed)
        {
            Require(!File.Exists(path) && !Directory.EnumerateFiles(".", "restore-*.tmp").Any() &&
                http.Requests == requests + 1 && http.ReceivedBytes == received &&
                _attempts.Single() is { Number: 1, Parts: 1, Outcome: RangeOutcome.Permanent });
            Record(phase, 1, (int)e.StatusCode.Value, 0, Microseconds(start));
        }
    }
}
