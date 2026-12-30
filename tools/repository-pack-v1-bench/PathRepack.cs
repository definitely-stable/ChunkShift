using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.PackV1Bench.Program;

namespace ChunkShift.Repository.PackV1Bench;

internal sealed partial class PathBench
{
    internal sealed record Repack(bool Copy, Measurement Source, Measurement Write, Measurement Verify,
        long PhysicalBytes, int Frames, long SourceDecodes, long Decodes, long Encodes, long VerifyDecodes,
        long CopiedBytes, int CopiedFrames);

    private async Task<Measurement> VerifyAsync()
    {
        var clock = new Clock();
        foreach (var pack in _packs)
        {
            await using var stream = InputFile(pack.Path);
            if (_legacy)
                _ = await RawPackReader.VerifyAsync(stream, _oldLimits, pack.P0);
            else
                Require((await PackReader.VerifyAsync(stream, _limits, pack.V1)).MatchedExpected,
                    "Expected descriptor was not verified");
        }
        return clock.End();
    }

    private async Task<(Measurement Timing, long ProcessPeak)> RebuildAsync()
    {
        // Only explicitly selected files. No descriptor, map or ordering hint enters rebuild.
        var paths = _packs.Select(p => p.Path).Reverse().ToArray();
        Measurement timing;
        long peak;
        IEnumerable<(Hash256, PackLocation)> actual;
        var clock = new Clock();
        if (_legacy)
        {
            var result = await RawPackRebuilder.RebuildAsync(paths,
                new RawPackRebuildLimits(_oldLimits, 1024, 16L << 30, 1_000_000));
            timing = clock.End();
            peak = Peak();
            actual = result.GetLocations().Select(x => (x.PackId.Value,
                new PackLocation(x.Key, x.FrameOrdinal, x.PhysicalOffset, (int)x.RawLength, (int)x.StoredLength,
                    x.PhysicalChecksum, (PackEncoding)x.Encoding)));
        }
        else
        {
            var result = await PackRebuilder.RebuildAsync(paths, _limits, new PackSetLimits());
            timing = clock.End();
            peak = Peak();
            Require(result.PhysicalBytes == _packs.Sum(p => p.Physical) &&
                result.IndexBytes == 60L * _chunks.Length &&
                result.DecodedBytes == _chunks.Sum(c => (long)c.Length) &&
                result.Packs.ToHashSet().SetEquals(_packs.Select(p => p.V1!.Value)), "Rebuilt descriptors");
            actual = result.Locations.Select(x => (x.PackId.Value, x.Frame));
        }

        var expected = new HashSet<(Hash256, PackLocation)>();
        for (int i = 0; i < _packs.Count; ++i)
        {
            var pack = _packs[i];
            for (int ordinal = 0; ordinal < pack.Count; ++ordinal)
            {
                var frame = _legacy ? _locations[i][ordinal] : _journal[pack.Start + ordinal];
                Require(expected.Add((pack.Id, frame)), "Duplicate physical location");
            }
        }
        foreach (var location in actual)
            Require(expected.Remove(location), "Unexpected location");
        Require(expected.Count == 0, "Missing location");
        return (timing, peak);
    }

    private async Task<Repack> RepackAsync(bool copy)
    {
        long physical = 0;
        int frames = 0, copied = 0;
        long sourceCalls = 0, verifyCalls = 0, transferDecodes = 0, transferEncodes = 0, copiedBytes = 0;
        var times = new Measurement(0, 0, 0);
        var source = times;
        var write = times;
        var verify = times;
        string target = Path.Combine(_work, "replacement.pack");
        foreach (var pack in _packs)
        {
            await using var from = InputFile(pack.Path);
            var clock = new Clock();
            long decoder = _activity.DecoderCalls;
            var trusted = await PackReader.VerifyAsync(from, _limits, pack.V1, prepareCopy: copy);
            source = Plus(source, clock.End());
            sourceCalls += _activity.DecoderCalls - decoder;
            decoder = _activity.DecoderCalls;
            long encoderCalls = _activity.EncoderCalls;
            Require(trusted.MatchedExpected, "Repack requires trusted descriptor");
            clock = new Clock();
            PackDescriptor descriptor;
            await using (var output = Output(target))
            using (var writer = new PackWriter(output, _suite, _limits, _target))
            using (var encoder = copy ? null : new PackEncoder(_limits, _level, _savings))
            {
                for (int i = 0; i < pack.Count; ++i)
                {
                    if (copy)
                        await trusted.CopyFrameAsync(i, writer);
                    else
                    {
                        var frame = trusted.Index.At(i);
                        var bytes = await trusted.Index.ReadVerifiedFrameAsync(frame.Key, frame.RawLength);
                        await writer.AppendAsync(encoder!.Prepare(bytes, frame.Key));
                    }
                }
                descriptor = await writer.CompleteAsync();
            }
            write = Plus(write, clock.End());
            transferEncodes += _activity.EncoderCalls - encoderCalls;
            transferDecodes += _activity.DecoderCalls - decoder;
            copied += trusted.CopiedFrames;
            copiedBytes += trusted.CopiedStoredBytes;
            decoder = _activity.DecoderCalls;
            Require(descriptor.PackId.Value != pack.Id && descriptor.PackDigest.Value != pack.Digest &&
                descriptor.FrameCount == pack.Count, "Repack identities");
            physical += descriptor.PhysicalBytes;
            frames += descriptor.FrameCount;
            clock = new Clock();
            await using (var result = InputFile(target))
            {
                var verified = await PackReader.VerifyAsync(result, _limits, descriptor);
                verify = Plus(verify, clock.End());
                verifyCalls += _activity.DecoderCalls - decoder;
                Require(verified.MatchedExpected, "Destination digest");
                for (int i = 0; i < pack.Count; ++i)
                {
                    var before = trusted.Index.At(i);
                    var after = verified.Index.At(i);
                    Require(before.Key == after.Key && before.RawLength == after.RawLength &&
                        (!copy || before == after), "Transfer metadata");
                }
                if (copy) CompareStored(from, result, pack.Stored);
            }
            File.Delete(target);
        }
        Require(copy ? (copied == frames && copiedBytes == _packs.Sum(p => p.Stored) &&
            transferEncodes == 0 && transferDecodes == 0) : (copied == 0 && copiedBytes == 0),
            "Copy accounting");
        return new(copy, source, write, verify, physical, frames, sourceCalls, transferDecodes, transferEncodes,
            verifyCalls, copiedBytes, copied);

        static Measurement Plus(Measurement x, Measurement y) =>
            new(x.Elapsed + y.Elapsed, x.Cpu100ns + y.Cpu100ns, x.Allocated + y.Allocated);
    }

    private static void CompareStored(Stream before, Stream after, long remaining)
    {
        before.Position = after.Position = 64;
        byte[] left = new byte[65536], right = new byte[65536];
        while (remaining > 0)
        {
            int take = (int)Math.Min(remaining, left.Length);
            before.ReadExactly(left.AsSpan(0, take));
            after.ReadExactly(right.AsSpan(0, take));
            Require(left.AsSpan(0, take).SequenceEqual(right.AsSpan(0, take)), "Encoded payload changed");
            remaining -= take;
        }
    }
}
