using System.Diagnostics;
using System.Globalization;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.RemoteLab;

// The only caller is run.py over private redirected pipes. No response
// body, address, validator, credential or exception text enters a result.
internal static class Channel
{
    internal const string Ref = "ref-main.head";
    internal static string Phase { get; set; } = "startup";

    internal static void Require(bool condition)
    {
        if (!condition) throw new InvalidDataException("Remote trial invariant failed.");
    }

    internal static long Start(string phase)
    {
        Phase = phase;
        return Stopwatch.GetTimestamp();
    }

    internal static long Microseconds(long start) => Stopwatch.GetElapsedTime(start).Ticks / 10;

    internal static void Record(string phase, params long[] values) =>
        Console.WriteLine($"D\t{phase}\t{string.Join('\t', values.Select(v => v.ToString(CultureInfo.InvariantCulture)))}");

    internal static async Task<Uri> ReadTargetAsync(CancellationToken ct)
    {
        string line = await Console.In.ReadLineAsync(ct).ConfigureAwait(false) ?? throw new EndOfStreamException();
        Require(line.Length is > 0 and <= 16 * 1024);
        var target = new Uri(line, UriKind.Absolute);
        Require(target.Scheme == Uri.UriSchemeHttp && target.IdnHost == "127.0.0.1" &&
            target.UserInfo.Length == 0 && target.Fragment.Length == 0);
        return target;
    }

    internal static void Failure(Exception error)
    {
        int category = error switch
        {
            HttpRequestException => 1,
            InvalidDataException => 2,
            RemotePublicationConflictException => 3,
            RemoteOutcomeUnknownException => 4,
            UnauthorizedAccessException => 5,
            OperationCanceledException or TimeoutException => 6,
            IOException => 7,
            ArgumentException => 8,
            InvalidOperationException => 9,
            _ => 10
        };
        int status = error is HttpRequestException { StatusCode: { } http } ? (int)http : 0;
        Console.WriteLine($"F\t{Phase}\t{category}\t{status}");
    }
}

// One authorization corresponds to one application request by the publisher
// or metadata cache. Presigned pack reads are counted by the range source.
internal sealed class Grants(Uri origin)
{
    private readonly List<string> _index = [];
    internal int Gets { get; private set; }
    internal int Creates { get; private set; }
    internal int RefGets { get; private set; }
    internal int RefCreates { get; private set; }
    internal int RefUpdates { get; private set; }

    internal async ValueTask<Uri> SignAsync(string key, string? condition, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        bool head = key == Channel.Ref;
        if (condition == null)
        {
            if (head) ++RefGets;
            else ++Gets;
            if (Path.GetExtension(key) is ".gic" or ".gix") _index.Add(key);
            Console.WriteLine($"G\t{key}");
        }
        else if (condition == "*")
        {
            if (head) ++RefCreates;
            else ++Creates;
            Console.WriteLine($"C\t{key}");
        }
        else
        {
            Channel.Require(head && MetadataHttpSource.RefValidator(condition) != null);
            ++RefUpdates;
            Console.WriteLine($"U\t{key}\t{condition}");
        }
        var result = await Channel.ReadTargetAsync(ct).ConfigureAwait(false);
        var expected = new Uri(origin, key);
        Channel.Require(origin.IsBaseOf(expected) && expected.AbsolutePath == origin.AbsolutePath + key &&
            result.GetLeftPart(UriPartial.Path) == expected.AbsoluteUri && result.Query.Length != 0);
        return result;
    }

    internal void Reset()
    {
        Gets = Creates = RefGets = RefCreates = RefUpdates = 0;
        _index.Clear();
    }

    // Measure only immutable index files actually downloaded on this pin.
    // The local signer already checked every key against the wire grammar.
    internal long IndexBytes(string cache)
    {
        Channel.Require(_index.Count == 0 || _index.Count == 2 &&
            _index.Select(key => Path.GetExtension(key)).Distinct().Count() == 2);
        return _index.Sum(key => new FileInfo(Path.Combine(cache, key)).Length);
    }

    internal void Check(int gets, int creates, int refGets, int refCreates, int refUpdates) =>
        Channel.Require((Gets, Creates, RefGets, RefCreates, RefUpdates) ==
            (gets, creates, refGets, refCreates, refUpdates));

    internal void Record(string phase, int created, long bytes, long elapsed) =>
        Channel.Record(phase, Gets, Creates, RefGets, RefCreates, RefUpdates, created, bytes, elapsed);
}
