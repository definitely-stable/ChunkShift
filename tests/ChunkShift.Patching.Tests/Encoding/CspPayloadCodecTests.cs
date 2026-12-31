using System.Text;
using ChunkShift.Patching.Encoding;
using ChunkShift.Patching.Format;

namespace ChunkShift.Patching.Tests.Encoding;

/// <summary>
/// Codec round trips and guards for CSP payload encodings 0 and 1
/// (docs/architecture/CSP-V1-CANDIDATE.md section 5).
/// </summary>
public sealed class CspPayloadCodecTests
{
    [Theory]
    [InlineData(1, true, false)]
    [InlineData(1, true, true)]
    [InlineData(1, false, false)]
    [InlineData(1, false, true)]
    [InlineData(3, true, false)]
    [InlineData(3, true, true)]
    [InlineData(3, false, false)]
    [InlineData(3, false, true)]
    [InlineData(19, true, false)]
    [InlineData(19, true, true)]
    [InlineData(19, false, false)]
    [InlineData(19, false, true)]
    public void RoundTrips_AtEveryLevel(int level, bool compressible, bool withDictionary)
    {
        byte[] chunk = compressible
            ? Compressible(64 * 1024)
            : RandomBytes(4096, 0xC0FFEEu);
        byte[] dictionary = withDictionary ? DictionaryFor(compressible) : [];

        using var encoder = new CspPayloadEncoder(level);
        byte[] frame = encoder.EncodeZstd(chunk, dictionary).ToArray();

        ZstdFrameEnvelope.Validate(frame, chunk.Length);

        (ulong contentSize, ulong window) = ZstdFrameHeader.Read(frame);
        Assert.Equal((ulong)chunk.Length, contentSize);
        Assert.InRange(window, 1UL, (ulong)ZstdFrameEnvelope.MaximumWindowBytes);

        byte[] destination = new byte[chunk.Length];
        using var decoder = new CspPayloadDecoder();
        decoder.Decode(CspFormat.EncodingZstd, frame, dictionary, destination);

        Assert.Equal(chunk, destination);
    }

    [Fact]
    public void ChunkLargerThanOneMiB_ProducesABoundedWindowAndDecodes()
    {
        byte[] chunk = Compressible(1_500_000);

        using var encoder = new CspPayloadEncoder(3);
        byte[] frame = encoder.EncodeZstd(chunk, []).ToArray();

        ZstdFrameEnvelope.Validate(frame, chunk.Length);

        (ulong contentSize, ulong window) = ZstdFrameHeader.Read(frame);
        Assert.Equal((ulong)chunk.Length, contentSize);
        Assert.InRange(window, 1UL, (ulong)ZstdFrameEnvelope.MaximumWindowBytes);

        byte[] destination = new byte[chunk.Length];
        using var decoder = new CspPayloadDecoder();
        decoder.Decode(CspFormat.EncodingZstd, frame, [], destination);

        Assert.Equal(chunk, destination);
    }

    [Fact]
    public void ReusingOneEncoder_ClearsThePreviousDictionary()
    {
        byte[] chunk = Compressible(8 * 1024);
        byte[] dictionary = DictionaryFor(compressible: true);

        using var encoder = new CspPayloadEncoder(3);
        byte[] withDictionary = encoder.EncodeZstd(chunk, dictionary).ToArray();
        byte[] withoutDictionary = encoder.EncodeZstd(chunk, []).ToArray();

        using var decoder = new CspPayloadDecoder();
        byte[] destination = new byte[chunk.Length];

        decoder.Decode(CspFormat.EncodingZstd, withDictionary, dictionary, destination);
        Assert.Equal(chunk, destination);

        // If the second call had kept the first dictionary, this frame would
        // only decode correctly against it.
        decoder.Decode(CspFormat.EncodingZstd, withoutDictionary, [], destination);
        Assert.Equal(chunk, destination);
    }

