// Compiled only by core012_scanner_probe.py in a disposable tree. The kernel's
// two ArrayPool calls route through the current source, not a production hook.
using System.Buffers;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.X86;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Chunking;
using ChunkShift.Primitives;

internal sealed class ScannerProbe(string scenario, ReadOnlyMemory<byte> data, string policy, Task gate) : Stream
{
    private static readonly AsyncLocal<ScannerProbe?> Owner = new();
    private static readonly ChunkingKernelProfile Profile = ChunkingKernelProfile.FastCdcGear(FastCdcProfile.CreateStable64K());
    private const byte Sentinel = 0xA7;
    private readonly CancellationTokenSource _stop = new();
    private readonly IOException _fault = new("probe fault");
    private readonly ChunkingKernelCounters _counters = new();
    private int _requested, _actual, _rents, _returns, _readCalls, _position, _lastEnd, _highWater, _delivered;
    private long _observedCopies, _issuedBytes;
    private int _compactions, _cleared, _lastOfferedEnd;
    private int? _readBytesAtFirstCallback;
    private bool _inRead, _inCallback, _disposed;
    private byte[]? _leased;

    internal static ScannerProbe Shared => Owner.Value ?? throw new InvalidOperationException("missing scan owner");

    private static void Require(bool valid, string detail)
    {
        if (!valid)
        {
            throw new InvalidDataException(detail);
        }
    }

    // One case deliberately supplies a larger bucket, exercising the distinction
    // between the kernel request, exposed destinations and physical array size.
    private int PoolRequest => scenario == "oversized-bucket" ? _requested + 1 : _requested;

    internal byte[] Rent(int minimum)
    {
        Require(++_rents == 1, "duplicate rental");
        _requested = minimum;
        _leased = ArrayPool<byte>.Shared.Rent(PoolRequest);
        _actual = _leased.Length;
        Require(_actual >= PoolRequest, "rental shorter than requested");
        _leased.AsSpan().Fill(Sentinel);
        return _leased;
    }

    internal void Return(byte[] buffer, bool clearArray = false)
    {
        Require(ReferenceEquals(buffer, _leased) && ++_returns == 1, "wrong or duplicate return");
        Require(!_inRead && !_inCallback, "premature return");
        Require(clearArray == (policy == "full"), "wrong clearArray argument");
        _leased = null;
        ArrayPool<byte>.Shared.Return(buffer, clearArray);

        // Only inspect a fresh lease of our own tagged buffer. This diagnostic
        // requires a same-thread pool hit and fails closed if none is observed.
        byte[] check = ArrayPool<byte>.Shared.Rent(PoolRequest);
        try
        {
            Require(ReferenceEquals(buffer, check), "same-array re-rent unavailable");
            _cleared = policy switch { "touched" => _highWater, "full" => _actual, _ => 0 };
            Require(!check.AsSpan(0, _cleared).ContainsAnyExcept((byte)0), "uncleared issued bytes");
            if (policy != "full")
            {
                Require(!check.AsSpan(_highWater).ContainsAnyExcept(Sentinel), "untouched tail changed");
            }
            if (policy == "none" && _highWater > 0)
            {
                Require(check.AsSpan(0, _highWater).ContainsAnyExcept((byte)0), "expected uncleared control");
            }
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(check, clearArray: true);
        }
    }

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
    {
        Require(!_inRead && !_inCallback && !_stop.IsCancellationRequested, "unexpected read");
        _inRead = true;
        try
        {
            bool arrayBacked = MemoryMarshal.TryGetArray((ReadOnlyMemory<byte>)buffer, out var segment);
            Require(arrayBacked && ReferenceEquals(segment.Array, _leased), "source received a foreign array");
            Require(buffer.Length > 0 && buffer.Length <= ChunkingKernel.IoBufferSize, "invalid request");
            _readCalls++;
            _lastOfferedEnd = segment.Offset + segment.Count;
            _issuedBytes += segment.Count;
            _highWater = Math.Max(_highWater, _lastOfferedEnd);
            Require(_highWater <= _requested, "request crossed logical capacity");
            if (segment.Offset < _lastEnd)
            {
                // A read starting earlier than the previous fill point follows
                // compaction. Its new offset is the length of the moved prefix.
                _observedCopies += segment.Offset;
                _compactions++;
            }
            await gate.ConfigureAwait(false);
            if (scenario != "sequential")
            {
                // A short read or exception need not leave the destination untouched.
                buffer.Span.Fill(0xD5);
            }
            if (scenario == "read-fault" || (scenario == "fault-after-compact" && _compactions != 0))
            {
                await Task.Yield();
                throw _fault;
            }
            if (scenario == "read-cancel")
            {
                await Task.Yield();
                _stop.Cancel();
                cancellationToken.ThrowIfCancellationRequested();
            }
            if (scenario == "overreported")
            {
                return buffer.Length + 1;
            }

            int count = Math.Min(data.Length - _position, buffer.Length);
            if (scenario == "short")
            {
                count = Math.Min(count, _readCalls % 2 == 0 ? 8191 : 7);
            }
            data.Span.Slice(_position, count).CopyTo(buffer.Span);
            _position += count;
            _lastEnd = segment.Offset + count;
            return count;
        }
        finally
        {
            _inRead = false;
        }
    }

