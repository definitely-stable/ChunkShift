using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.Tests;

public sealed class RestoreInputsTests
{
    private static HashSuiteId Suite => HashSuiteIds.Sha256V1;
    private static readonly Hash256 Generation = Hash256.FromBytes(SHA256.HashData("generation"u8));
    private static readonly byte[] A = "abcdef"u8.ToArray();
    private static readonly byte[] B = "ghijkl"u8.ToArray();
    private static ChunkObjectKey Key(byte[] value) => new(Suite, ChunkDigest.Hash(Suite, value));
    private static ChunkSlice Slice(byte[] value, int target = 0) => new(Key(value), value.Length, 0, value.Length, target);

    private static async Task<(VerifiedRawPack Index, byte[] Bytes)> PackAsync()
    {
        using var pack = new MemoryStream();
        RawPackDescriptor descriptor;
        using (var writer = new PrivateRawPackWriter(pack, new(1 << 20, 1 << 20, 256, 1 << 20), Suite))
        {
            foreach (var bytes in new[] { A, B })
                Assert.Equal(RawPackPlacement.Append, await writer.AppendMemoryAsync(bytes, Key(bytes)));
            descriptor = await writer.CompleteAsync();
        }
        var index = await RawPackReader.VerifyAsync(pack, new(1 << 20, 256, 1 << 20, 8 << 20), descriptor);
        return (index, pack.ToArray());
    }

    [Fact]
    public async Task RepeatedSeedSlicesSkipTheNetworkAndSparseMissUsesTheOriginalOffsets()
    {
        var (index, bytes) = await PackAsync();
        await using var server = new RangeLoopback(bytes);
        using var http = new HttpRangeSource(server.Uri, "\"test-v1\"");
        using var reader = VerifiedRangeReader.FromRaw(Generation,
            [(index, new(RangePack.FromRaw(Generation, index.Descriptor), http.ReadAsync))]);
        List<InputObservation> events = [];
        Memory<byte> saved = default;
        var source = new RestoreInput(InputKind.ChunkCache, (request, _, output, _) =>
        {
            if (request.Key != Key(A)) return ValueTask.FromResult(new InputRead(InputStatus.NotFound));
            A.CopyTo(output);
            saved = output;
            return ValueTask.FromResult(new InputRead(InputStatus.Supplied, A.Length));
        });
        var inputs = new RestoreInputs([source], observation =>
        {
            events.Add(observation);
            // The input can retain and overwrite its original destination.
            saved.Span.Fill(0xff);
        });
        ChunkSlice[] slices = [new(Key(A), 6, 3, 3, 0), Slice(B, 3), new(Key(A), 6, 0, 4, 9)];
        using var output = new MemoryStream();
        var result = await reader.RestoreAsync(slices, output, inputs: inputs);
        Assert.Equal("defghijklabcd"u8.ToArray(), output.ToArray());
        Assert.Equal(1, result.InputFrames);
        Assert.Equal(2, result.UniqueFrames);
        Assert.Equal(6, result.TransferBytes);
        Assert.Equal(1, server.Requests);
        Assert.Equal(new[] { InputStatus.Verified, InputStatus.NotFound }, events.Select(e => e.Status));

        using var stage = new FileStream(Path.GetTempFileName(), FileMode.Open, FileAccess.ReadWrite,
            FileShare.None, 1, FileOptions.DeleteOnClose | FileOptions.Asynchronous);
        await reader.RestoreAtAsync(slices, stage.SafeFileHandle, 9, inputs: inputs);
        var actual = new byte[22];
        await stage.ReadExactlyAsync(actual);
        Assert.Equal(new byte[9], actual[..9]);
        Assert.Equal(output.ToArray(), actual[9..]);
        Assert.Equal(2, server.Requests);
    }

