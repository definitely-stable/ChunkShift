namespace ChunkShift.Repository.Tests;

public sealed partial class VerifiedRangeTests
{
    [Theory]
    [InlineData(0, 0, 0, 0)]
    [InlineData(2, 7, 9, 5)]
    [InlineData(3, 5, 17, 12)]
    [InlineData(21, 21, 23, 21)]
    public void OnlyNewVerifiedKeysEndAWait(long first, long second, long third, long longest)
    {
        VerificationProgress progress = default;
        Assert.Equal(0, progress.Count);
        Assert.Equal(TimeSpan.Zero, progress.First);
        Assert.Equal(TimeSpan.Zero, progress.LongestWait);
        Assert.True(progress.Add(Key(A), TimeSpan.FromTicks(first)));
        Assert.False(progress.Add(Key(A), TimeSpan.FromTicks(second)));
        Assert.True(progress.Add(Key(B), TimeSpan.FromTicks(second)));
        Assert.False(progress.Add(Key(A), TimeSpan.FromTicks(third)));
        Assert.True(progress.Add(Key(C), TimeSpan.FromTicks(third)));
        Assert.False(progress.Add(Key(C), TimeSpan.FromTicks(third + 100)));
        Assert.Equal(3, progress.Count);
        Assert.Equal(first, progress.First.Ticks);
        Assert.Equal(longest, progress.LongestWait.Ticks);
    }

    [Fact]
    public async Task RepeatedOccurrencesShareOneWaitAndEmptyWindowsStartFresh()
    {
        var pack = await WriteAsync(A);
        using var reader = pack.Reader();
        using var output = new MemoryStream();
        var result = await reader.RestoreAsync(new[] { Slice(A), Slice(A, A.Length) }, output);
        Assert.Equal(1, result.UniqueFrames);
        Assert.Equal(result.FirstVerified, result.LongestWaitForKey);
        Assert.Equal(A.Concat(A).ToArray(), output.ToArray());

        var empty = await reader.RestoreAsync(Array.Empty<ChunkSlice>(), output);
        Assert.Equal(0, empty.UniqueFrames);
        Assert.Equal(TimeSpan.Zero, empty.FirstVerified);
        Assert.Equal(TimeSpan.Zero, empty.LongestWaitForKey);
    }
}
