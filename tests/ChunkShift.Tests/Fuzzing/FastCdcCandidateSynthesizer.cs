using ChunkShift.Chunking;

namespace ChunkShift.Tests.Fuzzing;

/// <summary>
/// Requested Gear predicate class for a synthesized chunk-relative position.
/// </summary>
internal enum CutCandidateKind
{
    /// <summary>Matches the active mask at that chunk-relative offset.</summary>
    Natural = 0,

    /// <summary>Matches <see cref="FastCdcProfile.StrictMask"/> and does NOT match <see cref="FastCdcProfile.RelaxedMask"/>.</summary>
    StrictOnly = 1,

    /// <summary>Matches <see cref="FastCdcProfile.RelaxedMask"/> and does NOT match <see cref="FastCdcProfile.StrictMask"/>.</summary>
    RelaxedOnly = 2,

    /// <summary>Matches both <see cref="FastCdcProfile.StrictMask"/> and <see cref="FastCdcProfile.RelaxedMask"/>.</summary>
    StrictAndRelaxed = 3,
}

/// <summary>
/// Deterministic xorshift64 PRNG shared across #137 fuzzing and oracle harnesses.
/// </summary>
internal struct XorShift64(ulong seed)
{
    private ulong _state = seed == 0 ? 0x9E37_79B9_7F4A_7C15UL : seed;

    internal ulong NextUInt64()
    {
        ulong x = _state;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        _state = x;
        return x;
    }

    internal int NextInt(int maxExclusive) => (int)(NextUInt64() % (ulong)maxExclusive);

    internal byte[] NextBytes(int length)
    {
        byte[] data = new byte[length];
        Fill(data);
        return data;
    }

    internal void Fill(Span<byte> destination)
    {
        int i = 0;
        while (i + 8 <= destination.Length)
        {
            BitConverter.TryWriteBytes(destination.Slice(i, 8), NextUInt64());
            i += 8;
        }

        if (i < destination.Length)
        {
            ulong tail = NextUInt64();
            while (i < destination.Length)
            {
                destination[i++] = (byte)tail;
                tail >>= 8;
            }
        }
    }
}

/// <summary>
/// Deterministic synthesizer that places exact FastCDC cut candidates at requested
/// chunk-relative positions under the frozen zero-started Gear recurrence.
/// </summary>
internal static class FastCdcCandidateSynthesizer
{
    internal static ulong MaskForOffset(int chunkRelativeOffset, FastCdcProfile profile) =>
        chunkRelativeOffset < profile.Target ? profile.StrictMask : profile.RelaxedMask;

    internal static (ulong RequiredZero, ulong ForbiddenZero) GetMaskConstraints(
        int position,
        CutCandidateKind kind,
        FastCdcProfile profile) => kind switch
    {
        CutCandidateKind.Natural => (MaskForOffset(position, profile), 0UL),
        CutCandidateKind.StrictOnly => (profile.StrictMask, profile.RelaxedMask),
        CutCandidateKind.RelaxedOnly => (profile.RelaxedMask, profile.StrictMask),
        CutCandidateKind.StrictAndRelaxed => (profile.StrictMask | profile.RelaxedMask, 0UL),
        _ => throw new ArgumentOutOfRangeException(nameof(kind), kind, "Unknown candidate kind."),
    };

    /// <summary>
    /// Computes the exact zero-started Gear hash for <paramref name="chunk"/> at
    /// <paramref name="positionInclusive"/> (starting from zero at <see cref="FastCdcProfile.Minimum"/>).
    /// </summary>
    internal static ulong ComputeZeroStartedHash(
        ReadOnlySpan<byte> chunk,
        int positionInclusive,
        FastCdcProfile profile)
    {
        ulong hash = 0;
        for (int i = profile.Minimum; i <= positionInclusive; i++)
        {
            hash = unchecked((hash << 1) + FastCdcGearTable.Get(chunk[i]));
        }

        return hash;
    }