    // Every dictionary load mode (PATCH-ENC-003) must use the dictionary, so
    // an edited copy of 64 KiB of random base bytes compresses to a fraction
    // of the chunk, and each frame decodes against the raw content only.
    [Theory]
    [InlineData(3, 0, 0, 0)]
    [InlineData(3, 1, 0, 0)]
    [InlineData(3, 2, 0, 0)]
    [InlineData(19, 0, 0, 0)]
    [InlineData(19, 1, 0, 0)]
    [InlineData(19, 2, 0, 0)]
    [InlineData(19, 0, 18, 19)]
    [InlineData(19, 1, 18, 19)]
    [InlineData(19, 2, 18, 19)]
    public void DictionaryLoadModes_UseTheDictionary(int level, int load, int hashLog, int chainLog)
    {
        byte[] dictionary = RandomBytes(512 * 1024, 0xBA5Eu);
        byte[] chunk = dictionary.AsSpan(300 * 1024, 64 * 1024).ToArray();
        chunk[1000] ^= 0x5A;
        chunk[40_000] ^= 0xA5;

        using var encoder = new CspPayloadEncoder(level, (CspDictionaryLoad)load, hashLog, chainLog);
        using var decoder = new CspPayloadDecoder();
        byte[] destination = new byte[chunk.Length];

        // The encoder is reused across entries with and without a dictionary,
        // as the builder uses it.
        for (int round = 0; round < 2; round++)
        {
            byte[] frame = encoder.EncodeZstd(chunk, dictionary).ToArray();
            ZstdFrameEnvelope.Validate(frame, chunk.Length);
            Assert.InRange(frame.Length, 1, 1024);
            decoder.Decode(CspFormat.EncodingZstd, frame, dictionary, destination);
            Assert.Equal(chunk, destination);

            byte[] plain = encoder.EncodeZstd(chunk, []).ToArray();
            Assert.True(plain.Length > chunk.Length / 2, "A frame without a dictionary kept the previous one.");
            decoder.Decode(CspFormat.EncodingZstd, plain, [], destination);
            Assert.Equal(chunk, destination);
        }
    }

    // The load mode and the table caps apply to dictionary entries only: an
    // entry without a dictionary gets the default policy's frame.
    [Theory]
    [InlineData(1, 0, 0)]
    [InlineData(2, 0, 0)]
    [InlineData(0, 18, 19)]
    [InlineData(2, 18, 19)]
    public void DictionaryLoadModes_WithoutADictionary_MatchTheDefaultFrame(int load, int hashLog, int chainLog)
    {
        byte[] chunk = Compressible(64 * 1024);
        chunk[100] = 0;

        using var reference = new CspPayloadEncoder(19);
        using var encoder = new CspPayloadEncoder(19, (CspDictionaryLoad)load, hashLog, chainLog);

        Assert.Equal(
            reference.EncodeZstd(chunk, []).ToArray(),
            encoder.EncodeZstd(chunk, []).ToArray());
    }

    [Fact]
    public void ReusingOneDecoder_ClearsThePreviousDictionary()
    {
        byte[] chunk = Compressible(8 * 1024);
        byte[] dictionary = DictionaryFor(compressible: true);

        using var encoder = new CspPayloadEncoder(3);
        byte[] withDictionary = encoder.EncodeZstd(chunk, dictionary).ToArray();
        byte[] withoutDictionary = encoder.EncodeZstd(chunk, []).ToArray();

        using var decoder = new CspPayloadDecoder();
        byte[] destination = new byte[chunk.Length];

        decoder.Decode(CspFormat.EncodingZstd, withDictionary, dictionary, destination);
        Assert.Equal(chunk, destination);

        decoder.Decode(CspFormat.EncodingZstd, withoutDictionary, [], destination);
        Assert.Equal(chunk, destination);
    }

