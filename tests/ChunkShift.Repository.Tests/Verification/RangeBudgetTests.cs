namespace ChunkShift.Repository.Tests;

public sealed partial class VerifiedRangeTests
{
    [Theory]
    [InlineData(1, false)]
    [InlineData(2, false)]
    [InlineData(2, true)]
    public async Task OptionalGapsCannotStarveRequiredFrames(int packs, bool primary)
    {
        const int length = 64 << 10;
        const int stride = 1 << 20;
        const int count = 32;
        var objects = Enumerable.Range(0, count).Select(i =>
        {
            var bytes = new byte[length];
            bytes[0] = (byte)i;
            return bytes;
        }).ToArray();
        var slices = objects.Select((data, i) => Slice(data, length * i)).ToArray();
        var window = new FetchWindow(slices);
        var candidates = new FetchCandidate[packs];
        for (int p = 0; p < packs; ++p)
        {
            var pack = await WriteAsync(objects[p]);
            var identity = pack.Identity with { Bytes = count / packs * stride, Frames = count / packs };
            List<StoredFrame> frames = [];
            for (int i = 0; i < identity.Frames; i++)
                frames.Add(new(slices[p * identity.Frames + i].Key, i, i * stride, length, length, 0, 0));
            candidates[p] = new(identity, null, frames, Remote: true);
        }

        // Without merging the window needs 2 MiB. Buying every eligible gap
        // would need 24.5 MiB. Only fourteen 960 KiB gaps fit the 16 MiB cap.
        var policy = new FetchPolicy(GapBytes: stride, PrimaryOnly: primary);
        var plan = window.Select(candidates, policy, [], default);
        Assert.Equal(packs, plan.Length);
        var ranges = plan.SelectMany(item => item.Ranges).ToArray();
        Assert.Equal(count - 14, ranges.Length);
        Assert.Equal(count * length + 14 * (stride - length), ranges.Sum(item => item.Length));
        Assert.All(ranges, item => Assert.InRange(item.Length, length, policy.RequestBytes));
        Assert.Equal(slices.Select(s => s.Key), ranges.SelectMany(r => r.Frames).Select(f => f.Key));
        foreach (int budget in new[] { 0, stride - length - 1, stride - length, 2 << 20 })
        {
            var limited = window.Select(candidates, policy with { ExtraBytes = budget }, [], default);
            int saved = budget / (stride - length);
            Assert.Equal(count - saved, limited.Sum(p => p.Ranges.Length));
            Assert.Equal(count * length + saved * (stride - length), limited.Sum(p => p.Ranges.Sum(r => r.Length)));
        }
        var exact = window.Select(candidates, new(GapBytes: 0), [], default);
        Assert.Equal(count, exact.Sum(p => p.Ranges.Length));
        Assert.Equal(count * length, exact.Sum(p => p.Ranges.Sum(r => r.Length)));
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(FetchPolicy.MaximumFetch + 1)]
    public void AggregateGapBudgetMustBeWithinTheTransferCeiling(int value) =>
        Assert.Throws<ArgumentOutOfRangeException>(() => new FetchPolicy(ExtraBytes: value).Validate());

    [Fact]
    public async Task GapBeforeATouchingRunMustStillSaveARequestAfterSplitting()
    {
        const int cap = 16 << 10;
        byte[] left = [1], gap = [2], right = [3], tail = new byte[cap - 1];
        var pack = await WriteAsync(left, gap, right, tail);
        var offsets = new System.Collections.Concurrent.ConcurrentBag<long>();
        using var reader = pack.Reader(new(GapBytes: 1, RequestBytes: cap), read: (offset, total, output, ct) =>
        {
            offsets.Add(offset);
            return pack.Read(offset, total, output, ct);
        });
        using var output = new MemoryStream();
        var result = await reader.RestoreAsync(new[] { Slice(left), Slice(right, 1), Slice(tail, 2) }, output);
        Assert.Equal(2, result.Ranges);
        Assert.Equal(new long[] { 64, 66 }, offsets.Order());
        Assert.Equal(cap + 1, result.TransferBytes);
        Assert.Equal((byte[])[.. left, .. right, .. tail], output.ToArray());
    }
}
