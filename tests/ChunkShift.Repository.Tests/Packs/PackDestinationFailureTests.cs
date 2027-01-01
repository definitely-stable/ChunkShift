using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackDestinationFailureTests
{
    // Match the independent SHA-256 "abc" image in PackRawTests. Each cut
    // names the number of bytes accepted, independent of write batching.
    [Theory]
    [InlineData(32)]  // header
    [InlineData(66)]  // payload
    [InlineData(79)]  // Fixed24 directory
    [InlineData(109)] // hash index
    [InlineData(159)] // footer
    [InlineData(230)] // trailer
    [InlineData(231)] // complete image, final write reported failure
    [InlineData(null)] // flush reported failure
    public async Task DestinationFailureNeverReturnsADescriptorOrPermitsRetry(int? writeCut)
    {
        byte[] raw = "abc"u8.ToArray();
        var (image, descriptor) = await BuildAsync(Sha, raw);
        Assert.Equal(231, image.Length);
        using var output = new FailingDestination(writeCut);
        using var writer = PackWriter.ForFixture(output, Sha, Limits, Limits.MaxPhysicalBytes, Id);
        var input = PackInput.Raw(raw, Key(raw), Limits);

        if (writeCut is <= 67) // header and three-byte frame
        {
            Assert.Same(output.Failure, await Assert.ThrowsAsync<IOException>(
                () => writer.AppendAsync(input).AsTask()));
        }
        else
        {
            await writer.AppendAsync(input);
            Assert.Same(output.Failure, await Assert.ThrowsAsync<IOException>(() => writer.CompleteAsync()));
        }

        await Assert.ThrowsAsync<InvalidOperationException>(() => writer.CompleteAsync());
        await Assert.ThrowsAsync<InvalidOperationException>(() => writer.AppendAsync(input).AsTask());

        int accepted = writeCut ?? image.Length;
        Assert.Equal(image[..accepted], output.ToArray());
        if (accepted < image.Length)
        {
            await Assert.ThrowsAsync<InvalidDataException>(() => PackReader.VerifyAsync(output, Limits));
            return;
        }

        // Even a valid complete orphan does not turn a failed write into success.
        var verified = await PackReader.VerifyAsync(output, Limits, descriptor);
        Assert.True(verified.MatchedExpected);
        Assert.Equal(raw, await verified.Index.ReadVerifiedFrameAsync(Key(raw)));
    }

    [Fact]
    public async Task StreamingFailureAfterOneBatchCannotResume()
    {
        var raw = new byte[2 * PackLayout.BatchBytes];
        var key = Key(raw);
        const int cut = PackLayout.HeaderBytes + PackLayout.BatchBytes + 1;
        using var source = new MemoryStream(raw);
        using var output = new FailingDestination(cut);
        using var writer = new PackWriter(output, Sha, Limits, Limits.MaxPhysicalBytes);
        Assert.Same(output.Failure, await Assert.ThrowsAsync<IOException>(
            () => writer.AppendRawAsync(source, key, raw.Length).AsTask()));
        Assert.Equal(cut, output.Length);
        await Assert.ThrowsAsync<InvalidOperationException>(
            () => writer.AppendRawAsync(source, key, raw.Length).AsTask());
        await Assert.ThrowsAsync<InvalidOperationException>(() => writer.CompleteAsync());
        await Assert.ThrowsAsync<InvalidDataException>(() => PackReader.VerifyAsync(output, Limits));
    }

    private sealed class FailingDestination(int? writeCut) : MemoryStream
    {
        internal IOException Failure { get; } = new("Injected destination failure.");

        public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (writeCut is not int cut || Position + buffer.Length < cut)
                return base.WriteAsync(buffer, cancellationToken);

            Write(buffer.Span[..checked(cut - (int)Position)]);
            return ValueTask.FromException(Failure);
        }

        public override Task FlushAsync(CancellationToken cancellationToken) =>
            writeCut == null ? Task.FromException(Failure) : base.FlushAsync(cancellationToken);
    }
}