    [Fact]
    public void ReusedDecoder_BorrowsOnlyTheCurrentDictionarySliceAndRecoversAfterAnError()
    {
        var backing = new byte[CspDictionary.MaximumBytes + 64];
        using var encoder = new CspPayloadEncoder(3, CspDictionaryLoad.Prefix, 20, 20);
        using var decoder = new CspPayloadDecoder();
        var output = new byte[64 * 1024 + 2];
        foreach (int length in new[] { CspDictionary.MaximumBytes, 96 * 1024, 128 * 1024 })
        {
            RandomBytes(length, (uint)length + 1).CopyTo(backing, 19);
            Span<byte> dictionary = backing.AsSpan(19, length);
            byte[] target = dictionary[^65536..].ToArray();
            target[256] ^= 0x5A;
            byte[] frame = encoder.EncodeZstd(target, dictionary).ToArray();
            Assert.InRange(frame.Length, 1, 1024);

            decoder.Decode(CspFormat.EncodingZstd, frame, dictionary, output.AsSpan(1, target.Length));
            Assert.True(output.AsSpan(1, target.Length).SequenceEqual(target));
            Assert.Throws<InvalidDataException>(() =>
                decoder.Decode(CspFormat.EncodingZstd, frame, [], output.AsSpan(1, target.Length)));
            Assert.Equal(0, output[0]);
            Assert.Equal(0, output[^1]);
        }
    }

    [Fact]
    public void RawEncoding_CopiesTheStoredBytes()
    {
        byte[] stored = RandomBytes(256, 0x5EEDu);
        byte[] destination = new byte[stored.Length];

        using var decoder = new CspPayloadDecoder();
        decoder.Decode(CspFormat.EncodingRaw, stored, [], destination);

        Assert.Equal(stored, destination);
    }

    [Fact]
    public void RawEncoding_WrongStoredLength_ThrowsInvalidOperationException()
    {
        using var decoder = new CspPayloadDecoder();

        Assert.Throws<InvalidOperationException>(
            () => decoder.Decode(CspFormat.EncodingRaw, [1, 2, 3], [], new byte[4]));
    }

    [Fact]
    public void RawEncoding_WithDictionary_ThrowsInvalidOperationException()
    {
        using var decoder = new CspPayloadDecoder();

        Assert.Throws<InvalidOperationException>(
            () => decoder.Decode(CspFormat.EncodingRaw, [1, 2, 3], [4, 5, 6], new byte[3]));
    }

    [Fact]
    public void MagicPrefixedDictionary_IsNotUsable()
    {
        byte[] dictionary = [0x37, 0xA4, 0x30, 0xEC, 0x00, 0x01];

        Assert.False(CspDictionary.IsUsable(dictionary));

        using var encoder = new CspPayloadEncoder(3);
        Assert.Throws<ArgumentException>(() =>
        {
            _ = encoder.EncodeZstd([1, 2, 3], dictionary);
        });

        using var decoder = new CspPayloadDecoder();
        Assert.Throws<InvalidOperationException>(
            () => decoder.Decode(
                CspFormat.EncodingZstd,
                [0x28, 0xB5, 0x2F, 0xFD, 0x20, 0x00, 0x01, 0x00, 0x00],
                dictionary,
                new byte[1]));
    }

    [Fact]
    public void DictionaryAtTheLimit_IsUsable_AndOneByteMoreIsNot()
    {
        Assert.True(CspDictionary.IsUsable(new byte[CspDictionary.MaximumBytes]));
        Assert.False(CspDictionary.IsUsable(new byte[CspDictionary.MaximumBytes + 1]));
        Assert.True(CspDictionary.IsUsable([]));
    }

    [Fact]
    public void UnknownEncoding_ThrowsNotSupportedException()
    {
        using var decoder = new CspPayloadDecoder();

        Assert.Throws<NotSupportedException>(
            () => decoder.Decode(2, [1, 2, 3], [], new byte[3]));
    }