    /// <summary>
    /// Synthesizes a high-entropy buffer with zero natural cuts in
    /// [<see cref="FastCdcProfile.Minimum"/>, <paramref name="endExclusive"/>).
    /// </summary>
    internal static byte[] BuildNoCutBuffer(
        int totalLength,
        FastCdcProfile profile,
        ref XorShift64 rng,
        int endExclusive = -1)
    {
        byte[] buffer = rng.NextBytes(totalLength);
        int limit = endExclusive < 0 ? Math.Min(totalLength, profile.Maximum) : Math.Min(totalLength, endExclusive);
        SuppressCuts(buffer, profile.Minimum, limit, profile);
        return buffer;
    }

    /// <summary>
    /// Synthesizes a high-entropy buffer with the specified candidate(s) placed under the
    /// continuous zero-started Gear recurrence and all other positions suppressed.
    /// </summary>
    internal static byte[] BuildMultiCandidateBuffer(
        int totalLength,
        ReadOnlySpan<(int Position, CutCandidateKind Kind)> candidates,
        FastCdcProfile profile,
        ref XorShift64 rng,
        bool suppressAfterLast = false)
    {
        byte[] buffer = rng.NextBytes(totalLength);
        PlaceMultiCandidateChunk(buffer, candidates, profile, ref rng, suppressAfterLast);
        return buffer;
    }

    /// <summary>
    /// Modifies <paramref name="chunk"/> in place so that every requested position satisfies its
    /// <see cref="CutCandidateKind"/> predicate under the exact zero-started Gear recurrence,
    /// while no unintended position inside [<see cref="FastCdcProfile.Minimum"/>, lastCandidate]
    /// triggers a natural cut.
    /// </summary>
    internal static void PlaceMultiCandidateChunk(
        Span<byte> chunk,
        ReadOnlySpan<(int Position, CutCandidateKind Kind)> candidates,
        FastCdcProfile profile,
        ref XorShift64 rng,
        bool suppressAfterLast = false)
    {
        int maxAllowed = Math.Min(chunk.Length, profile.Maximum);
        int cursor = profile.Minimum;

        for (int i = 0; i < candidates.Length; i++)
        {
            (int pos, CutCandidateKind kind) = candidates[i];
            if (pos < profile.Minimum || pos >= maxAllowed)
            {
                throw new ArgumentOutOfRangeException(
                    nameof(candidates),
                    $"Candidate position {pos} must lie within [{profile.Minimum}, {maxAllowed}).");
            }

            if (pos < cursor)
            {
                throw new ArgumentException(
                    $"Candidate positions must be strictly increasing (got {pos} after {cursor - 1}).",
                    nameof(candidates));
            }

            (ulong requiredZero, ulong forbiddenZero) = GetMaskConstraints(pos, kind, profile);
            ForceCandidateAt(chunk, pos, cursor, requiredZero, forbiddenZero, profile, ref rng);
            cursor = pos + 1;
        }

        if (suppressAfterLast && cursor < maxAllowed)
        {
            SuppressCuts(chunk, cursor, maxAllowed, profile);
        }
    }

    /// <summary>
    /// Ensures no byte in [<paramref name="fromInclusive"/>, <paramref name="toExclusive"/>)
    /// matches the active mask under the exact zero-started Gear hash from <see cref="FastCdcProfile.Minimum"/>.
    /// </summary>
    internal static void SuppressCuts(
        Span<byte> chunk,
        int fromInclusive,
        int toExclusive,
        FastCdcProfile profile)
    {
        if (toExclusive <= fromInclusive || toExclusive <= profile.Minimum)
        {
            return;
        }

        int start = Math.Max(profile.Minimum, fromInclusive);
        ulong hash = start > profile.Minimum
            ? ComputeZeroStartedHash(chunk, start - 1, profile)
            : 0UL;

        for (int i = start; i < toExclusive; i++)
        {
            ulong mask = MaskForOffset(i, profile);
            byte original = chunk[i];
            ulong shifted = hash << 1;
            ulong next = unchecked(shifted + FastCdcGearTable.Get(original));

            if ((next & mask) == 0)
            {
                bool fixedByte = false;
                for (int step = 1; step < 256; step++)
                {
                    byte candidate = (byte)(original + step);
                    next = unchecked(shifted + FastCdcGearTable.Get(candidate));
                    if ((next & mask) != 0)
                    {
                        chunk[i] = candidate;
                        fixedByte = true;
                        break;
                    }
                }

                if (!fixedByte)
                {
                    throw new InvalidOperationException(
                        $"Unable to suppress Gear cut at chunk-relative offset {i}.");
                }
            }

            hash = next;
        }
    }

