using System.Buffers.Binary;

namespace ChunkShift.Repository.CompressionLab;

// Independent RFC 8878 envelope check for this lab's single dictionary-free frame.
internal static class LabZstdEnvelope
{
    internal static void Validate(ReadOnlySpan<byte> frame, int raw)
    {
        int p = 0;
        LabPackReader.Require(frame.Length >= 5 && BinaryPrimitives.ReadUInt32LittleEndian(frame) == 0xfd2fb528,
            "Zstd magic.");
        p = 4;
        byte d = frame[p++];
        LabPackReader.Require((d & 0x18) == 0 && (d & 3) == 0, "Zstd descriptor or dictionary.");
        bool single = (d & 32) != 0;
        ulong window = 0;
        if (!single)
        {
            LabPackReader.Require(p < frame.Length, "Zstd window.");
            int wd = frame[p++];
            ulong basis = 1UL << (10 + (wd >> 3));
            window = basis + (basis >> 3) * (uint)(wd & 7);
        }
        int sizeFlag = d >> 6;
        int n = sizeFlag switch { 0 => single ? 1 : 0, 1 => 2, 2 => 4, _ => 8 };
        LabPackReader.Require(n != 0 && n <= frame.Length - p, "Zstd content size.");
        ulong size = 0;
        for (int i = 0; i < n; i++) size |= (ulong)frame[p++] << (8 * i);
        if (n == 2) size += 256;
        LabPackReader.Require(size == (ulong)raw && (single ? size : window) <= 1048576, "Zstd content/window bound.");
        bool last;
        do
        {
            LabPackReader.Require(frame.Length - p >= 3, "Zstd block header.");
            int h = frame[p] | (frame[p + 1] << 8) | (frame[p + 2] << 16);
            p += 3;
            last = (h & 1) != 0;
            int type = (h >> 1) & 3, blockSize = h >> 3;
            LabPackReader.Require(type != 3 && blockSize <= 131072, "Zstd block type/size.");
            int bytes = type == 1 ? 1 : blockSize;
            LabPackReader.Require(bytes <= frame.Length - p, "Zstd block extent.");
            p += bytes;
        } while (!last);
        LabPackReader.Require(frame.Length - p == ((d & 4) != 0 ? 4 : 0), "Zstd trailing or checksum extent.");
    }
}
