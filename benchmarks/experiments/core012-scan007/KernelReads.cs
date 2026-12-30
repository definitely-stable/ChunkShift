#if SCAN007_DIAGNOSTICS
using System.Diagnostics.Tracing;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using ChunkShift.Chunking;
using static ChunkShift.Benchmarks.Scan007Lab;

namespace ChunkShift.Benchmarks;

// K=1 calls the production kernel, which rents its own ArrayPool<byte>.Shared
// buffer. Pair actual rent/return events with the array seen by ReadAsync.
// Event timestamps and the sum of independent per-file peaks are insufficient
// to demonstrate that eight physical rentals overlapped.
internal sealed class KernelPoolEvents : EventListener
{
    internal const int Requested = 4 * ChunkingKernel.IoBufferSize;
    private readonly List<(int Id, int Size, int Kind)> _events = [];

    protected override void OnEventSourceCreated(EventSource eventSource)
    {
        if (eventSource.Name == "System.Buffers.ArrayPoolEventSource")
        {
            EnableEvents(eventSource, EventLevel.Verbose);
        }
    }

    protected override void OnEventWritten(EventWrittenEventArgs eventData)
    {
        // EventListener registers itself during base class construction.
        if (_events is null || eventData.EventId is not (1 or 3) || eventData.Payload is not { Count: >= 2 } args
            || args[0] is not int id || args[1] is not int length || length < Requested)
        {
            return;
        }
        lock (_events) _events.Add((id, length, eventData.EventId));
    }

    internal void Identify(byte[] array)
    {
        lock (_events) _events.Add((RuntimeHelpers.GetHashCode(array), array.Length, 0));
    }

    internal void Replay(BatchMeter meter, int files)
    {
        var outstanding = new Dictionary<(int, int), int>();
        var spans = new List<(int Start, int End, int Size)>();
        var marked = new HashSet<int>();
        lock (_events)
        {
            for (int i = 0; i < _events.Count; i++)
            {
                var (id, length, kind) = _events[i];
                var key = (id, length);
                if (kind == 1)
                {
                    Require(outstanding.TryAdd(key, i), "ambiguous overlapping rental identity");
                }
                else if (kind == 0)
                {
                    Require(outstanding.TryGetValue(key, out int started) && marked.Add(started),
                        "kernel read did not identify one new ArrayPool rental");
                }
                else if (outstanding.Remove(key, out int rent) && marked.Remove(rent))
                {
                    spans.Add((rent, i, length));
                }
            }
        }
        Require(spans.Count == files && marked.Count == 0, "missing kernel rent/return event");
        foreach (var item in spans.SelectMany(span => new[] { (span.Start, span.Size), (span.End, -span.Size) })
            .OrderBy(item => item.Item1))
        {
            meter.Update(item.Item2, 0);
        }
    }
}

// The wrapper is confined to the sequential diagnostic. It forwards the exact
// Memory<byte> synchronously to the same FileStream.ReadAsync overload. A
// rewind of its offset records the pending-prefix copy in ChunkingKernel.
internal sealed class KernelReads(FileStream source, KernelPoolEvents events) : Stream
{
    private byte[]? _buffer;
    private int _filled;
    internal long PeakBytes => _buffer?.LongLength ?? 0;
    internal long BytesRead { get; private set; }
    internal long BytesOffered { get; private set; }
    internal long ReadCalls { get; private set; }
    internal long BytesCopied { get; private set; }

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
    {
        Require(MemoryMarshal.TryGetArray((ReadOnlyMemory<byte>)buffer, out var segment),
            "K=1 memory not backed by a physical array");
        if (_buffer is null)
        {
            _buffer = segment.Array ?? throw new InvalidDataException("missing kernel buffer");
            events.Identify(_buffer);
        }
        Require(ReferenceEquals(_buffer, segment.Array) && segment.Offset <= _filled, "unexpected kernel buffer change");
        if (segment.Offset < _filled) BytesCopied += segment.Offset;
        int n = await source.ReadAsync(buffer, cancellationToken).ConfigureAwait(false);
        _filled = segment.Offset + n;
        ReadCalls++;
        BytesRead += n;
        BytesOffered += buffer.Length;
        return n;
    }

    public override long Length => source.Length;
    public override long Position { get => source.Position; set => source.Position = value; }
    public override bool CanSeek => source.CanSeek;
    public override bool CanRead => source.CanRead;
    public override bool CanWrite => false;
    public override void Flush() => throw new NotSupportedException();
    public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
    public override void SetLength(long value) => throw new NotSupportedException();
    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
}
#endif
