using ChunkShift.Patching.IO;

namespace ChunkShift.Patching.Tests.IO;

public sealed class PendingFileTests : IDisposable
{
    private readonly string _directory = Directory.CreateTempSubdirectory("chunkshift-pending-").FullName;

    public void Dispose() => Directory.Delete(_directory, recursive: true);

    [Fact]
    public async Task Commit_ReplacesTheDestinationAndLeavesNoTemporaryFile()
    {
        string destination = Path.Combine(_directory, "target.bin");
        File.WriteAllBytes(destination, [1, 2, 3]);

        await using (PendingFile pending = PendingFile.Create(destination))
        {
            await pending.Stream.WriteAsync(new byte[] { 9, 8 });
            await pending.CommitAsync(CancellationToken.None);
        }

        Assert.Equal([9, 8], File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Fact]
    public async Task DisposeWithoutCommit_DeletesTheTemporaryFileAndKeepsTheDestination()
    {
        string destination = Path.Combine(_directory, "target.bin");
        File.WriteAllBytes(destination, [1, 2, 3]);

        await using (PendingFile pending = PendingFile.Create(destination))
        {
            await pending.Stream.WriteAsync(new byte[] { 9, 8 });
            Assert.True(File.Exists(pending.TemporaryPath));
        }

        Assert.Equal([1, 2, 3], File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task DisposeFailure_PropagatesErrorAndDeletesUncommittedFile(bool existing)
    {
        string destination = Path.Combine(_directory, "target.bin");
        string temporary = Path.Combine(_directory, ".target.partial.tmp");
        if (existing)
        {
            File.WriteAllBytes(destination, [1, 2, 3]);
        }

        var error = new IOException("Delayed write failure during close.");
        var stream = new FailingCloseStream(temporary, error);
        var pending = new PendingFile(destination, temporary, stream);
        await pending.Stream.WriteAsync(new byte[] { 9, 8 });
        Assert.True(File.Exists(temporary));

        var reported = await Assert.ThrowsAsync<IOException>(() => pending.DisposeAsync().AsTask());

        Assert.Same(error, reported);
        Assert.False(File.Exists(temporary));
        Assert.Equal(existing, File.Exists(destination));
        if (existing)
        {
            Assert.Equal([1, 2, 3], File.ReadAllBytes(destination));
        }

        await pending.DisposeAsync();
        Assert.Equal(1, stream.CloseCount);
    }

    [Fact]
    public async Task FlushToDisk_PublishesNothingUntilCommit()
    {
        string destination = Path.Combine(_directory, "target.bin");
        File.WriteAllBytes(destination, [1, 2, 3]);

        await using (PendingFile pending = PendingFile.Create(destination))
        {
            await pending.Stream.WriteAsync(new byte[] { 9, 8 });
            await pending.FlushToDiskAsync(CancellationToken.None);

            Assert.Equal([1, 2, 3], File.ReadAllBytes(destination));
            Assert.Equal(2, new FileInfo(pending.TemporaryPath).Length);

            await pending.CommitAsync(CancellationToken.None);
        }

        Assert.Equal([9, 8], File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Fact]
    public async Task FlushToDiskWithoutCommit_DeletesTheTemporaryFile()
    {
        string destination = Path.Combine(_directory, "target.bin");
        File.WriteAllBytes(destination, [1, 2, 3]);

        await using (PendingFile pending = PendingFile.Create(destination))
        {
            await pending.Stream.WriteAsync(new byte[] { 9, 8 });
            await pending.FlushToDiskAsync(CancellationToken.None);
        }

        Assert.Equal([1, 2, 3], File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Fact]
    public async Task CancelledCommit_KeepsTheDestination()
    {
        string destination = Path.Combine(_directory, "target.bin");
        File.WriteAllBytes(destination, [1, 2, 3]);
        using var cancellation = new CancellationTokenSource();
        await cancellation.CancelAsync();

        await using (PendingFile pending = PendingFile.Create(destination))
        {
            await pending.Stream.WriteAsync(new byte[] { 9, 8 });
            await Assert.ThrowsAnyAsync<OperationCanceledException>(
                () => pending.CommitAsync(cancellation.Token));
        }

        Assert.Equal([1, 2, 3], File.ReadAllBytes(destination));
        Assert.Equal([destination], Directory.GetFiles(_directory));
    }

    [Fact]
    public async Task LongDestinationName_GetsAValidTemporaryName()
    {
        string destination = Path.Combine(_directory, new string('a', 250));

        await using (PendingFile pending = PendingFile.Create(destination))
        {
            await pending.CommitAsync(CancellationToken.None);
        }

        Assert.True(File.Exists(destination));
    }

    private sealed class FailingCloseStream(string path, IOException error)
        : FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None)
    {
        internal int CloseCount { get; private set; }

        public override async ValueTask DisposeAsync()
        {
            CloseCount++;
            await base.DisposeAsync();
            throw error;
        }
    }
}
