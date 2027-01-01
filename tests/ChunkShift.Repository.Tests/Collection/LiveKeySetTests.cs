using System.Buffers.Binary;
using ChunkShift.Primitives;
using ChunkShift.Repository.Collection;

namespace ChunkShift.Repository.Tests.Collection;

public sealed class LiveKeySetTests : IDisposable
{
    private readonly string _scratch = Directory.CreateTempSubdirectory("live-keys-").FullName;

    public void Dispose() => Directory.Delete(_scratch, recursive: true);

    private static ChunkObjectKey Key(int id, bool sha = false)
    {
        Span<byte> bytes = stackalloc byte[32];
        bytes.Clear();
        BinaryPrimitives.WriteInt32BigEndian(bytes[28..], id);
        return new(sha ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1, new(Hash256.FromBytes(bytes)));
    }

    private string RunFile => Assert.Single(Directory.GetFiles(_scratch, "*.run", SearchOption.AllDirectories));

    [Fact]
    public async Task AsyncManifestStreamUsesTheSameSortAndCleansUpAfterSourceFailure()
    {
        static async IAsyncEnumerable<ChunkObjectKey> Manifest(bool fail)
        {
            yield return Key(2);
            await Task.Yield();
            if (fail) throw new IOException("injected");
            yield return Key(1);
            yield return Key(2);
        }

        await Assert.ThrowsAsync<IOException>(() => LiveKeySet.CreateAsync(Manifest(true), _scratch, 1, default));
        Assert.Empty(Directory.GetFileSystemEntries(_scratch));
        using var live = await LiveKeySet.CreateAsync(Manifest(false), _scratch, 1, default);
        Assert.Equal([Key(1), Key(2)], live.Read(default));
    }

    [Fact]
    public void DeduplicatesAcrossLevelsAndSuitesInDirectIndexOrder()
    {
        var expected = Enumerable.Range(0, 2).SelectMany(
            suite => Enumerable.Range(0, 1309).Select(i => Key(i, suite == 1))).ToArray();
        byte[] first;
        using (var live = LiveKeySet.Create(expected, _scratch, 4096, default))
        {
            Assert.Equal(expected, live.Read(default));
            first = File.ReadAllBytes(RunFile);
            Assert.Equal(34L * expected.Length, live.BytesWritten);
            Assert.Equal(live.BytesWritten, live.PeakTempBytes);
        }

        // More than 16^2 spills. The same bytes must survive duplicates, order and run partitioning.
        var keys = expected.Concat(expected.Reverse()).ToArray();
        new Random(147).Shuffle(keys);
        using (var live = LiveKeySet.Create(keys, _scratch, 19, default))
        {
            Assert.Equal(expected.Length, live.Count);
            Assert.Equal(first, File.ReadAllBytes(RunFile));
            Assert.Equal(expected, live.Read(default));
            Assert.Equal(expected, live.Read(default));
            Assert.True(live.BytesWritten > live.PeakTempBytes);
            Assert.InRange(live.PeakTempBytes, first.Length, 2L * keys.Length * 34);
        }
        Assert.Empty(Directory.GetFileSystemEntries(_scratch));
    }

    [Fact]
    public void EmptyAndDisposedMarksDoNotResurrectAnOldRun()
    {
        string abandoned = Directory.CreateDirectory(Path.Combine(_scratch, "mark-abandoned")).FullName;
        string orphan = Path.Combine(abandoned, "stale.run");
        File.WriteAllBytes(orphan, [1]);
        var live = LiveKeySet.Create([], _scratch, 1, default);
        Assert.Empty(live.Read(default));
        Assert.Equal(0, live.Count);
        live.Dispose();
        live.Dispose();
        Assert.Throws<ObjectDisposedException>(() => live.Read(default));
        Assert.Equal(orphan, RunFile);
    }

    [Theory]
    [InlineData("run")]
    [InlineData("merge")]
    [InlineData("complete")]
    public void CancellationAndFaultsDiscardOnlyPrivateArtifacts(string phase)
    {
        var keys = Enumerable.Range(0, 6).Select(i => Key(i));
        using var cts = new CancellationTokenSource();
        Assert.Throws<OperationCanceledException>(() =>
            LiveKeySet.Create(keys, _scratch, 2, cts.Token, step =>
            {
                if (phase == step) cts.Cancel();
            }));
        Assert.Empty(Directory.GetFileSystemEntries(_scratch));
        Assert.Throws<IOException>(() =>
            LiveKeySet.Create(keys, _scratch, 2, default, step =>
            {
                if (phase == step) throw new IOException("injected");
            }));
        Assert.Empty(Directory.GetFileSystemEntries(_scratch));
        using var live = LiveKeySet.Create(keys, _scratch, 2, default);
        Assert.Equal(keys, live.Read(default));
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(-1)]
    public void DetectsSameLengthEditsTruncationAndExtraBytes(int change)
    {
        using var live = LiveKeySet.Create([Key(1), Key(9)], _scratch, 1, default);
        string file = RunFile;
        byte[] data = File.ReadAllBytes(file);
        data[^1] ^= 1;
        Array.Resize(ref data, data.Length + change);
        File.WriteAllBytes(file, data);
        Assert.Throws<InvalidDataException>(() => live.Read(default).ToArray());
    }

    [Fact]
    public void CorruptSpillCannotBecomeAnAuthenticatedFinalRun()
    {
        IEnumerable<ChunkObjectKey> Input()
        {
            yield return Key(1);
            string file = RunFile;
            byte[] data = File.ReadAllBytes(file);
            data[^1] ^= 1;
            File.WriteAllBytes(file, data);
            yield return Key(2);
        }

        Assert.Throws<InvalidDataException>(() => LiveKeySet.Create(Input(), _scratch, 1, default));
        Assert.Empty(Directory.GetFileSystemEntries(_scratch));
    }

    [Fact]
    public void RejectsUnsupportedSuiteAndBadBoundsAndCancelsReading()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => LiveKeySet.Create([], _scratch, 0, default));
        Assert.Throws<ArgumentOutOfRangeException>(() => LiveKeySet.Create([], _scratch, int.MaxValue, default));
        Assert.Throws<NotSupportedException>(() => LiveKeySet.Create([default], _scratch, 1, default));
        Assert.Empty(Directory.GetFileSystemEntries(_scratch));
        using var live = LiveKeySet.Create([Key(1), Key(2)], _scratch, 2, default);
        using var cts = new CancellationTokenSource();
        using var reader = live.Read(cts.Token).GetEnumerator();
        Assert.True(reader.MoveNext());
        cts.Cancel();
        Assert.Throws<OperationCanceledException>(() => reader.MoveNext());
    }
}
