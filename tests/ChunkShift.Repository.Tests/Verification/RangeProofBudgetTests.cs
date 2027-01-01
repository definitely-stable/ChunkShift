namespace ChunkShift.Repository.Tests;

public sealed partial class VerifiedRangeTests
{
    private const int ProofBlock = 16 << 10;

    [Theory]
    [InlineData(0, 4 * ProofBlock, false)]
    [InlineData(ProofBlock - 1, 4 * ProofBlock, false)]
    [InlineData(ProofBlock, 4 * ProofBlock, true)]
    [InlineData(ProofBlock, ProofBlock, false)]
    public async Task OnlyTheGapBetweenRequiredProofBlocksConsumesExtraBytes(int extra, int cap, bool merged)
    {
        // The requested frames occupy the first and last proof blocks. Their
        // aligned ranges leave one complete block that can be skipped.
        var pack = await WriteAsync(A, new byte[2 * ProofBlock], C);
        var proof = await pack.BuildAsync(ProofBlock);
        var endpoint = new RangeEndpoint(pack.Identity, pack.Read, proof) { MaxReadBytes = cap };
        using var reader = VerifiedRangeReader.FromRaw(Generation, [(pack.Index, endpoint)],
            new(RequireProof: true, GapBytes: ProofBlock, ExtraBytes: extra));
        ChunkSlice[] slices = [Slice(C), Slice(A, C.Length)];
        using var sink = new MemoryStream();
        var result = await reader.RestoreAsync(slices, sink);
        Assert.Equal(merged ? 1 : 2, result.Ranges);
        Assert.Equal(pack.Bytes.Length - (merged ? 0 : ProofBlock), result.AuthenticatedBytes);
        Assert.Equal(result.AuthenticatedBytes, result.TransferBytes);
        Assert.Equal((byte[])[.. C, .. A], sink.ToArray());

        // A fetched gap is authenticated even though no slice uses its bytes.
        pack.Bytes[ProofBlock] ^= 1;
        sink.SetLength(0);
        if (merged)
        {
            await Assert.ThrowsAsync<InvalidDataException>(() => reader.RestoreAsync(slices, sink));
            Assert.Empty(sink.ToArray());
        }
        else
        {
            await reader.RestoreAsync(slices, sink);
            Assert.Equal((byte[])[.. C, .. A], sink.ToArray());
        }
    }
}
