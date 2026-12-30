using ChunkShift.Primitives;

namespace ChunkShift.Repository.LocalityLab;

/// <summary>
/// Sparse multi-location index aligned with GlobalIndex v1 (#145) design
/// without freezing persisted wire bytes:
/// - Primary table stores exactly one primary PhysicalLocation per logical ChunkObjectKey
///   plus an integer head index (-1 when single-location).
/// - Zero per-entry heap List/object allocation for single-location chunks.
/// - Sparse side table stores alternate locations as flat value-type linked nodes.
/// - Physical location order is explicitly NOT a semantic priority.
/// </summary>
internal sealed class SparseLocationIndex
{
    /// <summary>
    /// Compact fixed-width logical representation size for GlobalIndex v1 byte accounting:
    /// 32B ChunkId + 2B Suite + 4B PackOrdinal + 4B FrameOrdinal + 8B PhysicalOffset
    /// + 4B StoredLength + 2B Encoding + 2B Flags + 4B AlternateHead = 62 B (64 B aligned).
    /// </summary>
    internal const int CompactPrimaryRecordBytes = 64;

    /// <summary>
    /// Compact fixed-width alternate side-table node size:
    /// 4B PackOrdinal + 4B FrameOrdinal + 8B PhysicalOffset + 4B StoredLength
    /// + 2B Encoding + 2B Flags + 4B NextAlternate + 4B Reserved = 32 B aligned.
    /// </summary>
    internal const int CompactAlternateRecordBytes = 32;

    private readonly Dictionary<ChunkObjectKey, int> _keyToPrimarySlot = new();
    private PrimarySlot[] _primaries = new PrimarySlot[256];
    private int _primaryCount;

    private AlternateNode[] _alternates = new AlternateNode[64];
    private int _alternateCount;

    private struct PrimarySlot
    {
        internal ChunkObjectKey Key;
        internal PhysicalLocation Primary;
        internal bool PrimaryActive;
        internal int AlternateHead;
    }

    private struct AlternateNode
    {
        internal PhysicalLocation Location;
        internal bool Active;
        internal int Next;
    }

    internal int UniqueLogicalChunkCount => _primaryCount;

    internal int ActiveUniqueLogicalChunkCount
    {
        get
        {
            int count = 0;
            for (int i = 0; i < _primaryCount; i++)
            {
                if (HasAnyActiveLocation(i))
                {
                    count++;
                }
            }

            return count;
        }
    }

    internal bool ContainsKey(ChunkObjectKey key) =>
        _keyToPrimarySlot.TryGetValue(key, out int slot) && HasAnyActiveLocation(slot);

    internal bool TryGetPrimary(ChunkObjectKey key, out PhysicalLocation location)
    {
        if (_keyToPrimarySlot.TryGetValue(key, out int slot) && _primaries[slot].PrimaryActive)
        {
            location = _primaries[slot].Primary;
            return true;
        }

        location = default;
        return false;
    }

    internal int CountActiveLocations(ChunkObjectKey key)
    {
        if (!_keyToPrimarySlot.TryGetValue(key, out int slot))
        {
            return 0;
        }

        int count = _primaries[slot].PrimaryActive ? 1 : 0;
        int cursor = _primaries[slot].AlternateHead;
        while (cursor >= 0)
        {
            if (_alternates[cursor].Active)
            {
                count++;
            }

            cursor = _alternates[cursor].Next;
        }

        return count;
    }

    /// <summary>
    /// Adds a verified physical location for <paramref name="key"/>.
    /// Returns true if added as an alternate copy, false if it became the primary copy
    /// or was already recorded at the identical (PackOrdinal, FrameOrdinal).
    /// </summary>
    internal bool AddLocation(ChunkObjectKey key, PhysicalLocation location)
    {
        if (!_keyToPrimarySlot.TryGetValue(key, out int slot))
        {
            if (_primaryCount == _primaries.Length)
            {
                Array.Resize(ref _primaries, checked(_primaries.Length * 2));
            }

            slot = _primaryCount++;
            _primaries[slot] = new PrimarySlot
            {
                Key = key,
                Primary = location,
                PrimaryActive = true,
                AlternateHead = -1,
            };
            _keyToPrimarySlot.Add(key, slot);
            return false;
        }

        ref PrimarySlot entry = ref _primaries[slot];
        if (!entry.PrimaryActive)
        {
            entry.Primary = location;
            entry.PrimaryActive = true;
            return false;
        }

        if (SamePhysicalSlot(entry.Primary, location))
        {
            return false;
        }

        int cursor = entry.AlternateHead;
        while (cursor >= 0)
        {
            if (_alternates[cursor].Active && SamePhysicalSlot(_alternates[cursor].Location, location))
            {
                return false;
            }

            cursor = _alternates[cursor].Next;
        }

        if (_alternateCount == _alternates.Length)
        {
            Array.Resize(ref _alternates, checked(_alternates.Length * 2));
        }

        int nodeIndex = _alternateCount++;
        _alternates[nodeIndex] = new AlternateNode
        {
            Location = location,
            Active = true,
            Next = entry.AlternateHead,
        };
        entry.AlternateHead = nodeIndex;
        return true;
    }

