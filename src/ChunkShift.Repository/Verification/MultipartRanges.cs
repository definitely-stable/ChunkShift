using System.Globalization;
using System.Net.Http.Headers;
using System.Text;

namespace ChunkShift.Repository;

// Private transfer destinations, sorted and non-overlapping. The HTTP
// parser compares all parts to the request before copying any bytes.
internal readonly record struct TransferPart(long Offset, Memory<byte> Bytes);
internal delegate ValueTask RangeBatchRead(long length, ReadOnlyMemory<TransferPart> requests, CancellationToken ct);

internal static class MultipartRanges
{
    private const int HeaderLimit = 2048;
    private const int BoundaryLimit = 70;
    private const int LineLimit = 1024;

    internal static int ValidateRequest(long length, ReadOnlySpan<TransferPart> requests)
    {
        if (length <= 0 || requests.Length is < 2 or > FetchPolicy.MaximumParts)
            throw new ArgumentOutOfRangeException(nameof(requests));
        long end = 0;
        int bytes = 0;
        for (int i = 0; i < requests.Length; ++i)
        {
            var request = requests[i];
            if (request.Offset < end || request.Bytes.IsEmpty || request.Bytes.Length > length - request.Offset ||
                request.Bytes.Length > FetchPolicy.MaximumRequest - bytes)
                throw new ArgumentOutOfRangeException(nameof(requests));
            for (int j = 0; j < i; ++j)
                if (requests[j].Bytes.Span.Overlaps(request.Bytes.Span))
                    throw new ArgumentException("Overlapping multipart destinations.", nameof(requests));
            bytes += request.Bytes.Length;
            end = request.Offset + request.Bytes.Length;
        }
        return bytes;
    }

    // RFC 9110 section 14.6 permits leading CRLF. Support one empty
    // opening line, as emitted by nginx. No general preamble scanning.
    private const int LeadingLine = 2;

    internal static int MaximumBody(int requested, int count) =>
        checked(LeadingLine + requested + count * (HeaderLimit + BoundaryLimit + 6) + BoundaryLimit + 6);

    internal static byte[] Delimiter(string contentType)
    {
        if (!MediaTypeHeaderValue.TryParse(contentType, out var type) ||
            !string.Equals(type.MediaType, "multipart/byteranges", StringComparison.OrdinalIgnoreCase) ||
            type.Parameters.Count != 1)
            throw new InvalidDataException("Expected one multipart byte-range boundary.");
        var parameter = type.Parameters.Single();
        if (!parameter.Name.Equals("boundary", StringComparison.OrdinalIgnoreCase) ||
            parameter.Value is not { Length: > 0 } value)
            throw new InvalidDataException("Missing multipart boundary.");
        if (value.Length >= 2 && value[0] == '"' && value[^1] == '"') value = value[1..^1];
        if (value.Length is < 1 or > BoundaryLimit)
            throw new InvalidDataException("Invalid boundary length.");
        foreach (var c in value)
            if (!char.IsAsciiLetterOrDigit(c) && !"'()+_,-./:=?".Contains(c))
                throw new InvalidDataException("Invalid boundary character.");
        return Encoding.ASCII.GetBytes("--" + value);
    }

    // A deliberately narrow binary MIME profile, with CRLF framing and
    // no preamble, epilogue, transfer codecs or folded/ambiguous headers.
    // Parse by the requested lengths, never by scanning payload for tokens.
    internal static void Copy(ReadOnlySpan<byte> body, ReadOnlySpan<byte> delimiter, long length,
        ReadOnlySpan<TransferPart> requests, CancellationToken ct)
    {
        ValidateRequest(length, requests);
        if (delimiter.Length is < 3 or > BoundaryLimit + 2)
            throw new InvalidDataException("Invalid multipart request.");
        Span<int> positions = stackalloc int[FetchPolicy.MaximumParts];
        positions.Fill(-1);
        var remaining = body.StartsWith("\r\n"u8) ? body[LeadingLine..] : body;
        for (int i = 0; i < requests.Length; ++i)
        {
            ct.ThrowIfCancellationRequested();
            Consume(ref remaining, delimiter);
            Consume(ref remaining, "\r\n"u8);
            int header = remaining.Length;
            bool typed = false;
            ContentRangeHeaderValue? range = null;
            long? size = null;
            while (true)
            {
                int end = remaining[..Math.Min(remaining.Length, LineLimit + 2)].IndexOf("\r\n"u8);
                if (end < 0 || header - remaining.Length + end + 2 > HeaderLimit)
                    throw new InvalidDataException("Missing or excessive multipart headers.");
                var bytes = remaining[..end];
                remaining = remaining[(end + 2)..];
                if (end == 0) break;
                if (bytes.ContainsAnyExceptInRange((byte)32, (byte)126))
                    throw new InvalidDataException("Invalid part header characters.");
                string field = Encoding.ASCII.GetString(bytes);
                int colon = field.IndexOf(':');
                if (colon < 1) throw new InvalidDataException("Invalid part header.");
                string name = field[..colon];
                string value = field[(colon + 1)..].Trim(' ');
                if (name.Equals("Content-Range", StringComparison.OrdinalIgnoreCase) && range == null &&
                    ContentRangeHeaderValue.TryParse(value, out range) &&
                    range.Unit.Equals("bytes", StringComparison.OrdinalIgnoreCase) && range.Length == length &&
                    range.HasRange) continue;
                if (name.Equals("Content-Length", StringComparison.OrdinalIgnoreCase) && size == null &&
                    long.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out long declared))
                {
                    size = declared;
                    continue;
                }
                if (!typed && name.Equals("Content-Type", StringComparison.OrdinalIgnoreCase) &&
                    value.Equals("application/octet-stream", StringComparison.OrdinalIgnoreCase))
                {
                    typed = true;
                    continue;
                }
                throw new InvalidDataException("Unexpected, invalid or repeated part header.");
            }

            int index = -1;
            for (int j = 0; j < requests.Length; ++j)
            {
                var item = requests[j];
                if (range?.From == item.Offset && range.To == item.Offset + item.Bytes.Length - 1)
                {
                    index = j;
                    break;
                }
            }
            if (index < 0 || positions[index] >= 0)
                throw new InvalidDataException("Wrong or repeated multipart interval.");
            int count = requests[index].Bytes.Length;
            if (count > remaining.Length || size != null && size != count)
                throw new InvalidDataException("Invalid multipart interval size.");
            positions[index] = body.Length - remaining.Length;
            remaining = remaining[count..];
            Consume(ref remaining, "\r\n"u8);
        }
        Consume(ref remaining, delimiter);
        Consume(ref remaining, "--"u8);
        if (!remaining.IsEmpty && !remaining.SequenceEqual("\r\n"u8))
            throw new InvalidDataException("Unexpected multipart tail.");

        for (int i = 0; i < requests.Length; ++i)
        {
            ct.ThrowIfCancellationRequested();
            body.Slice(positions[i], requests[i].Bytes.Length).CopyTo(requests[i].Bytes.Span);
        }
    }

    private static void Consume(ref ReadOnlySpan<byte> remaining, ReadOnlySpan<byte> expected)
    {
        if (!remaining.StartsWith(expected)) throw new InvalidDataException("Invalid multipart framing.");
        remaining = remaining[expected.Length..];
    }
}
