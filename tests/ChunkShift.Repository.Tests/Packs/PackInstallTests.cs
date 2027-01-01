using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackInstallTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("pack-install-").FullName;

    [Theory]
    [InlineData(nameof(PackBoundary.BeforeFlush))]
    [InlineData(nameof(PackBoundary.AfterFlush))]
    [InlineData(nameof(PackBoundary.AfterClose))]
    [InlineData(nameof(PackBoundary.BeforePromote))]
    [InlineData(nameof(PackBoundary.AfterPromote))]
    public async Task FailureHasNoFalseSuccessAndNeverDeletesAnInstalledFile(string cut)
    {
        using var session = new PackIngest(_root, new(), (point, _) =>
        {
            if (point.ToString() == cut) throw new IOException("injected");
        });
        await session.AppendAsync("abc"u8.ToArray(), Key("abc"u8));
        if (cut == nameof(PackBoundary.AfterPromote))
        {
            await Assert.ThrowsAsync<PackInstallUncertainException>(() => session.CompleteAsync());
            session.Dispose();
            using var visible = File.OpenRead(Assert.Single(Directory.GetFiles(_root, "*.pack")));
            var verified = await PackReader.VerifyAsync(visible, Limits);
            Assert.Equal("abc"u8.ToArray(), await verified.Index.ReadVerifiedFrameAsync(Key("abc"u8)));
        }
        else
        {
            await Assert.ThrowsAsync<IOException>(() => session.CompleteAsync());
            Assert.Empty(Directory.GetFiles(_root));
        }
        await Assert.ThrowsAsync<InvalidOperationException>(() => session.CompleteAsync());
        Assert.Empty(Directory.GetFiles(_root, "*.tmp"));
        Assert.Equal(0, session.ReservedBytes);
    }

    [Fact]
    public async Task ReconcileFailureLeavesUnpublishableTemporaryObject()
    {
        using var file = new PackFile(_root);
        var descriptor = await WriteAsync(file, 42);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            file.SealAsync(descriptor, Limits, default, _ => throw new InvalidDataException("reconciliation")));
        await Assert.ThrowsAsync<InvalidOperationException>(() => file.PromoteAsync(Limits, default));
        Assert.Empty(Directory.GetFiles(_root, "*.pack"));
    }

    [Fact]
    public async Task ConcurrentInstallOfDifferentImagesWithSameIdHasOneWinner()
    {
        using var a = new PackFile(_root);
        using var b = new PackFile(_root);
        var first = await WriteAsync(a, 1);
        var second = await WriteAsync(b, 2);
        Assert.NotEqual(first.PackDigest, second.PackDigest);
        await a.SealAsync(first, Limits, default);
        await b.SealAsync(second, Limits, default);
        var results = await Task.WhenAll(TryAsync(a, first), TryAsync(b, second));
        var winner = Assert.Single(results, d => d != null);
        Assert.Single(Directory.GetFiles(_root, "*.tmp"));
        using var visible = File.OpenRead(Assert.Single(Directory.GetFiles(_root, "*.pack")));
        Assert.True((await PackReader.VerifyAsync(visible, Limits, winner)).MatchedExpected);

        static async Task<PackDescriptor?> TryAsync(PackFile file, PackDescriptor descriptor)
        {
            try
            {
                await file.PromoteAsync(Limits, default);
                return descriptor;
            }
            catch (PackCollisionException)
            {
                return null;
            }
        }
    }

    [Fact]
    public async Task CancellationOfSecondInstallLeavesOnlyWholeOrphan()
    {
        using var cancel = new CancellationTokenSource();
        int attempts = 0;
        using var session = new PackIngest(_root, new() { TargetBytes = 228 }, (point, _) =>
        {
            if (point == PackBoundary.BeforePromote && ++attempts == 2) cancel.Cancel();
        });
        await session.AppendAsync("a"u8.ToArray(), Key("a"u8));
        await session.AppendAsync("b"u8.ToArray(), Key("b"u8));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => session.CompleteAsync(cancel.Token));
        Assert.Equal(0, session.ReservedBytes);
        var only = Assert.Single(Directory.GetFiles(_root));
        Assert.EndsWith(".pack", only, StringComparison.Ordinal);
        using var file = File.OpenRead(only);
        var result = await PackReader.VerifyAsync(file, Limits);
        Assert.Equal(Key("a"u8), result.Index.At(0).Key);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task MutatedPrivatePayloadFailsReadbackOrLastPreInstallCheck(bool sealedFile)
    {
        using var session = new PackIngest(_root, new(), (point, path) =>
        {
            if (point == (sealedFile ? PackBoundary.BeforePromote : PackBoundary.AfterClose))
            {
                using var f = File.OpenWrite(path);
                f.Position = 64;
                f.WriteByte(0xff);
            }
        });
        await session.AppendAsync("abc"u8.ToArray(), Key("abc"u8));
        await Assert.ThrowsAsync<InvalidDataException>(() => session.CompleteAsync());
        Assert.Equal(0, session.ReservedBytes);
        Assert.Empty(Directory.GetFiles(_root));
    }

    [Fact]
    public async Task RetryCleanupAfterRestoringOwnedTemporaryPathReleasesOnlyItsReservation()
    {
        string saved = Path.Combine(_root, "owned");
        string? temporary = null;
        using var batch = new PackIngest(_root, new(), (point, path) =>
        {
            if (point != PackBoundary.AfterClose) return;
            temporary = path;
            File.Move(path, saved);
            File.Copy(saved, path);
        });
        await batch.AppendAsync("abc"u8.ToArray(), Key("abc"u8));
        var failures = await Assert.ThrowsAsync<AggregateException>(() => batch.CompleteAsync());
        Assert.Equal(2, failures.InnerExceptions.Count);
        Assert.Equal(231, batch.ReservedBytes);
        Assert.Empty(Directory.GetFiles(_root, "*.pack"));
        Assert.NotNull(temporary);
        string other = Path.Combine(_root, "foreign");
        File.Move(temporary, other);
        File.Move(saved, temporary);
        batch.Dispose();
        Assert.Equal(0, batch.ReservedBytes);
        Assert.Equal(other, Assert.Single(Directory.GetFiles(_root)));
    }

    private static async Task<PackDescriptor> WriteAsync(PackFile file, byte value)
    {
        file.Create();
        using var writer = PackWriter.ForFixture(file.Output, Sha, Limits, 4096, Id);
        byte[] raw = [value];
        await writer.AppendAsync(PackInput.Raw(raw, Key(raw), Limits));
        return await writer.CompleteAsync();
    }

    public void Dispose() => Directory.Delete(_root, recursive: true);
}