    /// <summary>
    /// Appends all active locations for <paramref name="key"/> into <paramref name="destination"/>
    /// without allocating a per-key list on the index.
    /// </summary>
    internal int CopyActiveLocations(ChunkObjectKey key, List<PhysicalLocation> destination)
    {
        ArgumentNullException.ThrowIfNull(destination);
        if (!_keyToPrimarySlot.TryGetValue(key, out int slot))
        {
            return 0;
        }

        int added = 0;
        if (_primaries[slot].PrimaryActive)
        {
            destination.Add(_primaries[slot].Primary);
            added++;
        }

        int cursor = _primaries[slot].AlternateHead;
        while (cursor >= 0)
        {
            if (_alternates[cursor].Active)
            {
                destination.Add(_alternates[cursor].Location);
                added++;
            }

            cursor = _alternates[cursor].Next;
        }

        return added;
    }

    internal bool TryPromoteLocationToPrimary(ChunkObjectKey key, int packOrdinal, int frameOrdinal)
    {
        if (!_keyToPrimarySlot.TryGetValue(key, out int slot))
        {
            return false;
        }

        ref PrimarySlot entry = ref _primaries[slot];
        if (entry.PrimaryActive &&
            entry.Primary.PackOrdinal == packOrdinal &&
            entry.Primary.FrameOrdinal == frameOrdinal)
        {
            return true;
        }

        int cursor = entry.AlternateHead;
        while (cursor >= 0)
        {
            if (_alternates[cursor].Active &&
                _alternates[cursor].Location.PackOrdinal == packOrdinal &&
                _alternates[cursor].Location.FrameOrdinal == frameOrdinal)
            {
                PhysicalLocation oldPrimary = entry.Primary;
                bool hadActivePrimary = entry.PrimaryActive;
                entry.Primary = _alternates[cursor].Location;
                entry.PrimaryActive = true;
                if (hadActivePrimary)
                {
                    _alternates[cursor].Location = oldPrimary;
                    _alternates[cursor].Active = true;
                }
                else
                {
                    _alternates[cursor].Active = false;
                }

                return true;
            }

            cursor = _alternates[cursor].Next;
        }

        return false;
    }

    /// <summary>
    /// Removes a specific physical location. If <paramref name="allowDeletingLastActive"/> is false
    /// (the safe GC default), refuses to remove the final active location for a logical key.
    /// </summary>
    internal bool TryDeactivateLocation(
        ChunkObjectKey key,
        int packOrdinal,
        int frameOrdinal,
        bool allowDeletingLastActive = false)
    {
        if (!_keyToPrimarySlot.TryGetValue(key, out int slot))
        {
            return false;
        }

        int activeCount = CountActiveLocations(key);
        if (!allowDeletingLastActive && activeCount <= 1)
        {
            return false;
        }

        ref PrimarySlot entry = ref _primaries[slot];
        if (entry.PrimaryActive &&
            entry.Primary.PackOrdinal == packOrdinal &&
            entry.Primary.FrameOrdinal == frameOrdinal)
        {
            // Promote the first active alternate into the primary slot to keep
            // primary lookup O(1) without changing ChunkObjectKey identity.
            int cursor = entry.AlternateHead;
            while (cursor >= 0)
            {
                if (_alternates[cursor].Active)
                {
                    entry.Primary = _alternates[cursor].Location;
                    _alternates[cursor].Active = false;
                    return true;
                }

                cursor = _alternates[cursor].Next;
            }

            entry.PrimaryActive = false;
            return true;
        }

        int altCursor = entry.AlternateHead;
        while (altCursor >= 0)
        {
            if (_alternates[altCursor].Active &&
                _alternates[altCursor].Location.PackOrdinal == packOrdinal &&
                _alternates[altCursor].Location.FrameOrdinal == frameOrdinal)
            {
                _alternates[altCursor].Active = false;
                return true;
            }

            altCursor = _alternates[altCursor].Next;
        }

        return false;
    }

