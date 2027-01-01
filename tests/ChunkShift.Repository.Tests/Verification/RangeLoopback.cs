using System.Globalization;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Text;

namespace ChunkShift.Repository.Tests;

/// <summary>HTTP/1.1 fixture for the tests and the local lab. The caller owns the object bytes.</summary>
internal sealed class RangeLoopback : IAsyncDisposable
{
    internal readonly record struct Request(int Number, string Line, IReadOnlyDictionary<string, string> Headers);

    private readonly TcpListener _listener = new(IPAddress.Loopback, 0);
    private readonly CancellationTokenSource _stop = new();
    private readonly Task _loop;
    private int _requests, _connections;

    internal Uri Uri { get; }
    internal int Requests => Volatile.Read(ref _requests);
    internal int Connections => Volatile.Read(ref _connections);

    internal RangeLoopback(ReadOnlyMemory<byte> data, string etag = "\"test-v1\"", string? versionId = null)
        : this((request, stream, ct) => RespondAsync(request, stream, data, etag, versionId, ct))
    {
    }

    internal static async Task RespondAsync(Request request, NetworkStream stream,
        ReadOnlyMemory<byte> data, string etag, string? versionId, CancellationToken ct)
    {
        if (!request.Line.StartsWith("GET ", StringComparison.Ordinal) ||
            !request.Headers.TryGetValue("If-Match", out var match) || match != etag)
        {
            await stream.WriteAsync("HTTP/1.1 412 Precondition Failed\r\nContent-Length: 0\r\n\r\n"u8.ToArray(), ct);
            return;
        }
        if (!request.Headers.TryGetValue("Range", out var value) ||
            !RangeHeaderValue.TryParse(value, out var range) || range.Unit != "bytes" ||
            range.Ranges.Count != 1 || range.Ranges.Single() is not { From: long start, To: long end } ||
            start > end || end >= data.Length)
        {
            await stream.WriteAsync("HTTP/1.1 416 Range Not Satisfiable\r\nContent-Length: 0\r\n\r\n"u8.ToArray(), ct);
            return;
        }

        var bytes = data.Slice((int)start, (int)(end - start + 1));
        string version = versionId == null ? "" : $"x-amz-version-id: {versionId}\r\n";
        string headers = string.Create(CultureInfo.InvariantCulture,
            $"HTTP/1.1 206 Partial Content\r\nContent-Range: bytes {start}-{end}/{data.Length}\r\n" +
            $"Content-Length: {bytes.Length}\r\nETag: {etag}\r\n{version}\r\n");
        await stream.WriteAsync(Encoding.ASCII.GetBytes(headers), ct);
        await stream.WriteAsync(bytes, ct);
    }

    internal RangeLoopback(Func<Request, NetworkStream, CancellationToken, Task> respond)
    {
        _listener.Start();
        Uri = new Uri($"http://{_listener.LocalEndpoint}/pack");
        _loop = AcceptAsync(respond, _stop.Token);
    }

    private async Task AcceptAsync(Func<Request, NetworkStream, CancellationToken, Task> respond, CancellationToken ct)
    {
        var clients = new List<Task>();
        try
        {
            while (true)
            {
                var client = await _listener.AcceptTcpClientAsync(ct).ConfigureAwait(false);
                Interlocked.Increment(ref _connections);
                clients.RemoveAll(static task => task.IsCompletedSuccessfully);
                clients.Add(ServeAsync(client, respond, ct));
            }
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { }
        await Task.WhenAll(clients).ConfigureAwait(false);
    }

    private async Task ServeAsync(TcpClient client, Func<Request, NetworkStream, CancellationToken, Task> respond,
        CancellationToken ct)
    {
        using (client)
        {
            client.NoDelay = true;
            using var stream = client.GetStream();
            using var reader = new StreamReader(stream, Encoding.ASCII, leaveOpen: true);
            try
            {
                while (await reader.ReadLineAsync(ct).ConfigureAwait(false) is { } line)
                {
                    var headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    while (await reader.ReadLineAsync(ct).ConfigureAwait(false) is { Length: > 0 } header)
                    {
                        int split = header.IndexOf(':');
                        headers.Add(header[..split], header[(split + 1)..].Trim());
                    }
                    var request = new Request(Interlocked.Increment(ref _requests), line, headers);
                    await respond(request, stream, ct).ConfigureAwait(false);
                }
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested) { }
            catch (IOException) { } // The client can reject a response before the body finishes.
        }
    }

    public async ValueTask DisposeAsync()
    {
        _stop.Cancel();
        try { await _loop.ConfigureAwait(false); }
        finally
        {
            _listener.Stop();
            _stop.Dispose();
        }
    }
}
