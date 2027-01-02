using ChunkShift.Patching.Format;
using ChunkShift.Primitives;

namespace ChunkShift.Patching.Tests.Creation;

public sealed class ManifestReplayTests
{
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task ValidManifestReplacedOnRewindCannotChangeTheEmbeddedTarget(bool withBase)
    {
        var suite = withBase ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        byte[] first = await CreationTestSupport.CreateManifestAsync([1], suite);
        byte[] second = await CreationTestSupport.CreateManifestAsync([2], suite);
        Assert.Equal(first.Length, second.Length);
        using var a = new MemoryStream(first, writable: false);
        using var b = new MemoryStream(second, writable: false);
        var original = await ChunkManifest.VerifyManifestAsync(a);
        var replacement = await ChunkManifest.VerifyManifestAsync(b);
        Assert.True(original.IsValid);
        Assert.True(replacement.IsValid);
        Assert.NotEqual(original.Manifest.ManifestId, replacement.Manifest.ManifestId);

        using var changing = new ReplayStream(first, second);
        using var content = new MemoryStream([1], writable: false);
        using var patch = new MemoryStream();
        using var baseManifest = new MemoryStream(await CreationTestSupport.CreateManifestAsync([], suite));
        using var baseContent = new MemoryStream();
        PatchInfo? info = null;
        Exception? error = await Record.ExceptionAsync(async () =>
        {
            info = withBase
                ? await ChunkPatch.CreateAsync(baseManifest, baseContent, changing, content, patch)
                : await ChunkPatch.CreateAsync(changing, content, patch);
        });

        Assert.True(changing.Replaced);
        Assert.True(changing.CanRead);
        if (info != null)
        {
            using var embedded = new MemoryStream(patch.ToArray(),
                CspFormat.PreambleSize + CspFormat.SectionHeaderSize, second.Length, writable: false);
            var actual = await ChunkManifest.VerifyManifestAsync(embedded);
            Assert.True(actual.IsValid);
            Assert.Equal(info.TargetManifestId, actual.Manifest.ManifestId);
            Assert.Fail("Creation accepted a different manifest on replay.");
        }
        Assert.IsType<InvalidDataException>(error);
    }

    // Ordinary readable/seekable stream. The backing bytes change once,
    // on rewind after the first complete read. Subsequent reads are stable.
    private sealed class ReplayStream : MemoryStream
    {
        private readonly byte[] _image;
        private readonly byte[] _replacement;

        internal ReplayStream(byte[] image, byte[] replacement) : base(image, writable: false)
        {
            _image = image;
            _replacement = replacement;
        }

        internal bool Replaced { get; private set; }

        public override long Position
        {
            get => base.Position;
            set
            {
                if (!Replaced && value == 0 && base.Position == Length)
                {
                    _replacement.CopyTo(_image, 0);
                    Replaced = true;
                }
                base.Position = value;
            }
        }
    }
}