    [Fact]
    public async Task MultipleSeedOccurrencesRequireAnExplicitIntegrityPolicyAndAReport()
    {
        using var seed = new FileStream(Path.GetTempFileName(), FileMode.Open, FileAccess.ReadWrite,
            FileShare.Read, 1, FileOptions.DeleteOnClose);
        seed.Write(B);
        seed.Write(A);
        var source = RestoreInput.FromFile(InputKind.Seed, seed.SafeFileHandle,
            [new(Key(A), 0, 6), new(Key(A), 6, 6)]);
        using var reader = VerifiedRangeReader.FromRaw(Generation, []);
        using var output = new MemoryStream();
        var slices = new[] { Slice(A), Slice(A, 6) };
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            reader.RestoreAsync(slices, output, inputs: new([source])));
        Assert.Empty(output.ToArray());
        Assert.Throws<ArgumentException>(() => new RestoreInputs([source], recoverCorrupt: true));
        List<InputObservation> events = [];
        var result = await reader.RestoreAsync(slices, output, inputs: new([source], events.Add, recoverCorrupt: true));
        Assert.Equal("abcdefabcdef"u8.ToArray(), output.ToArray());
        Assert.Equal(12, seed.Position);
        Assert.Equal(1, result.InputFrames);
        Assert.Equal(0, result.Ranges);
        Assert.Equal(0, result.TransferBytes);
        Assert.Equal(new[] { InputStatus.Corrupt, InputStatus.Verified }, events.Select(e => e.Status));
        Assert.Equal(Enumerable.Range(0, 2), events.Select(e => e.Candidate));
    }

    [Fact]
    public async Task AllInputFailuresHaveDistinctOutcomesAndAZeroByteHitIsCorruption()
    {
        using var reader = VerifiedRangeReader.FromRaw(Generation, []);
        foreach (var (reported, observed, error) in new[]
        {
            (InputStatus.NotFound, InputStatus.NotFound, typeof(KeyNotFoundException)),
            (InputStatus.Supplied, InputStatus.Corrupt, typeof(InvalidDataException)),
            (InputStatus.Corrupt, InputStatus.Corrupt, typeof(InvalidDataException)),
            (InputStatus.Unavailable, InputStatus.Unavailable, typeof(TimeoutException)),
            (InputStatus.Failed, InputStatus.Failed, typeof(IOException)),
            (InputStatus.Cancelled, InputStatus.Cancelled, typeof(OperationCanceledException)),
        })
        {
            using var output = new MemoryStream();
            List<InputObservation> events = [];
            var source = new RestoreInput(InputKind.ExistingOutput,
                (_, _, _, _) => ValueTask.FromResult(new InputRead(reported)));
            var inputs = new RestoreInputs([source], events.Add);
            var failure = await Record.ExceptionAsync(() => reader.RestoreAsync(new[] { Slice(A) }, output, inputs: inputs));
            Assert.IsType(error, failure);
            Assert.Equal(observed, Assert.Single(events).Status);
            Assert.Empty(output.ToArray());
        }
    }

    [Theory]
    [InlineData(true, false)]
    [InlineData(false, true)]
    [InlineData(true, true)]
    public async Task ExhaustedRecoveryPreservesIntegrityAndTimeoutOverLaterMisses(bool corrupt, bool timeout)
    {
        using var reader = VerifiedRangeReader.FromRaw(Generation, []);
        using var output = new MemoryStream();
        List<InputObservation> events = [];
        var seed = new RestoreInput(InputKind.Seed, (_, _, _, _) =>
            ValueTask.FromResult(corrupt ? new InputRead(InputStatus.Supplied, A.Length)
                : new InputRead(InputStatus.NotFound)));
        var cache = new RestoreInput(InputKind.ChunkCache, (_, _, _, _) =>
            ValueTask.FromResult(new InputRead(timeout ? InputStatus.Unavailable : InputStatus.NotFound)));
        var patch = new RestoreInput(InputKind.PatchPayload, (_, _, _, _) =>
            ValueTask.FromResult(new InputRead(InputStatus.NotFound)));
        var inputs = new RestoreInputs([seed, cache, patch], events.Add, true, true);
        var failure = await Record.ExceptionAsync(() => reader.RestoreAsync(new[] { Slice(A) }, output, inputs: inputs));
        Assert.IsType(corrupt ? typeof(InvalidDataException) : typeof(TimeoutException), failure);
        Assert.Equal(new[]
        {
            corrupt ? InputStatus.Corrupt : InputStatus.NotFound,
            timeout ? InputStatus.Unavailable : InputStatus.NotFound,
            InputStatus.NotFound
        }, events.Select(e => e.Status));
        Assert.Empty(output.ToArray());
    }

    [Fact]
    public async Task ExhaustedRecoveryDoesNotRelabelADifferentMissingKey()
    {
        var (index, bytes) = await PackAsync();
        await using var server = new RangeLoopback(bytes);
        using var http = new HttpRangeSource(server.Uri, "\"test-v1\"");
        using var reader = VerifiedRangeReader.FromRaw(Generation,
            [(index, new(RangePack.FromRaw(Generation, index.Descriptor), http.ReadAsync))]);
        List<InputObservation> events = [];
        var seed = new RestoreInput(InputKind.Seed, (request, _, _, _) =>
            ValueTask.FromResult(new InputRead(request.Key == Key(A) ? InputStatus.Corrupt : InputStatus.NotFound)));
        var inputs = new RestoreInputs([seed], events.Add, true);
        using var output = new MemoryStream();
        await Assert.ThrowsAsync<KeyNotFoundException>(() =>
            reader.RestoreAsync(new[] { Slice(A), Slice([7], A.Length) }, output, inputs: inputs));
        Assert.Empty(output.ToArray());
        var result = await reader.RestoreAsync(new[] { Slice(A) }, output, inputs: inputs);
        Assert.Equal(A, output.ToArray());
        Assert.Equal(1, result.Ranges);
        Assert.Equal(new[] { InputStatus.Corrupt, InputStatus.NotFound, InputStatus.Corrupt },
            events.Select(e => e.Status));
    }

    [Fact]
    public async Task TimeoutCanFallBackToVerifiedPayloadButCancellationOrAFalseReceiptCannot()
    {
        var transient = new RestoreInput(InputKind.ChunkCache, (_, _, _, _) => throw new TimeoutException());
        int calls = 0;
        var patch = new RestoreInput(InputKind.PatchPayload, (_, _, output, _) =>
        {
            ++calls;
            A.CopyTo(output);
            return ValueTask.FromResult(new InputRead(InputStatus.Supplied, A.Length));
        });
        var cancelled = new RestoreInput(InputKind.Seed, (_, _, _, _) => throw new OperationCanceledException());
        var invalid = new RestoreInput(InputKind.Seed, (_, _, _, _) => ValueTask.FromResult(new InputRead(InputStatus.Verified)));
        using var reader = VerifiedRangeReader.FromRaw(Generation, []);
        using var output = new MemoryStream();
        var events = new List<InputObservation>();
        var requests = new[] { Slice(A) };
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            reader.RestoreAsync(requests, output, inputs: new([cancelled, patch], events.Add, true, true)));
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            reader.RestoreAsync(requests, output, inputs: new([invalid, patch], events.Add, true, true)));
        Assert.Equal(0, calls);
        await reader.RestoreAsync(requests, output, inputs: new([transient, patch], events.Add, recoverUnavailable: true));
        Assert.Equal(1, calls);
        Assert.Equal(A, output.ToArray());
        Assert.Equal(new[] { InputStatus.Cancelled, InputStatus.Unavailable, InputStatus.Verified },
            events.Select(e => e.Status));
    }

    [Fact]
    public async Task StalledSeedResolutionUsesTheSameProgressWatchdog()
    {
        using var reader = VerifiedRangeReader.FromRaw(Generation, [], new(NoProgress: TimeSpan.FromMilliseconds(100)));
        var source = new RestoreInput(InputKind.Seed, async (_, _, _, ct) =>
        {
            await Task.Delay(Timeout.Infinite, ct);
            return new(InputStatus.NotFound);
        });
        using var output = new MemoryStream();
        await Assert.ThrowsAsync<TimeoutException>(() => reader.RestoreAsync(new[] { Slice(A) }, output,
            inputs: new([source])));
        Assert.Equal(0, output.Length);
    }
}
