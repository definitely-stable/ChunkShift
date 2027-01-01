using System.Globalization;
using System.Net;
using System.Net.Http.Headers;

namespace ChunkShift.Repository;

internal enum RangeOutcome
{
    Success, Transient, Timeout, Throttle, RefreshAuthorization, Authorization,
    CapabilityMismatch, InvalidResponse, Cancelled, Permanent
}

internal readonly record struct HttpRangeAttempt(int Number, int Parts, int Concurrency, int Limit,
    RangeOutcome Outcome, TimeSpan Elapsed);

internal sealed partial class HttpRangeSource
{
    // A version-pinned URL may be renewed after explicit authorization
    // failure. Do not retain, print or transfer it across paths or origins.
    private readonly Func<Uri, CancellationToken, ValueTask<Uri?>>? _renew;
    private readonly Action<HttpRangeAttempt>? _observe;
    private int _multipart; // 0 unknown, 1 observed, -1 disabled for the lifetime of this endpoint
    internal bool? MultipartAvailable => Volatile.Read(ref _multipart) switch { 0 => null, > 0 => true, _ => false };

    internal RangeEndpoint Endpoint(RangePack pack, bool multipart = false, RangeOutboard? proof = null)
    {
        var pin = Volatile.Read(ref _primary);
        ObjectDisposedException.ThrowIf(pin == null, this);
        return Endpoint(pack, pin, multipart, proof);
    }

    internal RangeEndpoint BindPack(RangePack pack, Uri uri, string strongETag, string? versionId = null,
        bool multipart = false, RangeOutboard? proof = null) =>
        Endpoint(pack, Related(uri, strongETag, versionId), multipart, proof);

    private RangeEndpoint Endpoint(RangePack pack, Pin pin, bool multipart, RangeOutboard? proof)
    {
        ValueTask Read(long offset, long total, Memory<byte> output, CancellationToken ct) =>
            ReadPartAsync(pin, offset, total, output, ct);
        ValueTask Batch(long total, ReadOnlyMemory<TransferPart> requests, CancellationToken ct) =>
            ReadManyAsync(pin, total, requests, ct);
        return new(pack, Read, proof) { Batch = multipart ? Batch : null, Remote = true };
    }

    private async ValueTask ReadManyAsync(Pin pin, long total, ReadOnlyMemory<TransferPart> requests,
        CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        ObjectDisposedException.ThrowIf(Volatile.Read(ref _primary) == null, this);
        if (requests.Length is < 2 or > FetchPolicy.MaximumParts)
            throw new ArgumentOutOfRangeException(nameof(requests));
        var parts = requests.ToArray();
        int bytes = MultipartRanges.ValidateRequest(total, parts);
        if (bytes <= _maxBytes && Volatile.Read(ref _multipart) >= 0)
        {
            if (await RequestAsync(pin, 0, total, default, parts, ct).ConfigureAwait(false))
            {
                Interlocked.CompareExchange(ref _multipart, 1, 0);
                return;
            }
            Interlocked.Exchange(ref _multipart, -1);
        }

        // Release admission and dispose the unsupported response before
        // making any single request. A one-slot endpoint must make progress.
        foreach (var part in parts)
            await ReadPartAsync(pin, part.Offset, total, part.Bytes, ct).ConfigureAwait(false);
    }

    private async ValueTask ReadPartAsync(Pin pin, long offset, long total, Memory<byte> output, CancellationToken ct)
    {
        if (offset < 0 || total < 0 || output.Length > total - offset || output.Length > FetchPolicy.MaximumRequest)
            throw new ArgumentOutOfRangeException(nameof(output));
        do
        {
            int take = Math.Min(output.Length, _maxBytes);
            await ReadPinnedAsync(pin, offset, total, output[..take], ct).ConfigureAwait(false);
            offset += take;
            output = output[take..];
        } while (!output.IsEmpty);
    }

