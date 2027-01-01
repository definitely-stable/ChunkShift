using System.Diagnostics;
using System.Globalization;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
#if !NET11_0_OR_GREATER
using ZstdSharp;
#endif

namespace ChunkShift.VerticalsLab;

internal static class LabMetrics
{
    internal const int DefaultZstdQuality = 3;

    internal static string CurrentTfm =>
#if NET11_0_OR_GREATER
        "net11.0";
#else
        "net10.0";
#endif

    internal static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = false,
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
    };

    internal static long ReadVmHwmBytes()
    {
        const string procStatusPath = "/proc/self/status";
        if (File.Exists(procStatusPath))
        {
            foreach (string line in File.ReadLines(procStatusPath))
            {
                if (!line.StartsWith("VmHWM:", StringComparison.Ordinal))
                {
                    continue;
                }

                ReadOnlySpan<char> valueSpan = line.AsSpan("VmHWM:".Length).Trim();
                int spaceIndex = valueSpan.IndexOf(' ');
                if (spaceIndex > 0)
                {
                    valueSpan = valueSpan[..spaceIndex];
                }

                if (long.TryParse(valueSpan, NumberStyles.Integer, CultureInfo.InvariantCulture, out long kib))
                {
                    return kib * 1024L;
                }
            }
        }

        using Process current = Process.GetCurrentProcess();
        return current.PeakWorkingSet64;
    }

    internal static async Task<string> ComputeSha256HexAsync(string filePath, CancellationToken cancellationToken)
    {
        using var hasher = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        byte[] buffer = new byte[256 * 1024];

        await using var stream = new FileStream(
            filePath,
            new FileStreamOptions
            {
                Mode = FileMode.Open,
                Access = FileAccess.Read,
                Share = FileShare.Read,
                BufferSize = 256 * 1024,
                Options = FileOptions.Asynchronous | FileOptions.SequentialScan,
            });

        int read;
        while ((read = await stream.ReadAsync(buffer, cancellationToken).ConfigureAwait(false)) > 0)
        {
            hasher.AppendData(buffer, 0, read);
        }

        return Convert.ToHexStringLower(hasher.GetHashAndReset());
    }

    internal static Stream CreateZstdCompressionStream(Stream destination, int quality = DefaultZstdQuality)
    {
#if NET11_0_OR_GREATER
        var options = new ZstandardCompressionOptions
        {
            Quality = quality,
            AppendChecksum = false,
        };
        return new ZstandardStream(destination, options, leaveOpen: true);
#else
        return new CompressionStream(destination, level: quality, bufferSize: 0, leaveOpen: true);
#endif
    }

    internal static async Task<long> MeasureZstdFileBytesAsync(
        string filePath,
        int quality,
        CancellationToken cancellationToken)
    {
        using var counter = new CountingStream();
        await using (Stream zstd = CreateZstdCompressionStream(counter, quality))
        {
            await using var source = new FileStream(
                filePath,
                new FileStreamOptions
                {
                    Mode = FileMode.Open,
                    Access = FileAccess.Read,
                    Share = FileShare.Read,
                    BufferSize = 256 * 1024,
                    Options = FileOptions.Asynchronous | FileOptions.SequentialScan,
                });

            await source.CopyToAsync(zstd, 256 * 1024, cancellationToken).ConfigureAwait(false);
        }

        return counter.BytesWritten;
    }

    internal static long MeasureZstdBufferBytes(ReadOnlySpan<byte> data, int quality = DefaultZstdQuality)
    {
        using var counter = new CountingStream();
        using (Stream zstd = CreateZstdCompressionStream(counter, quality))
        {
            zstd.Write(data);
        }

        return counter.BytesWritten;
    }

    internal static double SafeRatio(long numerator, long denominator) =>
        denominator > 0 ? (double)numerator / denominator : 0.0;

    internal static double SavingsRatio(long actualBytes, long baselineBytes) =>
        baselineBytes > 0 ? 1.0 - ((double)actualBytes / baselineBytes) : 0.0;

    internal static double ElapsedMs(long startTimestamp) =>
        Stopwatch.GetElapsedTime(startTimestamp).TotalMilliseconds;

    internal static void WriteJsonStdout<T>(T value)
    {
        string json = JsonSerializer.Serialize(value, JsonOptions);
        Console.Out.WriteLine(json);
    }

    internal static void LogStderr(string message)
    {
        Console.Error.WriteLine(message);
    }
}

internal sealed class CountingStream : Stream
{
    private long _bytesWritten;

    internal long BytesWritten => _bytesWritten;

    public override bool CanRead => false;
    public override bool CanSeek => false;
    public override bool CanWrite => true;
    public override long Length => _bytesWritten;

    public override long Position
    {
        get => _bytesWritten;
        set => throw new NotSupportedException();
    }

    public override void Flush()
    {
    }

    public override Task FlushAsync(CancellationToken cancellationToken) => Task.CompletedTask;

    public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

    public override void SetLength(long value) => throw new NotSupportedException();

    public override void Write(byte[] buffer, int offset, int count)
    {
        ArgumentNullException.ThrowIfNull(buffer);
        _bytesWritten += count;
    }

    public override void Write(ReadOnlySpan<byte> buffer)
    {
        _bytesWritten += buffer.Length;
    }

    public override Task WriteAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(buffer);
        _bytesWritten += count;
        return Task.CompletedTask;
    }

    public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
    {
        _bytesWritten += buffer.Length;
        return ValueTask.CompletedTask;
    }
}