    private async Task RunAsync(HashSuiteId suite, ChunkKernelChunk[] expected)
    {
        Owner.Value = this;
        if (scenario == "pre-cancel")
        {
            _stop.Cancel();
        }
        string outcome = "ok";
        try
        {
            await ChunkingKernel.ScanAsync(this, Profile, suite, async (chunk, content, token) =>
            {
                Require(!_inRead && !_inCallback && !token.IsCancellationRequested, "unexpected callback");
                _inCallback = true;
                try
                {
                    _readBytesAtFirstCallback ??= _position;
                    Require(expected[_delivered++] == chunk, "differential mismatch");
                    if (scenario == "callback-cancel")
                    {
                        _stop.Cancel();
                    }
                    await Task.Yield();
                    Require(_leased is not null && content.Span.SequenceEqual(data.Span.Slice((int)chunk.Offset, chunk.Length)),
                        "borrowed bytes changed");
                    if (scenario == "callback-fault")
                    {
                        throw _fault;
                    }
                }
                finally
                {
                    _inCallback = false;
                }
            }, _counters, _stop.Token);
        }
        catch (IOException error) when (ReferenceEquals(error, _fault))
        {
            outcome = "fault";
        }
        catch (OperationCanceledException) when (_stop.IsCancellationRequested)
        {
            outcome = "cancel";
        }
        catch (InvalidOperationException error) when (error.Message.Contains("Stream.ReadAsync", StringComparison.Ordinal))
        {
            outcome = "invalid";
        }
        finally
        {
            Owner.Value = null;
        }

        string wanted = scenario switch
        {
            "callback-cancel" or "read-cancel" or "pre-cancel" => "cancel",
            "callback-fault" or "read-fault" or "fault-after-compact" => "fault",
            "overreported" => "invalid",
            _ => "ok",
        };
        Require(outcome == wanted, $"wrong outcome for {scenario}");
        Require(_rents == 1 && _returns == 1 && _leased is null && !_disposed, "ownership mismatch");
        Require(_counters.BytesCopied == _observedCopies, "copy accounting differs from observed offsets");
        if (outcome == "ok")
        {
            Require(_delivered == expected.Length && _position == data.Length, "incomplete scan");
        }
        if (scenario == "fault-after-compact")
        {
            Require(_observedCopies > 0 && _highWater > _lastOfferedEnd, "expected a write below a previous fill point");
        }
        if (scenario.StartsWith("callback-", StringComparison.Ordinal))
        {
            Require(_delivered == 1, "delivery continued after callback fault or cancellation");
        }
    }

