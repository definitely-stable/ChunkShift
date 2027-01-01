using System.Net;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Remote;

namespace ChunkShift.Repository.Tests.Remote;

public sealed partial class RemoteMetadataTests
{
    private static readonly RemoteWritePolicy Qualified = new(true, true);
    private static readonly string[] Order = [".pack", ".gix", ".gic", ".csm", ".root", ".gen", ".head"];
    private const string RefKey = "ref-main.head";

    [Fact]
    public async Task PublishesOneCompletePinnedClosureThenReusesAndAdvancesIt()
    {
        await using var target = new CommitOrigin();
        var (head, pack) = await PublishAsync([1, 2, 3]);
        var repo = new RepositoryStore(_origin);
        ValueTask<Uri> Sign(string key, string? condition, CancellationToken _) =>
            ValueTask.FromResult(new Uri(target.Origin, key + (condition == null ? "?read" : "?write")));
        using var remote = new RemotePublisher(target.Origin, Qualified, Sign);
        var initial = await remote.PublishAsync(_origin, "main", head, null);
        Assert.False(initial.AlreadyCurrent);
        Assert.Equal(head, initial.Head);
        Assert.Equal(6, initial.Created);
        Assert.Equal(6, initial.Verified);
        Assert.Equal(target.Files.Where(item => item.Key != RefKey).Sum(item => item.Value.Length), initial.VerifiedBytes);
        var writes = target.Calls.Where(call => call.Verb == "PUT").ToArray();
        Assert.Equal(Order, writes.Select(w => Path.GetExtension(w.Key)));
        Assert.All(writes, call =>
        {
            Assert.Null(call.Match);
            Assert.Equal("*", call.Absent);
            Assert.Equal("write", call.Query);
        });
        Assert.All(target.Calls.Where(call => call.Verb == "GET"), call => Assert.Equal("read", call.Query));
        Assert.Equal(CatalogGeneration.EncodeRef("main", head), target.Files[RefKey]);
        Assert.Equal(CommitOrigin.Tag(target.Files[RefKey]), initial.StrongETag);

        target.Calls.Clear();
        var repeated = await remote.PublishAsync(_origin, "main", head, null);
        Assert.True(repeated.AlreadyCurrent);
        Assert.Equal(0, repeated.Created);
        Assert.Equal(initial.VerifiedBytes, repeated.VerifiedBytes);
        Assert.All(target.Calls, call => Assert.Equal("GET", call.Verb));
        var old = target.Files.ToArray();
        var next = (await repo.RebuildAsync("main", head)).Head;
        target.Calls.Clear();
        var advanced = await remote.PublishAsync(_origin, "main", next, head);
        Assert.NotEqual(initial.StrongETag, advanced.StrongETag);
        Assert.Equal(6, advanced.Verified);
        Assert.InRange(advanced.Created, 1, 3);
        var change = Assert.Single(target.Calls, c => c.Verb == "PUT" && c.Key == RefKey);
        Assert.Equal(initial.StrongETag, change.Match);
        Assert.Null(change.Absent);
        foreach (var item in old.Where(p => p.Key != RefKey))
            Assert.Equal(item.Value, target.Files[item.Key]);

        using var cache = new RemoteMetadataCache(_cache, target.Origin, grant: Sign);
        using var pinned = await cache.PinAsync("main", next, advanced.StrongETag);
        using var output = new MemoryStream();
        await pinned.ToStreamAsync(0, 0, 3, output, descriptor =>
        {
            Assert.Equal(pack.PackId.Value, descriptor.Id);
            return new(descriptor, (offset, total, buffer, _) =>
            {
                var image = target.Files[descriptor.Id.ToHexLower() + ".pack"];
                Assert.Equal(image.Length, total);
                image.AsMemory((int)offset, buffer.Length).CopyTo(buffer);
                return ValueTask.CompletedTask;
            });
        });
        Assert.Equal(new byte[] { 1, 2, 3 }, output.ToArray());
    }