    private async ValueTask<Pin> RenewAsync(Pin pin, CancellationToken ct)
    {
        try
        {
            Uri? uri = await _renew!(pin.Uri, ct).ConfigureAwait(false);
            ct.ThrowIfCancellationRequested();
            if (uri != null && uri.IsAbsoluteUri && uri.AbsolutePath == pin.Uri.AbsolutePath)
                return Related(uri, pin.ETag.Tag, pin.Version);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { throw; }
        catch (Exception ex) when (ex is ArgumentException or IOException or HttpRequestException or
            UnauthorizedAccessException or InvalidOperationException or FormatException)
        {
            // Callers can put credentials in the exception text.
        }
        throw new HttpRequestException("Range authorization renewal failed.", null, HttpStatusCode.Forbidden);
    }

    private static RangeHeaderValue RequestedRanges(TransferPart[] parts)
    {
        var range = new RangeHeaderValue();
        foreach (var part in parts)
            range.Ranges.Add(new(part.Offset, part.Offset + part.Bytes.Length - 1));
        return range;
    }

    private static bool Unsupported(Pin pin, HttpResponseMessage response, long total, TransferPart[] parts)
    {
        // Unsupported methods and well-formed range rejections are capability
        // information only. Never accept bytes from a downgraded response.
        if (response.StatusCode == HttpStatusCode.NotImplemented) return true;
        var content = response.Content.Headers;
        if (response.StatusCode == HttpStatusCode.RequestedRangeNotSatisfiable)
        {
            if (Single(content, "Content-Range") is { } unsatisfied &&
                (!ContentRangeHeaderValue.TryParse(unsatisfied, out var extent) || extent.HasRange ||
                 extent.Length != total || !extent.Unit.Equals("bytes", StringComparison.OrdinalIgnoreCase)))
                throw new InvalidDataException("Object size changed during range rejection.");
            return true;
        }
        if (response.StatusCode is not (HttpStatusCode.OK or HttpStatusCode.PartialContent)) return false;
        ValidatePin(pin, response);
        if (response.StatusCode == HttpStatusCode.OK)
        {
            if (Single(content, "Content-Range") != null || Single(content, "Content-Length") is { } length &&
                (!long.TryParse(length, NumberStyles.None, CultureInfo.InvariantCulture, out var n) || n != total))
                throw new InvalidDataException("Invalid ignored multipart response.");
            return true;
        }
        if (Single(content, "Content-Type")?.StartsWith("multipart/", StringComparison.OrdinalIgnoreCase) == true)
            return false;
        // An origin can ignore all but one range, or coalesce the whole
        // request. Recognize exactly these extents and discard the body.
        if (!ContentRangeHeaderValue.TryParse(Single(content, "Content-Range"), out var range) ||
            range.Length != total || !range.Unit.Equals("bytes", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Invalid single response to multiple ranges.");
        foreach (var part in parts)
            if (range.From == part.Offset && range.To == part.Offset + part.Bytes.Length - 1)
            {
                ValidateHeaders(pin, response, part.Offset, total, part.Bytes.Length);
                return true;
            }
        if (range.From == parts[0].Offset && range.To == parts[^1].Offset + parts[^1].Bytes.Length - 1 &&
            range.To - range.From < int.MaxValue)
        {
            ValidateHeaders(pin, response, range.From.Value, total, (int)(range.To.Value - range.From.Value + 1));
            return true;
        }
        throw new InvalidDataException("Unexpected single response to multiple ranges.");
    }

    private async Task ReadMultipartAsync(HttpResponseMessage response, long total, TransferPart[] parts,
        CancellationToken ct)
    {
        var content = response.Content.Headers;
        byte[] delimiter = MultipartRanges.Delimiter(Single(content, "Content-Type") ?? "");
        int bytes = parts.Sum(p => p.Bytes.Length);
        int limit = MultipartRanges.MaximumBody(bytes, parts.Length);
        var length = Single(content, "Content-Length");
        if (Single(content, "Content-Range") != null ||
            length != null && (!int.TryParse(length, NumberStyles.None, CultureInfo.InvariantCulture, out int n) ||
                n < bytes || n > limit))
            throw new InvalidDataException("Invalid multipart extent.");
        using var body = await response.Content.ReadAsStreamAsync(ct).ConfigureAwait(false);
        byte[] buffer = new byte[limit + 1];
        int used = 0;
        while (used < buffer.Length)
        {
            int read = await body.ReadAsync(buffer.AsMemory(used), ct).ConfigureAwait(false);
            if (read == 0) break;
            Interlocked.Add(ref _received, read);
            used += read;
        }
        if (used > limit || response.TrailingHeaders.NonValidated.Count != 0)
            throw new InvalidDataException("Excessive multipart body or unexpected trailers.");
        MultipartRanges.Copy(buffer.AsSpan(0, used), delimiter, total, parts, ct);
    }
}