    private object Evidence(HashSuiteId suite) => new
    {
        scenario, suite = suite.Value, inputBytes = data.Length, reads = _readCalls, readBytes = _position,
        issuedBytes = _issuedBytes, lastOfferedEnd = _lastOfferedEnd, readBytesAtFirstCallback = _readBytesAtFirstCallback,
        chunks = _delivered, compactions = _compactions, bytesCopied = _counters.BytesCopied,
        requested = _requested, rented = _actual, highWater = _highWater, cleared = _cleared,
        rents = _rents, returns = _returns,
    };

    private static async Task<object> SaturateAsync(int count, string policy)
    {
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var scans = Enumerable.Range(0, count).Select(_ => new ScannerProbe("blocked", default, policy, gate.Task)).ToArray();
        try
        {
            var pending = scans.Select(scan => scan.RunAsync(HashSuiteIds.Blake3256V1, [])).ToArray();
            int requested = scans.Sum(s => s._requested);
            int rented = scans.Sum(s => s._actual);
            bool held = scans.All(s => s._inRead && s._leased is not null && s._returns == 0);
            gate.SetResult();
            await Task.WhenAll(pending).WaitAsync(TimeSpan.FromSeconds(60));
            Require(held, "expected every scan to hold a lease at the first read");
            return new { scans = count, requested, rented, returned = scans.Sum(s => s._returns) };
        }
        finally
        {
            foreach (ScannerProbe scan in scans)
            {
                scan.Dispose();
            }
        }
    }

    private static async Task Main(string[] args)
    {
        string policy = args[0];
        byte[] data = new byte[64 * 1024 * 1024];
        uint state = 20261230;
        for (int i = 0; i < data.Length; i++)
        {
            state ^= state << 13;
            state ^= state >> 17;
            state ^= state << 5;
            data[i] = (byte)state;
        }
        var cases = new List<object>();
        foreach (HashSuiteId suite in new[] { HashSuiteIds.Blake3256V1, HashSuiteIds.Sha256V1 })
        {
            foreach (string scenario in new[] { "empty", "tiny", "short", "sequential", "oversized-bucket",
                         "pre-cancel", "read-cancel", "read-fault", "fault-after-compact",
                         "overreported", "callback-fault", "callback-cancel" })
            {
                int length = scenario switch
                {
                    "empty" => 0,
                    "tiny" or "oversized-bucket" => 4096,
                    "sequential" => data.Length,
                    _ => 2 * 1024 * 1024 + 17,
                };
                ReadOnlyMemory<byte> input = data.AsMemory(0, length);
                var expected = ChunkingReference.Chunk(input.Span, Profile, suite);
                using var probe = new ScannerProbe(scenario, input, policy, Task.CompletedTask);
                await probe.RunAsync(suite, expected);
                cases.Add(probe.Evidence(suite));
            }
        }
        var saturation = new List<object>();
        foreach (int count in new[] { 1, 4, 16, 64 })
        {
            saturation.Add(await SaturateAsync(count, policy));
        }
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            runtime = RuntimeInformation.FrameworkDescription, arch = RuntimeInformation.ProcessArchitecture.ToString(),
            avx2 = Avx2.IsSupported, readSize = ChunkingKernel.IoBufferSize, policy,
            blake3 = typeof(Blake3.Hasher).Assembly.FullName,
            dataSha256 = Convert.ToHexString(SHA256.HashData(data)), cases, saturation,
        }));
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            _disposed = true;
            _stop.Dispose();
        }
        base.Dispose(disposing);
    }

    public override bool CanRead => true;
    public override bool CanSeek => false;
    public override bool CanWrite => false;
    public override long Length => throw new NotSupportedException();
    public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
    public override void Flush() => throw new NotSupportedException();
    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
    public override void SetLength(long value) => throw new NotSupportedException();
    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
}