    [Fact]
    public async Task AnImpossibleProfileCannotReachTheRemoteNamespace()
    {
        var store = await ManifestWindowTests.ImpossibleBoundaryAsync(_origin);
        using var view = store.Open("main");
        await view.VerifyAsync();
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            remote.PublishAsync(_origin, "main", view.Generation.Head, null));
        Assert.DoesNotContain(target.Calls, call => call.Verb == "PUT");
        Assert.Empty(target.Files);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task VerifyLogicalBudgetAcrossRepeatedFramesBeforeAnyUpload(bool indexed)
    {
        const int length = (9 << 20) + 71;
        var (head, _) = await PublishAsync(new byte[length], indexed);
        await using var target = new CommitOrigin();
        using var tooSmall = new RemotePublisher(target.Origin, Qualified with { MaxLogicalBytes = length - 1 });
        await Assert.ThrowsAsync<IndexLimitException>(() => tooSmall.PublishAsync(_origin, "main", head, null));
        Assert.DoesNotContain(target.Calls, call => call.Verb == "PUT");
        Assert.Empty(target.Files);
        using var exact = new RemotePublisher(target.Origin, Qualified with { MaxLogicalBytes = length });
        var result = await exact.PublishAsync(_origin, "main", head, null);
        Assert.Equal(head, result.Head);
        Assert.True(result.VerifiedBytes < length);
    }