    [Fact]
    public void DecodeAfterDispose_ThrowsObjectDisposedException()
    {
        var decoder = new CspPayloadDecoder();
        decoder.Dispose();

        Assert.Throws<ObjectDisposedException>(
            () => decoder.Decode(CspFormat.EncodingRaw, [1], [], new byte[1]));
    }

    [Fact]
    public void EncodeAfterDispose_ThrowsObjectDisposedException()
    {
        var encoder = new CspPayloadEncoder(3);
        encoder.Dispose();

        Assert.Throws<ObjectDisposedException>(() =>
        {
            _ = encoder.EncodeZstd([1], []);
        });
    }

    [Fact]
    public void MemoryPrefixOverloads_ValidateOnlyTheSelectedSliceAndRecover()
    {
        byte[] backing = new byte[CspDictionary.MaximumBytes + 8];
        byte[] magic = [0x37, 0xA4, 0x30, 0xEC];
        magic.CopyTo(backing, 1);
        ReadOnlyMemory<byte> formatted = backing.AsMemory(1, magic.Length);
        ReadOnlyMemory<byte> oversized = backing.AsMemory(7);
        ReadOnlyMemory<byte> valid = backing.AsMemory(8);
        byte[] chunk = Compressible(4096);
        byte[] output = new byte[chunk.Length];

        using var encoder = new CspPayloadEncoder(3);
        using var decoder = new CspPayloadDecoder();
        byte[] frame = encoder.EncodeZstd(chunk, valid).ToArray();

        foreach (ReadOnlyMemory<byte> invalid in new[] { formatted, oversized })
        {
            Assert.Throws<ArgumentException>(() => encoder.EncodeZstd(chunk, invalid));
            Assert.Throws<InvalidOperationException>(() =>
                decoder.Decode(CspFormat.EncodingZstd, frame, invalid, output));
        }

        Assert.Throws<InvalidOperationException>(() =>
            decoder.Decode(CspFormat.EncodingRaw, chunk, valid, output));
        Assert.Throws<NotSupportedException>(() => decoder.Decode(2, frame, valid, output));
        decoder.Decode(CspFormat.EncodingZstd, encoder.EncodeZstd(chunk, valid), valid, output);
        Assert.Equal(chunk, output);
    }

    [Fact]
    public void ReusedEncoder_AlternatesLargeAndEmptyPrefixesAcrossLongRuns()
    {
        ReadOnlyMemory<byte> prefix = RandomBytes(160 * 1024, 0xD1C7u).AsMemory(7);
        byte[] chunk = prefix.Span[^1024..].ToArray();
        byte[] output = new byte[chunk.Length];
        using var encoder = new CspPayloadEncoder(19, CspDictionaryLoad.Prefix, 20, 20);
        using var decoder = new CspPayloadDecoder();

        // Cross two 128-frame context lifetimes, once with a prefix and
        // once without. Each frame must decode with just its own history.
        for (int index = 0; index < 260; index++)
        {
            ReadOnlyMemory<byte> dictionary = index % 3 == 1 ? ReadOnlyMemory<byte>.Empty : prefix;
            ReadOnlySpan<byte> frame = encoder.EncodeZstd(chunk, dictionary);
            Assert.Equal(dictionary.IsEmpty, frame.Length > chunk.Length / 2);
            output.AsSpan().Clear();
            decoder.Decode(CspFormat.EncodingZstd, frame, dictionary, output);
            Assert.Equal(chunk, output);
        }
    }

