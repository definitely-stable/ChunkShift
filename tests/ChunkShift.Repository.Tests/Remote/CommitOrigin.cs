using System.Collections.Concurrent;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;

namespace ChunkShift.Repository.Tests.Remote;

// Only the local publication tests use this bounded HTTP/1.1 fixture.
// One connection per request. State transitions run on a single lane.
internal sealed class CommitOrigin : IAsyncDisposable
{
    internal sealed record Transfer(string Verb, string Key, string Query, string? Match, string? Absent, byte[] Body);
    internal sealed record Reply(string Status, byte[] Bytes, string? Tag = null, bool Drop = false);
    internal readonly ConcurrentDictionary<string, byte[]> Files = new(StringComparer.Ordinal);
    internal readonly ConcurrentQueue<Transfer> Calls = new();
    internal Func<Transfer, Reply?>? Before { get; set; }
    internal Func<Transfer, Reply, Reply>? After { get; set; }
    private readonly TcpListener _server = new(IPAddress.Loopback, 0);
    private readonly CancellationTokenSource _stop = new();
    private readonly Task _loop;
    internal Uri Origin { get; }

    internal CommitOrigin()
    {
        _server.Start();
        Origin = new Uri($"http://{_server.LocalEndpoint}/bucket/");
        _loop = RunAsync(_stop.Token);
    }

    private async Task RunAsync(CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            TcpClient accepted;
            try { accepted = await _server.AcceptTcpClientAsync(ct); }
            catch (SocketException error) when (ct.IsCancellationRequested &&
                                                error.SocketErrorCode == SocketError.OperationAborted)
            {
                // Windows can report a cancelled accept as ERROR_OPERATION_ABORTED.
                return;
            }
            using var client = accepted;
            using var stream = client.GetStream();
            try
            {
                var call = await ReadAsync(stream, ct);
                if (call == null) continue;
                Calls.Enqueue(call);
                var result = Before?.Invoke(call) ?? Handle(call);
                result = After?.Invoke(call, result) ?? result;
                if (result.Drop) continue;
                string tag = result.Tag == null ? "" : $"ETag: {result.Tag}\r\n";
                string header = FormattableString.Invariant(
                    $"HTTP/1.1 {result.Status}\r\n{tag}Content-Length: {result.Bytes.Length}\r\nConnection: close\r\n\r\n");
                await stream.WriteAsync(Encoding.ASCII.GetBytes(header), ct);
                if (result.Bytes.Length != 0) await stream.WriteAsync(result.Bytes, ct);
            }
            catch (IOException) { /* client closed before accepting the response */ }
        }
    }

    private static async Task<Transfer?> ReadAsync(NetworkStream stream, CancellationToken ct)
    {
        byte[] buffer = new byte[16384];
        int length = 0, end = -1;
        while (end < 0 && length < buffer.Length)
        {
            int read = await stream.ReadAsync(buffer.AsMemory(length), ct);
            if (read == 0) return null;
            length += read;
            end = buffer.AsSpan(0, length).IndexOf("\r\n\r\n"u8);
        }
        if (end < 0) throw new InvalidDataException("Test headers too large.");
        string[] lines = Encoding.ASCII.GetString(buffer, 0, end).Split("\r\n");
        var first = lines[0].Split(' ');
        var path = first[1].Split('?', 2);
        if (!path[0].StartsWith("/bucket/", StringComparison.Ordinal))
            throw new InvalidDataException("Unexpected test prefix.");
        var headers = lines.Skip(1).Select(line => line.Split(':', 2))
            .ToDictionary(h => h[0], h => h[1].Trim(), StringComparer.OrdinalIgnoreCase);
        int size = int.Parse(headers.GetValueOrDefault("Content-Length", "0"), CultureInfo.InvariantCulture);
        if ((uint)size > 8 << 20) throw new InvalidDataException("Test body too large.");
        int buffered = length - end - 4;
        byte[] body = new byte[size];
        buffer.AsSpan(end + 4, buffered).CopyTo(body);
        await stream.ReadExactlyAsync(body.AsMemory(buffered), ct);
        return new(first[0], path[0]["/bucket/".Length..], path.Length == 1 ? "" : path[1],
            headers.GetValueOrDefault("If-Match"), headers.GetValueOrDefault("If-None-Match"), body);
    }

    private Reply Handle(Transfer call)
    {
        Files.TryGetValue(call.Key, out var current);
        string? tag = current == null ? null : Tag(current);
        if (call.Match != null && call.Match != tag || call.Absent == "*" && current != null)
            return new("412 Precondition Failed", []);
        if (call.Verb == "GET")
            return current == null ? new("404 Not Found", []) : new("200 OK", current, tag);
        if (call.Verb != "PUT" || call.Absent != "*" && call.Match == null)
            return new("405 Not Allowed", []);
        Files[call.Key] = call.Body;
        return new("200 OK", [], Tag(call.Body));
    }

    internal static string Tag(byte[] bytes) => "\"" + Convert.ToHexStringLower(SHA256.HashData(bytes)) + "\"";

    public async ValueTask DisposeAsync()
    {
        await _stop.CancelAsync();
        try { await _loop; }
        catch (OperationCanceledException) when (_stop.IsCancellationRequested) { }
        finally
        {
            _server.Stop();
            _stop.Dispose();
        }
    }
}
