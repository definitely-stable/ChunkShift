using System.Collections.Concurrent;
using System.Net;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Remote;
using static ChunkShift.Repository.RemoteLab.Channel;

namespace ChunkShift.Repository.RemoteLab;

internal sealed partial class Program
{
    private static readonly FetchPolicy Policy = new(Parallelism: 1, GapBytes: 0,
        RequestBytes: 4 << 20, PrimaryOnly: true);

    private async Task ReadAsync(string phase, RemoteMetadataPin pin, CancellationToken ct)
    {
        bool file = phase is "file" or "after";
        string destination = phase + ".bin";
        var attempts = new ConcurrentQueue<HttpRangeAttempt>();
        _reader.Reset();
        using var source = HttpRangeSource.ForRepository(origin, _reader.SignAsync, maxConcurrency: 1,
            maxAttempts: 1, observe: attempts.Enqueue);
        RangeEndpoint Bind(RangePack pack)
        {
            Require(pack == new RangePack(pin.Head.Id.Value, _pack.PackId.Value, _pack.PackDigest.Value,
                _pack.HashSuite, _pack.PhysicalBytes, _pack.FrameCount));
            var endpoint = source.BindRepositoryPack(pack);
            Require(endpoint.Remote && endpoint.Batch == null && endpoint.Proof == null);
            ValueTask Read(long start, long total, Memory<byte> output, CancellationToken token)
            {
                Require(start == 64 && total == pack.Bytes && output.Length == _firstBytes);
                return endpoint.Read(start, total, output, token);
            }
            return endpoint with { Read = Read };
        }

        using var output = new MemoryStream();
        long start = Begin(phase);
        var summary = file
            ? await pin.ToNewFileAsync(_ordinal, Offset, Length, destination, Bind, Policy, ct: ct).ConfigureAwait(false)
            : await pin.ToStreamAsync(_ordinal, Offset, Length, output, Bind, Policy, ct: ct).ConfigureAwait(false);
        long elapsed = Microseconds(start);
        Require(summary is { OutputBytes: Length, Windows: 1, WindowKeys: 1, Occurrences: 1, Packs: 1,
            InputHits: 0, Ranges: 1, Rejections: 0, Authenticated: 0 } && summary.Fetched == _firstBytes);
        Require(source.Requests == 1 && source.Retries == 0 && source.ReceivedBytes == _firstBytes &&
            attempts.Single() is { Outcome: RangeOutcome.Success, Parts: 1, Number: 1, Concurrency: 1, Limit: 1 });
        _reader.Check(1, 0, 0, 0, 0);
        byte[] bytes = file ? await File.ReadAllBytesAsync(destination, ct).ConfigureAwait(false) : output.ToArray();
        Require(bytes.AsSpan().SequenceEqual(Fixture.Payload(false).AsSpan(Offset, Length)));
        if (!file) await File.WriteAllBytesAsync(destination, bytes, ct).ConfigureAwait(false);
        Record(phase, Offset, summary.OutputBytes, summary.WindowKeys, source.Requests, source.ReceivedBytes,
            summary.Authenticated, elapsed);
    }

    private async Task RejectScopeAsync(RemoteMetadataPin pin, CancellationToken ct)
    {
        Begin("scope");
        using var output = new MemoryStream();
        int calls = 0;
        RangeEndpoint? Never(RangePack pack)
        {
            ++calls;
            throw new InvalidDataException("A rejected read reached the binding.");
        }
        await RejectAsync<InvalidOperationException>(() =>
            pin.ToStreamAsync(_ordinal, Offset + 1, Length, output, Never, ct: ct)).ConfigureAwait(false);
        await RejectAsync<InvalidOperationException>(() =>
            pin.ToStreamAsync(1 - _ordinal, Offset, Length, output, Never, ct: ct)).ConfigureAwait(false);
        await RejectAsync<InvalidOperationException>(() =>
            pin.ToNewFileAsync(_ordinal, Offset, Length - 1, "shorter.bin", Never, ct: ct)).ConfigureAwait(false);
        Require(calls == 0 && output.Length == 0 && !File.Exists("shorter.bin"));
        Record("scope", 3, calls, output.Length);
    }

    private async Task RejectVersionAsync(RemoteMetadataPin pin, RemotePublication proof, CancellationToken ct)
    {
        // The current ref validator is real, but it does not identify this pack.
        _reader.Reset();
        long start = Begin("wrongVersion");
        var target = await _reader.SignAsync(_pack.PackId.Value.ToHexLower() + ".pack", null, ct).ConfigureAwait(false);
        var attempts = new ConcurrentQueue<HttpRangeAttempt>();
        using var source = new HttpRangeSource(target, proof.StrongETag, maxConcurrency: 1,
            maxAttempts: 1, observe: attempts.Enqueue);
        try
        {
            await pin.ToNewFileAsync(_ordinal, Offset, Length, "stale.bin",
                p => source.BindPack(p, target, proof.StrongETag, multipart: false), Policy, ct: ct).ConfigureAwait(false);
        }
        catch (HttpRequestException e) when (e.StatusCode == HttpStatusCode.PreconditionFailed)
        {
            _reader.Check(1, 0, 0, 0, 0);
            Require(!File.Exists("stale.bin") && !Directory.EnumerateFiles(".", "restore-*.tmp").Any() &&
                source.Requests == 1 && source.ReceivedBytes == 0 && source.Retries == 0 &&
                attempts.Single() is { Number: 1, Parts: 1, Outcome: RangeOutcome.Permanent });
            Record("wrongVersion", source.Requests, (int)e.StatusCode.Value, source.ReceivedBytes, Microseconds(start));
            return;
        }
        throw new InvalidDataException("Unexpected stale read success.");
    }
}