internal sealed class WorkDirPeakMonitor : IAsyncDisposable
{
    private readonly string _directory;
    private readonly CancellationTokenSource _cts = new();
    private readonly Task _pollTask;
    private long _peakBytes;
    private int _observedPendingTemp;
    private bool _stopped;

    private WorkDirPeakMonitor(string directory, TimeSpan interval)
    {
        _directory = directory;
        SampleOnce();
        _pollTask = PollLoopAsync(interval, _cts.Token);
    }

    internal bool ObservedPendingTemp => Volatile.Read(ref _observedPendingTemp) != 0;

    internal static WorkDirPeakMonitor Start(string directory, int intervalMs = 25)
    {
        Directory.CreateDirectory(directory);
        return new WorkDirPeakMonitor(directory, TimeSpan.FromMilliseconds(intervalMs));
    }

    internal async Task<long> StopAndGetPeakBytesAsync()
    {
        if (!_stopped)
        {
            _stopped = true;
            await _cts.CancelAsync().ConfigureAwait(false);
            try
            {
                await _pollTask.ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                // Expected on shutdown.
            }

            SampleOnce();
        }

        return Interlocked.Read(ref _peakBytes);
    }

    public async ValueTask DisposeAsync()
    {
        await StopAndGetPeakBytesAsync().ConfigureAwait(false);
        _cts.Dispose();
    }

    private async Task PollLoopAsync(TimeSpan interval, CancellationToken cancellationToken)
    {
        using var timer = new PeriodicTimer(interval);
        while (await timer.WaitForNextTickAsync(cancellationToken).ConfigureAwait(false))
        {
            SampleOnce();
        }
    }

    private void SampleOnce()
    {
        long total = 0;
        try
        {
            foreach (string file in Directory.EnumerateFiles(_directory, "*", SearchOption.AllDirectories))
            {
                if (file.EndsWith(".tmp", StringComparison.Ordinal))
                {
                    Volatile.Write(ref _observedPendingTemp, 1);
                }

                try
                {
                    var info = new FileInfo(file);
                    if (info.Exists)
                    {
                        total += info.Length;
                    }
                }
                catch (IOException)
                {
                    // File renamed or removed concurrently while polling.
                }
                catch (UnauthorizedAccessException)
                {
                    // Ignore transient race.
                }
            }
        }
        catch (DirectoryNotFoundException)
        {
            return;
        }
        catch (IOException)
        {
            return;
        }

        long currentPeak = Interlocked.Read(ref _peakBytes);
        while (total > currentPeak)
        {
            long prior = Interlocked.CompareExchange(ref _peakBytes, total, currentPeak);
            if (prior == currentPeak)
            {
                break;
            }

            currentPeak = prior;
        }
    }
}

internal sealed class CliArgs
{
    private readonly Dictionary<string, string> _values = new(StringComparer.Ordinal);
    private readonly HashSet<string> _flags = new(StringComparer.Ordinal);

    internal static CliArgs Parse(ReadOnlySpan<string> args)
    {
        var parsed = new CliArgs();
        for (int i = 0; i < args.Length; i++)
        {
            string token = args[i];
            if (!token.StartsWith("--", StringComparison.Ordinal))
            {
                throw new ArgumentException($"Unexpected positional argument '{token}'.");
            }

            if (i + 1 < args.Length && !args[i + 1].StartsWith("--", StringComparison.Ordinal))
            {
                parsed._values[token] = args[i + 1];
                i++;
            }
            else
            {
                parsed._flags.Add(token);
            }
        }

        return parsed;
    }

    internal string GetRequired(string name)
    {
        if (!_values.TryGetValue(name, out string? value) || string.IsNullOrWhiteSpace(value))
        {
            throw new ArgumentException($"Missing required option '{name}'.");
        }

        return value;
    }

    internal string? GetOptional(string name) =>
        _values.TryGetValue(name, out string? value) ? value : null;

    internal int GetRequiredInt(string name) =>
        int.Parse(GetRequired(name), CultureInfo.InvariantCulture);

    internal int GetOptionalInt(string name, int defaultValue) =>
        _values.TryGetValue(name, out string? raw)
            ? int.Parse(raw, CultureInfo.InvariantCulture)
            : defaultValue;

    internal long GetOptionalLong(string name, long defaultValue) =>
        _values.TryGetValue(name, out string? raw)
            ? long.Parse(raw, CultureInfo.InvariantCulture)
            : defaultValue;

    internal ulong GetRequiredUInt64(string name) =>
        ulong.Parse(GetRequired(name), CultureInfo.InvariantCulture);

    internal ulong GetOptionalUInt64(string name, ulong defaultValue) =>
        _values.TryGetValue(name, out string? raw)
            ? ulong.Parse(raw, CultureInfo.InvariantCulture)
            : defaultValue;

    internal bool HasFlag(string name) => _flags.Contains(name);

    internal static string NormalizeRelativePath(string rootDir, string fullPath)
    {
        string rel = Path.GetRelativePath(rootDir, fullPath);
        return rel.Replace('\\', '/');
    }

    internal static string BuildDeterministicJsonBytes(object payload, out byte[] utf8Bytes)
    {
        string json = JsonSerializer.Serialize(payload, LabMetrics.JsonOptions);
        utf8Bytes = Encoding.UTF8.GetBytes(json);
        return json;
    }
}