    /// <summary>
    /// Builds a high-entropy chunk whose exact natural cut occurs at <paramref name="cutPosition"/>,
    /// using <paramref name="kind"/> (which must trigger the active mask when <paramref name="kind"/>
    /// is expected to cut; use <see cref="PlaceMultiCandidateChunk"/> for non-cutting shadows).
    /// </summary>
    internal static byte[] BuildSingleCutBuffer(
        int totalLength,
        int cutPosition,
        FastCdcProfile profile,
        ref XorShift64 rng,
        CutCandidateKind kind = CutCandidateKind.Natural) =>
        BuildMultiCandidateBuffer(totalLength, [(cutPosition, kind)], profile, ref rng);

    /// <summary>
    /// Tries to place a pair of candidates at exact offsets <paramref name="p1"/> and <paramref name="p2"/>
    /// even when <paramref name="p2"/> - <paramref name="p1"/> &lt; 4 (useful for smaller profiles such as
    /// Target=1024 where adjacent 1-byte switches at Target-1/Target are fast to synthesize).
    /// </summary>
    internal static byte[] BuildAdjacentPairBuffer(
        int totalLength,
        int p1,
        CutCandidateKind kind1,
        int p2,
        CutCandidateKind kind2,
        FastCdcProfile profile,
        ref XorShift64 rng)
    {
        if (p2 <= p1 || p2 - p1 > 3)
        {
            return BuildMultiCandidateBuffer(totalLength, [(p1, kind1), (p2, kind2)], profile, ref rng);
        }

        int maxAllowed = Math.Min(totalLength, profile.Maximum);
        if (p1 < profile.Minimum + 3 || p2 >= maxAllowed)
        {
            throw new ArgumentOutOfRangeException(
                nameof(p1),
                $"Adjacent pair ({p1}, {p2}) must lie inside [{profile.Minimum + 3}, {maxAllowed}).");
        }

        byte[] buffer = rng.NextBytes(totalLength);
        SuppressCuts(buffer, profile.Minimum, p1 - 3, profile);

        ulong baseHash = p1 - 4 >= profile.Minimum
            ? ComputeZeroStartedHash(buffer, p1 - 4, profile)
            : 0UL;

        (ulong req1, ulong forb1) = GetMaskConstraints(p1, kind1, profile);
        (ulong req2, ulong forb2) = GetMaskConstraints(p2, kind2, profile);
        ulong m0 = MaskForOffset(p1 - 3, profile);
        ulong m1 = MaskForOffset(p1 - 2, profile);
        ulong m2 = MaskForOffset(p1 - 1, profile);
        int gap = p2 - p1;

        ReadOnlySpan<ulong> table = FastCdcGearTable.Values;
        const int maxAttempts = 4_000_000;

        for (int attempt = 0; attempt < maxAttempts; attempt++)
        {
            int b0 = rng.NextInt(256);
            ulong h0 = unchecked((baseHash << 1) + table[b0]);
            if ((h0 & m0) == 0)
            {
                continue;
            }

            int b1 = rng.NextInt(256);
            ulong h1 = unchecked((h0 << 1) + table[b1]);
            if ((h1 & m1) == 0)
            {
                continue;
            }

            int b2 = rng.NextInt(256);
            ulong h2 = unchecked((h1 << 1) + table[b2]);
            if ((h2 & m2) == 0)
            {
                continue;
            }

            ulong h3Shift = h2 << 1;
            for (int b3 = 0; b3 < 256; b3++)
            {
                ulong h3 = unchecked(h3Shift + table[b3]);
                if ((h3 & req1) != 0 || (forb1 != 0 && (h3 & forb1) == 0))
                {
                    continue;
                }

                if (TryFinishGap(buffer, p1, h3, gap, req2, forb2, profile, table, ref rng))
                {
                    buffer[p1 - 3] = (byte)b0;
                    buffer[p1 - 2] = (byte)b1;
                    buffer[p1 - 1] = (byte)b2;
                    buffer[p1] = (byte)b3;
                    return buffer;
                }
            }
        }

        throw new InvalidOperationException(
            $"Unable to synthesize adjacent candidate pair at ({p1}:{kind1}, {p2}:{kind2}) within {maxAttempts} attempts.");
    }

