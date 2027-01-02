namespace ChunkShift.Repository.LocalRanges;

// Cross-platform, no timing assertions. All files are private to the lab.
internal static class Controls
{
    internal static async Task<string[]> Run(Fixture fixture, string directory)
    {
        List<string> passed = [];
        async Task Reject<T>(string name, Func<Task> action, string? reason = null) where T : Exception
        {
            try { await action(); }
            catch (T ex) when (reason == null || ex.Message.Contains(reason, StringComparison.Ordinal))
            { passed.Add(name); return; }
            throw new InvalidDataException($"Missing rejection: {name}");
        }

        Memory<byte>[] pieces = [new byte[] { 1, 2 }, new byte[] { 3, 4, 5 }, new byte[] { 6 }];
        for (int n = 1; n <= 6; n++)
        {
            var tail = Transfer.Advance(pieces, n).SelectMany(p => p.ToArray());
            if (!tail.SequenceEqual(Enumerable.Range(n + 1, 6 - n).Select(i => (byte)i)))
                throw new InvalidDataException("Short-read cursor skipped bytes.");
        }
        passed.Add("vector-short-read-cursor");
        await Reject<InvalidDataException>("oversized-count", () => Task.FromResult(Transfer.Advance(pieces, 7)));

        var work = fixture.Cases.Single(w => w.Name == "gapped");
        var first = work.Extents[0].Range.Frames[0];
        var key = work.Extents[0].Range.Frames[1].Key;
        await Reject<InvalidDataException>("logical-hole", () =>
            Task.FromResult(new FetchWindow([new(first.Key, first.RawLength, 0, 1, 1)])));
        await Reject<InvalidDataException>("logical-overlap", () => Task.FromResult(new FetchWindow(
            [new(first.Key, first.RawLength, 0, 1, 0), new(key, first.RawLength, 0, 1, 0)])));
        var canceled = new CancellationToken(canceled: true);
        string bad = Path.Combine(directory, "bad.pack");
        byte[] image = (byte[])fixture.Image.Clone();
        // Corrupt an unrequested prefix of the first logical occurrence. Verify the complete physical frame.
        var startSlice = work.Window.Occurrences.Values.SelectMany(list => list).Single(s => s.Target == 0);
        var startFrame = work.Extents[0].Range.Frames.Single(f => f.Key == startSlice.Key);
        image[(int)startFrame.Offset] ^= 0x80;
        File.WriteAllBytes(bad, image);
        string shortFile = Path.Combine(directory, "short.pack");
        File.WriteAllBytes(shortFile, fixture.Image[..^1]);

        foreach (var mode in new Mode[] { new("sync", false, 1), new("async4", true, 4) })
        {
            using var original = File.OpenHandle(fixture.Path, options: mode.Options);
            using var corrupt = File.OpenHandle(bad, options: mode.Options);
            using var truncated = File.OpenHandle(shortFile, options: mode.Options);
            // Exercise a physical short read ending inside the second vector, then an actual EOF.
            var shortStats = new Counters();
            Memory<byte>[] partial = [new byte[2], new byte[3], new byte[1]];
            await Reject<InvalidDataException>(mode.Name + "-real-eof", () => Transfer.Fill(original,
                new(fixture.Image.Length - 3, default, partial), mode, shortStats, default).AsTask(), "Short local input.");
            if (shortStats.Calls < 2 || !partial[0].Span.SequenceEqual(fixture.Image.AsSpan(^3..^1)) ||
                partial[1].Span[0] != fixture.Image[^1]) throw new InvalidDataException("Invalid EOF handling.");

            foreach (var input in Enum.GetValues<Input>())
            {
                string prefix = $"{input}-{mode.Name}";
                await Reject<OperationCanceledException>(prefix + "-cancel-read", () =>
                    Transfer.Read(original, work, input, mode, new(), canceled));
                await Reject<InvalidDataException>(prefix + "-truncated", () =>
                    Transfer.Read(truncated, work, input, mode, new(), default));
                await Reject<InvalidDataException>(prefix + "-crc", () =>
                    Transfer.Read(corrupt, work, input, mode, new(), default), "failed CRC32C");
                // Keep correct bytes, size and CRC, but substitute another demanded logical identity.
                var extent = work.Extents[0];
                var frames = (StoredFrame[])extent.Range.Frames.Clone();
                frames[0] = first with { Key = key };
                var wrong = work with { Extents = [extent with { Range = extent.Range with { Frames = frames } }] };
                await Reject<InvalidDataException>(prefix + "-wrong-key", () =>
                    Transfer.Read(original, wrong, input, mode, new(), default), "logical digest mismatch");
            }
            var verified = await Transfer.Read(original, work, Input.Vector, mode, new(), default);
            foreach (var output in Enum.GetValues<Output>())
            {
                using var file = new FileStream(Path.Combine(directory, "discard"), FileMode.Create,
                    FileAccess.Write, FileShare.None, bufferSize: 1, mode.Options);
                await Reject<OperationCanceledException>($"{output}-{mode.Name}-cancel-write", () =>
                    Transfer.Write(file, verified, output, mode, new(), canceled));
                if (file.Length != 0) throw new InvalidDataException("Canceled window produced output.");
            }
        }
        return passed.ToArray();
    }
}