    /// <summary>
    /// Retires all locations belonging to <paramref name="packOrdinal"/> across the index.
    /// If <paramref name="reachableKeys"/> is provided and <paramref name="allowUnsafeLastCopyDeletion"/>
    /// is false, preflights that no reachable key would drop to zero active locations.
    /// </summary>
    internal bool TryRetirePack(
        int packOrdinal,
        IReadOnlySet<ChunkObjectKey>? reachableKeys,
        out int deactivatedLocations,
        bool allowUnsafeLastCopyDeletion = false)
    {
        deactivatedLocations = 0;

        if (!allowUnsafeLastCopyDeletion && reachableKeys is not null)
        {
            for (int i = 0; i < _primaryCount; i++)
            {
                ChunkObjectKey key = _primaries[i].Key;
                if (!reachableKeys.Contains(key))
                {
                    continue;
                }

                int surviving = CountActiveLocationsOutsidePack(i, packOrdinal);
                if (surviving == 0)
                {
                    return false;
                }
            }
        }

        for (int i = 0; i < _primaryCount; i++)
        {
            ref PrimarySlot entry = ref _primaries[i];
            int cursor = entry.AlternateHead;
            while (cursor >= 0)
            {
                if (_alternates[cursor].Active && _alternates[cursor].Location.PackOrdinal == packOrdinal)
                {
                    _alternates[cursor].Active = false;
                    deactivatedLocations++;
                }

                cursor = _alternates[cursor].Next;
            }

            if (entry.PrimaryActive && entry.Primary.PackOrdinal == packOrdinal)
            {
                deactivatedLocations++;
                bool promoted = false;
                int promoteCursor = entry.AlternateHead;
                while (promoteCursor >= 0)
                {
                    if (_alternates[promoteCursor].Active)
                    {
                        entry.Primary = _alternates[promoteCursor].Location;
                        _alternates[promoteCursor].Active = false;
                        promoted = true;
                        break;
                    }

                    promoteCursor = _alternates[promoteCursor].Next;
                }

                if (!promoted)
                {
                    entry.PrimaryActive = false;
                }
            }
        }

        return true;
    }

    /// <summary>
    /// Reorders primary vs alternate placement deterministically with <paramref name="seed"/>
    /// to test that physical location ordering is not semantic priority.
    /// </summary>
    internal SparseLocationIndex CreateShuffledOrderClone(int seed)
    {
        var clone = new SparseLocationIndex();
        var rng = new Random(seed);
        var scratch = new List<PhysicalLocation>(4);
        for (int i = 0; i < _primaryCount; i++)
        {
            scratch.Clear();
            ChunkObjectKey key = _primaries[i].Key;
            CopyActiveLocations(key, scratch);
            if (scratch.Count == 0)
            {
                continue;
            }

            // Fisher-Yates shuffle.
            for (int j = scratch.Count - 1; j > 0; j--)
            {
                int k = rng.Next(j + 1);
                (scratch[j], scratch[k]) = (scratch[k], scratch[j]);
            }

            foreach (PhysicalLocation loc in scratch)
            {
                clone.AddLocation(key, loc);
            }
        }

        return clone;
    }

    /// <summary>
    /// Builds a fresh SparseLocationIndex strictly from a verified P0
    /// <see cref="RebuiltPhysicalIndex"/>, proving zero reliance on mutable access state.
    /// </summary>
    internal static SparseLocationIndex BuildFromRebuiltIndex(
        RebuiltPhysicalIndex rebuilt,
        IReadOnlyDictionary<RawPackId, int> packOrdinals)
    {
        ArgumentNullException.ThrowIfNull(rebuilt);
        ArgumentNullException.ThrowIfNull(packOrdinals);

        var index = new SparseLocationIndex();
        foreach (RebuiltPhysicalLocation loc in rebuilt.GetLocations())
        {
            if (!packOrdinals.TryGetValue(loc.PackId, out int packOrdinal))
            {
                throw new InvalidDataException("Rebuilt pack id missing from ordinal table.");
            }

            index.AddLocation(
                loc.Key,
                new PhysicalLocation(
                    PackOrdinal: packOrdinal,
                    FrameOrdinal: loc.FrameOrdinal,
                    PhysicalOffset: loc.PhysicalOffset,
                    RawLength: loc.RawLength,
                    StoredLength: loc.StoredLength,
                    Encoding: (PhysicalEncodingKind)loc.Encoding,
                    GroupId: -1,
                    GroupStoredLength: loc.StoredLength,
                    GroupDecodedLength: loc.RawLength,
                    DictionaryId: -1,
                    DictionaryStoredLength: 0,
                    PhysicalChecksum: loc.PhysicalChecksum));
        }

        return index;
    }