    private static bool TryFinishGap(
        byte[] buffer,
        int p1,
        ulong hAtP1,
        int gap,
        ulong req2,
        ulong forb2,
        FastCdcProfile profile,
        ReadOnlySpan<ulong> table,
        ref XorShift64 rng)
    {
        if (gap == 1)
        {
            ulong s = hAtP1 << 1;
            for (int b = 0; b < 256; b++)
            {
                ulong h = unchecked(s + table[b]);
                if ((h & req2) == 0 && (forb2 == 0 || (h & forb2) != 0))
                {
                    buffer[p1 + 1] = (byte)b;
                    return true;
                }
            }

            return false;
        }

        if (gap == 2)
        {
            ulong mg1 = MaskForOffset(p1 + 1, profile);
            int start1 = rng.NextInt(256);
            ulong s1 = hAtP1 << 1;
            for (int i = 0; i < 64; i++)
            {
                int b1 = (start1 + i) & 0xFF;
                ulong h1 = unchecked(s1 + table[b1]);
                if ((h1 & mg1) == 0)
                {
                    continue;
                }

                ulong s2 = h1 << 1;
                for (int b2 = 0; b2 < 256; b2++)
                {
                    ulong h2 = unchecked(s2 + table[b2]);
                    if ((h2 & req2) == 0 && (forb2 == 0 || (h2 & forb2) != 0))
                    {
                        buffer[p1 + 1] = (byte)b1;
                        buffer[p1 + 2] = (byte)b2;
                        return true;
                    }
                }
            }

            return false;
        }

        // gap == 3
        ulong m1 = MaskForOffset(p1 + 1, profile);
        ulong m2 = MaskForOffset(p1 + 2, profile);
        ulong shift1 = hAtP1 << 1;
        for (int outer = 0; outer < 64; outer++)
        {
            int b1 = rng.NextInt(256);
            ulong h1 = unchecked(shift1 + table[b1]);
            if ((h1 & m1) == 0)
            {
                continue;
            }

            int b2 = rng.NextInt(256);
            ulong h2 = unchecked((h1 << 1) + table[b2]);
            if ((h2 & m2) == 0)
            {
                continue;
            }

            ulong shift3 = h2 << 1;
            for (int b3 = 0; b3 < 256; b3++)
            {
                ulong h3 = unchecked(shift3 + table[b3]);
                if ((h3 & req2) == 0 && (forb2 == 0 || (h3 & forb2) != 0))
                {
                    buffer[p1 + 1] = (byte)b1;
                    buffer[p1 + 2] = (byte)b2;
                    buffer[p1 + 3] = (byte)b3;
                    return true;
                }
            }
        }

        return false;
    }

