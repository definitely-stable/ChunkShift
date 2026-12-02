using System.Buffers.Binary;
using System.Runtime.Intrinsics.Arm;
using System.Runtime.Intrinsics.X86;

namespace ChunkShift.Repository;

/// <summary>
/// Portable CRC32C (Castagnoli) correctness baseline; incremental reflected
/// state starts at all ones and the final result is complemented.
/// Hardware acceleration is a separate measured decision.
/// </summary>
internal static class RawPackCrc32C
{
    private static readonly uint[] Table = CreateTable();

    internal static uint Append(uint state, ReadOnlySpan<byte> data)
    {
        foreach (byte value in data)
        {
            state = Table[(state ^ value) & 0xff] ^ (state >> 8);
        }

        return state;
    }

    // Explicit experimental opt-in. The existing two-argument path remains
    // portable; readers do not change default behavior or persisted CRCs.
    internal static string AcceleratedBackend => Sse42.X64.IsSupported ? "sse42-x64" :
        Sse42.IsSupported ? "sse42" : Crc32.Arm64.IsSupported ? "arm64-crc" :
        Crc32.IsSupported ? "arm-crc" : "portable";

    internal static uint Append(uint state, ReadOnlySpan<byte> data, bool accelerated)
    {
        if (!accelerated) return Append(state, data);
        if (Sse42.IsSupported)
        {
            if (Sse42.X64.IsSupported)
            {
                while (data.Length >= 8)
                {
                    state = (uint)Sse42.X64.Crc32(state, BinaryPrimitives.ReadUInt64LittleEndian(data));
                    data = data[8..];
                }
            }
            while (data.Length >= 4)
            {
                state = Sse42.Crc32(state, BinaryPrimitives.ReadUInt32LittleEndian(data));
                data = data[4..];
            }
            if (data.Length >= 2)
            {
                state = Sse42.Crc32(state, BinaryPrimitives.ReadUInt16LittleEndian(data));
                data = data[2..];
            }
            return data.IsEmpty ? state : Sse42.Crc32(state, data[0]);
        }
        if (Crc32.IsSupported)
        {
            if (Crc32.Arm64.IsSupported)
            {
                while (data.Length >= 8)
                {
                    state = Crc32.Arm64.ComputeCrc32C(state, BinaryPrimitives.ReadUInt64LittleEndian(data));
                    data = data[8..];
                }
            }
            while (data.Length >= 4)
            {
                state = Crc32.ComputeCrc32C(state, BinaryPrimitives.ReadUInt32LittleEndian(data));
                data = data[4..];
            }
            if (data.Length >= 2)
            {
                state = Crc32.ComputeCrc32C(state, BinaryPrimitives.ReadUInt16LittleEndian(data));
                data = data[2..];
            }
            return data.IsEmpty ? state : Crc32.ComputeCrc32C(state, data[0]);
        }
        return Append(state, data);
    }

    private static uint[] CreateTable()
    {
        var table = new uint[256];
        for (uint i = 0; i < table.Length; i++)
        {
            uint value = i;
            for (int bit = 0; bit < 8; bit++)
            {
                value = (value >> 1) ^ ((value & 1) == 0 ? 0u : 0x82f63b78u);
            }

            table[i] = value;
        }

        return table;
    }
}