    [Fact]
    public async Task NoUnqualifiedStorageOrOverBudgetClosureWritesAnything()
    {
        await using var target = new CommitOrigin();
        foreach (var policy in new[] { new RemoteWritePolicy(false, true), new RemoteWritePolicy(true, false) })
            Assert.Throws<NotSupportedException>(() => new RemotePublisher(target.Origin, policy));
        var (head, _) = await PublishAsync([4, 5]);
        foreach (var policy in new[] { Qualified with { MaxObjects = 5 }, Qualified with { MaxBytes = 2 } })
        {
            using var remote = new RemotePublisher(target.Origin, policy);
            await Assert.ThrowsAsync<IndexLimitException>(() => remote.PublishAsync(_origin, "main", head, null));
        }
        using var normal = new RemotePublisher(target.Origin, Qualified);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            normal.PublishAsync(_origin, "main", head with { Sequence = 2 }, null));
        await Assert.ThrowsAsync<InvalidDataException>(() => normal.PublishAsync(_origin, "main", head, head));
        using var stopped = new CancellationTokenSource();
        stopped.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            normal.PublishAsync(_origin, "main", head, null, stopped.Token));
        Assert.All(target.Calls, call => Assert.Equal("GET", call.Verb));
        Assert.Empty(target.Files);
    }

    [Theory]
    [InlineData(".pack")]
    [InlineData(".gix")]
    [InlineData(".gic")]
    [InlineData(".csm")]
    [InlineData(".root")]
    [InlineData(".gen")]
    public async Task APreExistingCollisionOrCorruptReadbackCannotPublishARef(string suffix)
    {
        var (head, _) = await PublishAsync([6, 7, 8]);
        await using var target = new CommitOrigin();
        target.Before = call =>
        {
            if (call.Verb == "PUT" && call.Key.EndsWith(suffix, StringComparison.Ordinal))
            {
                var other = (byte[])call.Body.Clone();
                other[^1] ^= 1;
                target.Files.TryAdd(call.Key, other);
            }
            return null;
        };
        using var remote = new RemotePublisher(target.Origin, Qualified);
        await Assert.ThrowsAsync<InvalidDataException>(() => remote.PublishAsync(_origin, "main", head, null));
        Assert.False(target.Files.ContainsKey(RefKey));
        Assert.DoesNotContain(target.Calls, c => c.Verb == "PUT" && c.Key == RefKey);
        var collision = Assert.Single(target.Files.Keys, k => k.EndsWith(suffix, StringComparison.Ordinal));
        target.Before = null;
        await Assert.ThrowsAsync<InvalidDataException>(() => remote.PublishAsync(_origin, "main", head, null));
        Assert.False(target.Files.ContainsKey(RefKey));
        Assert.True(target.Files.TryRemove(collision, out _)); // controlled fixture repair
        Assert.Equal(head, (await remote.PublishAsync(_origin, "main", head, null)).Head);
        target.Files[collision][0] ^= 1;
        await Assert.ThrowsAsync<InvalidDataException>(() => remote.PublishAsync(_origin, "main", head, null));
    }

    [Fact]
    public async Task FailedUploadLeavesOnlyImmutableObjectsAndTheSameRefCanRetry()
    {
        var (head, _) = await PublishAsync([71]);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        target.Before = call => call.Verb == "PUT" && call.Key.EndsWith(".root", StringComparison.Ordinal)
            ? new("503 Unavailable", []) : null;
        var error = await Assert.ThrowsAsync<HttpRequestException>(() => remote.PublishAsync(_origin, "main", head, null));
        Assert.Equal(HttpStatusCode.ServiceUnavailable, error.StatusCode);
        Assert.False(target.Files.ContainsKey(RefKey));
        int installed = target.Files.Count;
        Assert.InRange(installed, 1, 5);
        target.Before = null;
        var result = await remote.PublishAsync(_origin, "main", head, null);
        Assert.Equal(6 - installed, result.Created);
        Assert.Equal(6, result.Verified);
    }

    [Fact]
    public async Task ReapplyLogicalInputOnTheTrustedWinnerAfterALostRemoteRace()
    {
        var (basis, _) = await PublishAsync([1]);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        await remote.PublishAsync(_origin, "main", basis, null);

        // Independent local publishers start with the same trusted genesis.
        string fork = Directory.CreateDirectory(Path.Combine(_origin, "fork")).FullName;
        foreach (var path in Directory.EnumerateFiles(_origin))
            File.Copy(path, Path.Combine(fork, Path.GetFileName(path)));
        foreach (var space in Directory.EnumerateDirectories(_origin, "idx-*"))
        {
            string root = Directory.CreateDirectory(Path.Combine(fork, Path.GetFileName(space))).FullName;
            foreach (var path in Directory.EnumerateFiles(space))
                File.Copy(path, Path.Combine(root, Path.GetFileName(path)));
        }
        var left = new RepositoryStore(_origin);
        var right = new RepositoryStore(fork);
        var first = await StageAsync(_origin, "left", [2], false);
        var other = await StageAsync(fork, "right", [3], true);
        var winner = (await left.PublishIngestAsync("main", basis, first.Batch, [first.Manifest])).Head;
        var stale = (await right.PublishIngestAsync("main", basis, other.Batch, [other.Manifest])).Head;
        Assert.NotEqual(winner, stale);
        RemotePublication? committed = null;
        async ValueTask<Uri> AllowAfterWinner(string key, string? condition, CancellationToken token)
        {
            if (key == RefKey && condition != null)
                committed = await remote.PublishAsync(_origin, "main", winner, basis, token);
            return new Uri(target.Origin, key);
        }
        using var loser = new RemotePublisher(target.Origin, Qualified, AllowAfterWinner);
        await Assert.ThrowsAsync<RemotePublicationConflictException>(() =>
            loser.PublishAsync(fork, "main", stale, basis));
        Assert.Equal(winner, committed?.Head);

        // The trusted winner and its local files come from the peer, never
        // from an unverified response supplied by the losing request.
        using var cache = new RemoteMetadataCache(_cache, target.Origin);
        using var pinned = await cache.PinAsync("main", winner, committed!.Value.StrongETag);
        Assert.Equal(2, pinned.Manifests.Count);
        var retry = await StageAsync(_origin, "reapplied", [3], true);
        var combined = (await left.PublishIngestAsync("main", winner, retry.Batch, [retry.Manifest])).Head;
        var result = await remote.PublishAsync(_origin, "main", combined, winner);
        Assert.False(result.AlreadyCurrent);
        Assert.Equal(committed.Value.StrongETag,
            target.Calls.Last(c => c.Key == RefKey && c.Verb == "PUT").Match);
        using var final = await cache.PinAsync("main", combined, result.StrongETag);
        Assert.Equal(3, final.Manifests.Count);
        foreach (var snapshot in new[] { final, pinned })
        {
            var values = new List<byte>();
            for (int i = 0; i < snapshot.Manifests.Count; ++i)
            {
                using var output = new MemoryStream();
                await snapshot.ToStreamAsync(i, 0, 1, output, pack => new(pack, (offset, total, buffer, _) =>
                {
                    var bytes = target.Files[pack.Id.ToHexLower() + ".pack"];
                    Assert.Equal(total, bytes.Length);
                    bytes.AsMemory((int)offset, buffer.Length).CopyTo(buffer);
                    return ValueTask.CompletedTask;
                }));
                values.Add(Assert.Single(output.ToArray()));
            }
            Assert.Equal(Enumerable.Range(1, snapshot.Manifests.Count).Select(i => (byte)i), values.Order());
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task AChangedRefCannotReuseTheParentValidator(bool competingWriter)
    {
        var (head, _) = await PublishAsync([9]);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        var parent = await remote.PublishAsync(_origin, "main", head, null);
        var next = (await new RepositoryStore(_origin).RebuildAsync("main", head)).Head;
        target.Before = call =>
        {
            if (competingWriter && call is { Key: RefKey, Verb: "PUT" })
                target.Files[RefKey] = call.Body;
            return null;
        };
        target.After = (call, reply) => call is { Key: RefKey, Verb: "GET" }
            ? reply with { Tag = parent.StrongETag } : reply;
        var pending = remote.PublishAsync(_origin, "main", next, head);
        if (competingWriter)
            await Assert.ThrowsAsync<InvalidDataException>(() => pending);
        else
        {
            var uncertain = await Assert.ThrowsAsync<RemoteOutcomeUnknownException>(() => pending);
            Assert.Equal(next, uncertain.Candidate);
            Assert.IsType<InvalidDataException>(uncertain.InnerException);
        }
        Assert.Equal(CatalogGeneration.EncodeRef("main", next), target.Files[RefKey]);
    }

    [Fact]
    public async Task AStaleWriterCannotOverwriteAConcurrentWinner()
    {
        var (head, _) = await PublishAsync([5]);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        await remote.PublishAsync(_origin, "main", head, null);
        var next = (await new RepositoryStore(_origin).RebuildAsync("main", head)).Head;
        byte[] other = CatalogGeneration.EncodeRef("main", new(default, next.Sequence));
        target.Before = call =>
        {
            if (call.Verb == "PUT" && call.Key == RefKey) target.Files[RefKey] = other;
            return null;
        };
        await Assert.ThrowsAsync<RemotePublicationConflictException>(() =>
            remote.PublishAsync(_origin, "main", next, head));
        Assert.Equal(other, target.Files[RefKey]);
        target.Calls.Clear();
        await Assert.ThrowsAsync<RemotePublicationConflictException>(() =>
            remote.PublishAsync(_origin, "main", next, head));
        Assert.Single(target.Calls);
        Assert.Equal(other, target.Files[RefKey]);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task AFailedAcknowledgmentIsUnknownAndRetryReopensTheExactCandidate(bool drop)
    {
        var (head, _) = await PublishAsync([1, 9]);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        target.After = (call, reply) => call.Key == RefKey && call.Verb == "PUT"
            ? new("503 Lost", [], Drop: drop) : reply;
        var failure = await Assert.ThrowsAsync<RemoteOutcomeUnknownException>(() =>
            remote.PublishAsync(_origin, "main", head, null));
        Assert.Equal(head, failure.Candidate);
        Assert.Equal(CatalogGeneration.EncodeRef("main", head), target.Files[RefKey]);
        target.After = null;
        target.Calls.Clear();
        var ack = await remote.PublishAsync(_origin, "main", head, null);
        Assert.True(ack.AlreadyCurrent);
        Assert.All(target.Calls, call => Assert.Equal("GET", call.Verb));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task AnUnreadableOrSupersededRefAfterSuccessIsNotARejectedWrite(bool corrupt)
    {
        var (head, _) = await PublishAsync([2, 4]);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        byte[] replacement = CatalogGeneration.EncodeRef("main", new(default, head.Sequence + 1));
        if (corrupt) replacement[^1] ^= 1;
        target.After = (call, reply) =>
        {
            if (call.Verb == "PUT" && call.Key == RefKey)
            {
                Assert.Equal(CatalogGeneration.EncodeRef("main", head), target.Files[RefKey]);
                target.Files[RefKey] = replacement;
            }
            return reply;
        };

        var outcome = await Assert.ThrowsAsync<RemoteOutcomeUnknownException>(() =>
            remote.PublishAsync(_origin, "main", head, null));
        Assert.Equal(head, outcome.Candidate);
        if (corrupt) Assert.IsType<InvalidDataException>(outcome.InnerException);
        else Assert.IsType<RemotePublicationConflictException>(outcome.InnerException);
        Assert.Single(target.Calls, c => c.Verb == "PUT" && c.Key == RefKey);
        Assert.Equal(replacement, target.Files[RefKey]);
    }

    [Fact]
    public async Task UnstableInputIsRejectedBeforeClaimingItsImmutableName()
    {
        var (head, _) = await PublishAsync([2, 4, 6]);
        string path = Assert.Single(Directory.GetFiles(_origin, "*.root", SearchOption.AllDirectories));
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified, (key, condition, _) =>
        {
            if (condition != null && key.EndsWith(".pack", StringComparison.Ordinal))
            {
                byte[] damaged = File.ReadAllBytes(path);
                damaged[^1] ^= 1;
                File.WriteAllBytes(path, damaged);
            }
            return ValueTask.FromResult(new Uri(target.Origin, key));
        });
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            remote.PublishAsync(_origin, "main", head, null));
        Assert.DoesNotContain(target.Calls, call => call.Key.EndsWith(".root", StringComparison.Ordinal));
        Assert.False(target.Files.ContainsKey(RefKey));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task CancellationDuringAuthorizationPreservesTheCallerToken(bool duringUpload)
    {
        var (head, _) = await PublishAsync([7]);
        await using var target = new CommitOrigin();
        using var cancel = new CancellationTokenSource();
        ValueTask<Uri> Stop(string key, string? condition, CancellationToken token)
        {
            if ((condition != null) == duringUpload)
            {
                cancel.Cancel();
                token.ThrowIfCancellationRequested();
            }
            return ValueTask.FromResult(new Uri(target.Origin, key));
        }
        using var remote = new RemotePublisher(target.Origin, Qualified, Stop);
        var error = await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            remote.PublishAsync(_origin, "main", head, null, cancel.Token));
        Assert.Equal(cancel.Token, error.CancellationToken);
        Assert.IsNotType<RemotePublicationCancelledException>(error);
        Assert.Empty(target.Files);
        Assert.DoesNotContain(target.Calls, c => c.Verb == "PUT");
    }

    [Fact]
    public async Task CancellationAfterCommitRetainsTheCandidateAndToken()
    {
        var (head, _) = await PublishAsync([2, 8]);
        await using var target = new CommitOrigin();
        using var caller = new CancellationTokenSource();
        using var remote = new RemotePublisher(target.Origin, Qualified, (key, condition, _) =>
        {
            if (condition == null && key == RefKey && target.Files.ContainsKey(RefKey)) caller.Cancel();
            return ValueTask.FromResult(new Uri(target.Origin, key));
        });
        var error = await Assert.ThrowsAsync<RemotePublicationCancelledException>(() =>
            remote.PublishAsync(_origin, "main", head, null, caller.Token));
        Assert.Equal(caller.Token, error.CancellationToken);
        Assert.Equal(head, error.Candidate);
        Assert.Equal(CatalogGeneration.EncodeRef("main", head), target.Files[RefKey]);
    }

    [Fact]
    public async Task AConcurrentIdenticalWinnerIsReopenedAfterThePreconditionFails()
    {
        var (head, _) = await PublishAsync([8]);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified);
        target.Before = call =>
        {
            if (call.Key == RefKey && call.Verb == "PUT") target.Files[RefKey] = call.Body;
            return null;
        };
        var observation = await remote.PublishAsync(_origin, "main", head, null);
        Assert.True(observation.AlreadyCurrent);
        Assert.Equal(head, observation.Head);
        Assert.Equal(CommitOrigin.Tag(target.Files[RefKey]), observation.StrongETag);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(2)]
    [InlineData(3)]
    public async Task AGrantMayChangeOnlyTheQueryAndCannotExposeSecrets(int mode)
    {
        var (head, _) = await PublishAsync([1]);
        await using var target = new CommitOrigin();
        using var remote = new RemotePublisher(target.Origin, Qualified, (key, _, _) =>
            ValueTask.FromResult(mode switch
            {
                0 => new Uri(target.Origin, key + ".other?secret"),
                1 => new Uri(target.Origin, key + "#secret"),
                2 => new Uri("https://example.test/" + key + "?secret"),
                _ => throw new InvalidOperationException("secret")
            }));
        var error = await Assert.ThrowsAsync<UnauthorizedAccessException>(() =>
            remote.PublishAsync(_origin, "main", head, null));
        Assert.DoesNotContain("secret", error.ToString(), StringComparison.Ordinal);
        Assert.Empty(target.Calls);
    }
}