    [Fact]
    public void MemoryPrefixOverloads_ReuseAcrossDictionaryAndEmptyFramesAndRecoverAfterError()
    {
        byte[] backing = new byte[CspDictionary.MaximumBytes + 64];
        RandomBytes(backing.Length, 0xA11CEu).CopyTo(backing, 0);
        ReadOnlyMemory<byte> dictionary = backing.AsMemory(31, 256 * 1024);

        byte[] chunk = dictionary.Span.Slice(128 * 1024, 64 * 1024).ToArray();
        chunk[512] ^= 0x5A;
        chunk[32_000] ^= 0xA5;

        using var encoder = new CspPayloadEncoder(19, CspDictionaryLoad.Prefix, 20, 20);
        using var decoder = new CspPayloadDecoder();
        byte[] output = new byte[chunk.Length];

        byte[] withDict = encoder.EncodeZstd(chunk, dictionary).ToArray();
        Assert.InRange(withDict.Length, 1, 1024);

        // Encoding without a dictionary after a memory prefix must clear it.
        byte[] withoutDict = encoder.EncodeZstd(chunk, ReadOnlyMemory<byte>.Empty).ToArray();
        Assert.True(withoutDict.Length > chunk.Length / 2);

        decoder.Decode(CspFormat.EncodingZstd, withDict, dictionary, output);
        Assert.Equal(chunk, output);

        // Trigger a decode error (missing prefix), then verify full recovery on
        // both empty-prefix and memory-prefix frames.
        Assert.Throws<InvalidDataException>(() =>
            decoder.Decode(CspFormat.EncodingZstd, withDict, ReadOnlyMemory<byte>.Empty, output));

        decoder.Decode(CspFormat.EncodingZstd, withoutDict, ReadOnlyMemory<byte>.Empty, output);
        Assert.Equal(chunk, output);

        decoder.Decode(CspFormat.EncodingZstd, withDict, dictionary, output);
        Assert.Equal(chunk, output);
    }

    [Fact]
    public void ChunkLargerThanOneMiBWithDictionary_ProducesBoundedWindowAndDecodes()
    {
        byte[] dictionary = RandomBytes(256 * 1024, 0xD1C701u);
        byte[] chunk = new byte[ZstdFrameEnvelope.MaximumWindowBytes + 1024];
        Compressible(chunk.Length).CopyTo(chunk, 0);
        dictionary.AsSpan(0, 64 * 1024).CopyTo(chunk.AsSpan(0, 64 * 1024));

        using var encoder = new CspPayloadEncoder(3, CspDictionaryLoad.Prefix, 20, 20);
        byte[] frame = encoder.EncodeZstd(chunk, dictionary.AsMemory()).ToArray();

        ZstdFrameEnvelope.Validate(frame, chunk.Length);

        (ulong contentSize, ulong window) = ZstdFrameHeader.Read(frame);
        Assert.Equal((ulong)chunk.Length, contentSize);
        Assert.InRange(window, 1UL, (ulong)ZstdFrameEnvelope.MaximumWindowBytes);

        byte[] destination = new byte[chunk.Length];
        using var decoder = new CspPayloadDecoder();
        decoder.Decode(CspFormat.EncodingZstd, frame, dictionary.AsMemory(), destination);
        Assert.Equal(chunk, destination);
    }

