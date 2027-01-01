using System.Net;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.Remote;

// null requests a GET. "*" requests a create-if-absent PUT. A strong
// quoted ETag requests a conditional replacement. Only the query of the
// exact object URL may change. The caller manages credentials and expiry.
internal delegate ValueTask<Uri> RemoteObjectGrant(string key, string? writeCondition, CancellationToken ct);

internal sealed partial class MetadataHttpSource
{
    private ValueTask<Uri> TargetAsync(string relative, string? condition, CancellationToken ct) =>
        AuthorizeAsync(_client.BaseAddress!, relative, condition, _grant, ct);

    internal static async ValueTask<Uri> AuthorizeAsync(Uri origin, string relative, string? condition,
        RemoteObjectGrant? grant, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        if (relative.Length is < 1 or > 512 || relative.StartsWith('/') || relative.EndsWith('/') ||
            relative.Contains("//", StringComparison.Ordinal) || relative.Contains("..", StringComparison.Ordinal) ||
            relative.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not ('.' or '-' or '/')))
            throw new ArgumentException("Expected a repository object name.", nameof(relative));
        var target = new Uri(origin, relative);
        if (!origin.IsBaseOf(target) || target.AbsolutePath != origin.AbsolutePath + relative)
            throw new ArgumentException("Expected an object within the configured origin.", nameof(relative));
        if (grant == null) return target;

        Uri supplied;
        try
        {
            supplied = await grant(relative, condition, ct).ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            throw new OperationCanceledException(ct);
        }
        catch (Exception ex) when (ex is not OutOfMemoryException)
        {
            // A signer can include credentials in exception text.
            throw new UnauthorizedAccessException("Could not authorize the object request.");
        }
        ct.ThrowIfCancellationRequested();
        if (supplied == null || !supplied.IsAbsoluteUri || supplied.UserInfo.Length != 0 ||
            supplied.Fragment.Length != 0 || supplied.AbsoluteUri.Length > 16 << 10 ||
            supplied.GetLeftPart(UriPartial.Path) != target.GetLeftPart(UriPartial.Path))
            throw new UnauthorizedAccessException("Object authorization changed the origin or key.");
        return supplied;
    }

    // One bounded transaction lane. A false result is a precondition
    // failure. It never authenticates the existing or overwritten bytes.
    internal async Task<bool> PutAsync(string key, Stream body, EntityTagHeaderValue? expected,
        Action? sending, (long Length, Hash256 Digest)? image, CancellationToken ct)
    {
        bool reference = key.StartsWith("ref-", StringComparison.Ordinal) &&
            key.EndsWith(".head", StringComparison.Ordinal);
        if (reference != (sending != null) || reference == image.HasValue ||
            (!reference && expected != null) || expected?.IsWeak == true || body.Position != 0 ||
            (reference && body.Length != RefBytes))
            throw new InvalidDataException("Invalid conditional write.");
        if (expected != null) _ = RefValidator(expected.Tag);
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(_timeout);
        var token = timeout.Token;
        try
        {
            var target = await TargetAsync(key, expected?.Tag ?? "*", token).ConfigureAwait(false);
            if (image is { } sealedBody)
            {
                // Check the same open handle after the last callback and
                // before sending anything. A changed input must not occupy
                // an immutable name even if the ref stays unchanged.
                if (body.Length != sealedBody.Length ||
                    !Hash256.FromBytes(await SHA256.HashDataAsync(body, token).ConfigureAwait(false))
                        .FixedTimeEquals(sealedBody.Digest) ||
                    body.Position != sealedBody.Length || body.Length != sealedBody.Length)
                    throw new InvalidDataException("Unstable local object.");
                body.Position = 0;
            }
            using var request = new HttpRequestMessage(HttpMethod.Put, target);
            if (expected == null) request.Headers.IfNoneMatch.Add(EntityTagHeaderValue.Any);
            else request.Headers.IfMatch.Add(expected);
            request.Content = new StreamContent(body, _buffer.Length);
            request.Content.Headers.ContentLength = body.Length;
            token.ThrowIfCancellationRequested();
            sending?.Invoke();
            using var response = await _client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token)
                .ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
            if (response.StatusCode == HttpStatusCode.PreconditionFailed) return false;
            if (response.StatusCode is not (HttpStatusCode.OK or HttpStatusCode.Created or HttpStatusCode.NoContent))
                throw new HttpRequestException("Object PUT rejected.", null, response.StatusCode);
            return true;
        }
        catch (HttpRequestException error)
        {
            throw new HttpRequestException(error.HttpRequestError, "Remote PUT failed.", null, error.StatusCode);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            throw new OperationCanceledException(ct);
        }
        catch (OperationCanceledException) when (timeout.IsCancellationRequested)
        {
            throw new TimeoutException("Timed out writing the remote object.");
        }
    }
}