    private static void ForceCandidateAt(
        Span<byte> chunk,
        int position,
        int minSafeModifyOffset,
        ulong requiredZeroMask,
        ulong forbiddenZeroMask,
        FastCdcProfile profile,
        ref XorShift64 rng)
    {
        int window = Math.Min(4, position - minSafeModifyOffset + 1);
        if (window < 3)
        {
            throw new ArgumentException(
                $"Need at least 3 modifiable bytes before position {position} (minSafeModifyOffset={minSafeModifyOffset}).",
                nameof(minSafeModifyOffset));
        }

        int modifyStart = position - window + 1;
        SuppressCuts(chunk, minSafeModifyOffset, modifyStart, profile);

        ulong baseHash = modifyStart > profile.Minimum
            ? ComputeZeroStartedHash(chunk, modifyStart - 1, profile)
            : 0UL;

        ReadOnlySpan<ulong> table = FastCdcGearTable.Values;
        const int maxAttempts = 2_000_000;

        if (window == 4)
        {
            ulong m0 = MaskForOffset(modifyStart, profile);
            ulong m1 = MaskForOffset(modifyStart + 1, profile);
            ulong m2 = MaskForOffset(modifyStart + 2, profile);

            for (int attempt = 0; attempt < maxAttempts; attempt++)
            {
                int b0 = rng.NextInt(256);
                ulong h0 = unchecked((baseHash << 1) + table[b0]);
                if ((h0 & m0) == 0)
                {
                    continue;
                }

                int b1 = rng.NextInt(256);
                ulong h1 = unchecked((h0 << 1) + table[b1]);
                if ((h1 & m1) == 0)
                {
                    continue;
                }

                int b2 = rng.NextInt(256);
                ulong h2 = unchecked((h1 << 1) + table[b2]);
                if ((h2 & m2) == 0)
                {
                    continue;
                }

                ulong h3Shift = h2 << 1;
                int offset = rng.NextInt(256);
                for (int i = 0; i < 256; i++)
                {
                    int b3 = (offset + i) & 0xFF;
                    ulong h3 = unchecked(h3Shift + table[b3]);
                    if ((h3 & requiredZeroMask) == 0 && (forbiddenZeroMask == 0 || (h3 & forbiddenZeroMask) != 0))
                    {
                        chunk[modifyStart] = (byte)b0;
                        chunk[modifyStart + 1] = (byte)b1;
                        chunk[modifyStart + 2] = (byte)b2;
                        chunk[position] = (byte)b3;
                        return;
                    }
                }
            }
        }
        else
        {
            // window == 3
            ulong m0 = MaskForOffset(modifyStart, profile);
            ulong m1 = MaskForOffset(modifyStart + 1, profile);

            for (int attempt = 0; attempt < maxAttempts; attempt++)
            {
                int b0 = rng.NextInt(256);
                ulong h0 = unchecked((baseHash << 1) + table[b0]);
                if ((h0 & m0) == 0)
                {
                    continue;
                }

                int b1 = rng.NextInt(256);
                ulong h1 = unchecked((h0 << 1) + table[b1]);
                if ((h1 & m1) == 0)
                {
                    continue;
                }

                ulong h2Shift = h1 << 1;
                int offset = rng.NextInt(256);
                for (int i = 0; i < 256; i++)
                {
                    int b2 = (offset + i) & 0xFF;
                    ulong h2 = unchecked(h2Shift + table[b2]);
                    if ((h2 & requiredZeroMask) == 0 && (forbiddenZeroMask == 0 || (h2 & forbiddenZeroMask) != 0))
                    {
                        chunk[modifyStart] = (byte)b0;
                        chunk[modifyStart + 1] = (byte)b1;
                        chunk[position] = (byte)b2;
                        return;
                    }
                }
            }
        }

        throw new InvalidOperationException(
            $"Unable to synthesize Gear candidate at position {position} (required=0x{requiredZeroMask:x16}, forbidden=0x{forbiddenZeroMask:x16}) within {maxAttempts} attempts.");
    }
}