    [Fact]
    public void TrailingBytesAndCorruptChecksum_AreRejectedWithInvalidDataException()
    {
        byte[] chunk = Compressible(4096);
        using var encoder = new CspPayloadEncoder(3);
        byte[] frame = encoder.EncodeZstd(chunk, ReadOnlyMemory<byte>.Empty).ToArray();

        using var decoder = new CspPayloadDecoder();
        byte[] output = new byte[chunk.Length];

        // Trailing byte after a valid frame must throw InvalidDataException.
        byte[] trailing = [.. frame, 0x00];
        Assert.Throws<InvalidDataException>(() =>
            decoder.Decode(CspFormat.EncodingZstd, trailing, ReadOnlyMemory<byte>.Empty, output));

        // Valid single-segment RLE frame of 4 x 'A' without a content checksum.
        byte[] validRleNoChecksum = [0x28, 0xB5, 0x2F, 0xFD, 0x20, 0x04, 0x23, 0x00, 0x00, (byte)'A'];
        byte[] rleOutput = new byte[4];
        decoder.Decode(CspFormat.EncodingZstd, validRleNoChecksum, ReadOnlyMemory<byte>.Empty, rleOutput);
        Assert.Equal("AAAA"u8.ToArray(), rleOutput);

        // Same frame with Content_Checksum_Flag (bit 2 -> 0x24) and valid xxHash64 low-32 checksum of "AAAA" (0x2BC43E77 LE).
        byte[] validRleWithChecksum = [0x28, 0xB5, 0x2F, 0xFD, 0x24, 0x04, 0x23, 0x00, 0x00, (byte)'A', 0x77, 0x3E, 0xC4, 0x2B];
        rleOutput.AsSpan().Clear();
        decoder.Decode(CspFormat.EncodingZstd, validRleWithChecksum, ReadOnlyMemory<byte>.Empty, rleOutput);
        Assert.Equal("AAAA"u8.ToArray(), rleOutput);

        // Flip one checksum byte and confirm the decoder rejects it and stays reusable.
        byte[] badChecksum = [.. validRleWithChecksum];
        badChecksum[^1] ^= 0xFF;
        Assert.Throws<InvalidDataException>(() =>
            decoder.Decode(CspFormat.EncodingZstd, badChecksum, ReadOnlyMemory<byte>.Empty, rleOutput));

        rleOutput.AsSpan().Clear();
        decoder.Decode(CspFormat.EncodingZstd, validRleWithChecksum, ReadOnlyMemory<byte>.Empty, rleOutput);
        Assert.Equal("AAAA"u8.ToArray(), rleOutput);
    }

    private static byte[] Compressible(int length)
    {
        const string line = "ChunkShift declarative patch payload, ";
        string text = string.Concat(
            Enumerable.Repeat(line, (length / line.Length) + 1));

        return System.Text.Encoding.ASCII.GetBytes(text[..length]);
    }

    private static byte[] RandomBytes(int length, uint seed)
    {
        var bytes = new byte[length];
        uint state = seed;

        for (int index = 0; index < bytes.Length; index++)
        {
            state ^= state << 13;
            state ^= state >> 17;
            state ^= state << 5;
            bytes[index] = (byte)state;
        }

        return bytes;
    }

    private static byte[] DictionaryFor(bool compressible) =>
        compressible ? Compressible(4096) : RandomBytes(1024, 0xD1C7u);

    /// <summary>
    /// Reads the RFC 8878 header fields a test asserts on: the declared
    /// content size and the window (the content size for a single-segment
    /// frame, otherwise the <c>Window_Descriptor</c> value).
    /// </summary>
    private static class ZstdFrameHeader
    {
        internal static (ulong ContentSize, ulong Window) Read(ReadOnlySpan<byte> frame)
        {
            Assert.Equal(0xFD2FB528u, System.Buffers.Binary.BinaryPrimitives
                .ReadUInt32LittleEndian(frame));

            byte descriptor = frame[4];
            bool singleSegment = (descriptor & 0x20) != 0;
            int contentSizeFlag = descriptor >> 6;
            int position = 5;
            ulong window = 0;

            if (!singleSegment)
            {
                byte windowDescriptor = frame[position];
                position++;

                int windowLog = 10 + (windowDescriptor >> 3);
                ulong windowBase = 1UL << windowLog;
                window = windowBase
                    + ((windowBase >> 3) * (ulong)(windowDescriptor & 0x07));
            }

            position += (descriptor & 0x03) switch
            {
                0 => 0,
                1 => 1,
                2 => 2,
                _ => 4,
            };

            int contentSizeSize = (singleSegment
                ? new[] { 1, 2, 4, 8 }
                : new[] { 0, 2, 4, 8 })[contentSizeFlag];
            ulong contentSize = 0;

            for (int index = 0; index < contentSizeSize; index++)
            {
                contentSize |= (ulong)frame[position + index] << (8 * index);
            }

            if (contentSizeSize == 2)
            {
                contentSize += 256;
            }

            return (contentSize, singleSegment ? contentSize : window);
        }
    }
}