    internal IndexFootprintSnapshot ComputeFootprint()
    {
        int activeUnique = 0;
        int totalActiveCopies = 0;
        int activeAlternates = 0;
        int singleLocationCount = 0;
        int twoLocationCount = 0;
        int threePlusLocationCount = 0;
        int maxCopiesPerChunk = 0;
        long uniqueLogicalBytes = 0;
        long totalPhysicalChunkBytes = 0;

        for (int i = 0; i < _primaryCount; i++)
        {
            int copies = 0;
            long rawLen = 0;
            if (_primaries[i].PrimaryActive)
            {
                copies++;
                rawLen = _primaries[i].Primary.RawLength;
                totalPhysicalChunkBytes += _primaries[i].Primary.StoredLength;
            }

            int cursor = _primaries[i].AlternateHead;
            while (cursor >= 0)
            {
                if (_alternates[cursor].Active)
                {
                    copies++;
                    rawLen = _alternates[cursor].Location.RawLength;
                    totalPhysicalChunkBytes += _alternates[cursor].Location.StoredLength;
                }

                cursor = _alternates[cursor].Next;
            }

            if (copies == 0)
            {
                continue;
            }

            activeUnique++;
            uniqueLogicalBytes += rawLen;
            totalActiveCopies += copies;
            activeAlternates += copies - 1;
            if (copies > maxCopiesPerChunk)
            {
                maxCopiesPerChunk = copies;
            }

            if (copies == 1)
            {
                singleLocationCount++;
            }
            else if (copies == 2)
            {
                twoLocationCount++;
            }
            else
            {
                threePlusLocationCount++;
            }
        }

        long primaryBytes = (long)activeUnique * CompactPrimaryRecordBytes;
        long alternateBytes = (long)activeAlternates * CompactAlternateRecordBytes;
        double altOverheadPct = primaryBytes > 0 ? (double)alternateBytes / primaryBytes * 100.0 : 0.0;

        return new IndexFootprintSnapshot(
            ActiveUniqueLogicalChunks: activeUnique,
            ActivePhysicalCopies: totalActiveCopies,
            ActiveAlternateCopies: activeAlternates,
            SingleLocationChunks: singleLocationCount,
            TwoLocationChunks: twoLocationCount,
            ThreePlusLocationChunks: threePlusLocationCount,
            MaxCopiesPerChunk: maxCopiesPerChunk,
            PrimaryIndexBytes: primaryBytes,
            AlternateIndexBytes: alternateBytes,
            AlternateIndexOverheadPct: altOverheadPct,
            UniqueLogicalBytes: uniqueLogicalBytes,
            TotalActiveStoredChunkBytes: totalPhysicalChunkBytes);
    }

    internal IEnumerable<ChunkObjectKey> EnumerateActiveKeys()
    {
        for (int i = 0; i < _primaryCount; i++)
        {
            if (HasAnyActiveLocation(i))
            {
                yield return _primaries[i].Key;
            }
        }
    }

    private bool HasAnyActiveLocation(int slot)
    {
        if (_primaries[slot].PrimaryActive)
        {
            return true;
        }

        int cursor = _primaries[slot].AlternateHead;
        while (cursor >= 0)
        {
            if (_alternates[cursor].Active)
            {
                return true;
            }

            cursor = _alternates[cursor].Next;
        }

        return false;
    }

    private int CountActiveLocationsOutsidePack(int slot, int excludedPackOrdinal)
    {
        int count = 0;
        if (_primaries[slot].PrimaryActive && _primaries[slot].Primary.PackOrdinal != excludedPackOrdinal)
        {
            count++;
        }

        int cursor = _primaries[slot].AlternateHead;
        while (cursor >= 0)
        {
            if (_alternates[cursor].Active && _alternates[cursor].Location.PackOrdinal != excludedPackOrdinal)
            {
                count++;
            }

            cursor = _alternates[cursor].Next;
        }

        return count;
    }

    private static bool SamePhysicalSlot(PhysicalLocation a, PhysicalLocation b) =>
        a.PackOrdinal == b.PackOrdinal && a.FrameOrdinal == b.FrameOrdinal;
}

internal sealed record IndexFootprintSnapshot(
    int ActiveUniqueLogicalChunks,
    int ActivePhysicalCopies,
    int ActiveAlternateCopies,
    int SingleLocationChunks,
    int TwoLocationChunks,
    int ThreePlusLocationChunks,
    int MaxCopiesPerChunk,
    long PrimaryIndexBytes,
    long AlternateIndexBytes,
    double AlternateIndexOverheadPct,
    long UniqueLogicalBytes,
    long TotalActiveStoredChunkBytes);
