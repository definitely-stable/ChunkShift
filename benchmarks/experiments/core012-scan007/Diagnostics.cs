#if SCAN007_DIAGNOSTICS
using ChunkShift.Chunking;
using ChunkShift.Primitives;

namespace ChunkShift.Benchmarks;

internal static partial class Scan007Lab
{
    private sealed class Diagnostics(int files, int k)
    {
        private readonly BatchMeter _meter = new();
        private readonly Scan007Probe[] _probes = new Scan007Probe[files];
        private readonly long[] _peaks = new long[files];

        internal async Task RunAsync(int index, FileStream input, HashSuiteId hash, Delivery delivery, KernelPoolEvents? events)
        {
            _probes[index] = new Scan007Probe(_meter);
            var probe = _probes[index];
            using var kernel = events is null ? null : new KernelReads(input, events);
            await probe.RunAsync((Stream?)kernel ?? input, Stable, hash, delivery.Record,
                k, Segment, true, null, CancellationToken.None).ConfigureAwait(false);
            probe.CheckReleased();
            var t = probe.Telemetry;
            if (kernel is not null)
            {
                Require(k == 1 && probe.Rentals == 0 && t.SegmentsTotal == 0 && kernel.BytesRead == input.Length
                    && kernel.PeakBytes == t.PeakPooledBytes, "incorrect production fallback observation");
                _peaks[index] = kernel.PeakBytes;
                Emit(new
                {
                    kind = "file", index, kernel.ReadCalls, kernel.BytesRead, kernel.BytesOffered,
                    kernel.BytesCopied, kernel.PeakBytes, t.PeakPooledBytes,
                    RequestedBytes = KernelPoolEvents.Requested, LeasedLengths = new[] { kernel.PeakBytes },
                    Rentals = 1, Returns = 1, PeakQueue = 0, t.SegmentsTotal, t.SegmentsSpeculative, t.SegmentsConverged,
                    t.WastedSpeculativeBytes, t.ConvergenceDistances, t.SpeculativeHashSkippedBytes,
                    drainBytes = 0, probe.DrainCarry, probe.DrainOffset,
                });
                return;
            }
            Require(k > 1 && t.PeakPooledBytes == probe.PeakBytes && t.SpeculativeHashSkippedBytes == probe.Skipped,
                "speculative telemetry disagrees with observation");
            _peaks[index] = probe.PeakBytes;
            long cursor = 0;
            foreach (var read in probe.PositionalReads.OrderBy(x => x.Start))
            {
                Require(read.Start == cursor && read.Length > 0, "wrong positional range");
                cursor += read.Length;
            }
            Require(cursor == input.Length, "positional reads did not cover file");
            Emit(new
            {
                kind = "file", index, probe.ReadCalls, probe.BytesRead, probe.BytesOffered, t.BytesCopied,
                probe.PeakBytes, t.PeakPooledBytes, probe.RequestedBytes, probe.LeasedLengths,
                probe.Rentals, probe.Returns, probe.PeakQueue, t.SegmentsTotal, t.SegmentsSpeculative, t.SegmentsConverged,
                t.WastedSpeculativeBytes, t.ConvergenceDistances, t.SpeculativeHashSkippedBytes,
                drainBytes = input.Length - (probe.DrainOffset ?? input.Length), probe.DrainCarry, probe.DrainOffset,
                probe.ScheduledReads, probe.AbsoluteConvergences,
            });
        }

        internal void Complete(Delivery[] output, KernelPoolEvents? events, long length)
        {
            if (events is not null) events.Replay(_meter, output.Length);
            else
            {
                for (int i = 0; i < output.Length; i++) output[i].Check(_probes[i], k, length);
            }
            _meter.CheckReleased();
            long sumFilePeaks = _peaks.Sum();
            Require(_meter.PeakBytes >= _peaks.Max() && _meter.PeakBytes <= sumFilePeaks, "impossible physical peak");
            Emit(new { kind = "aggregate", _meter.PeakBytes, _meter.PeakLeases, _meter.PeakQueued, sumFilePeaks });
        }
    }
}
#endif
