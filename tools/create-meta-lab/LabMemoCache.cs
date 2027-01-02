using System.Buffers.Binary;
using System.Collections.Concurrent;
using System.Text;
using Blake3;
using ChunkShift.Primitives;

namespace ChunkShift.CreateMetaLab;

/// <summary>
/// Keyed, BLAKE3-verified in-session memoization store for multi-base CI fan-out
/// (<c>B1..Bk -&gt; T</c>). Every entry binds <c>TargetChunkId</c>, exact ordered
/// <c>BaseDictChunkIds</c> (empty for plain frames), <c>PolicyFingerprint</c>,
/// and <c>BackendVersion</c>, and verifies the stored entry digest + CSP v1
/// envelope before reuse; any corruption or key mismatch falls back cleanly to
/// recomputation.
/// </summary>
internal sealed class LabMemoCache
{
    internal const string DefaultPolicyFingerprint = "csp-v1:L19:K4:C8:R262144:Prefix:H20C20";

    private readonly ConcurrentDictionary<Hash256, CachedFrameEntry> _plainFrames = new();
    private readonly ConcurrentDictionary<Hash256, CachedFrameEntry> _dictFrames = new();

    private long _plainHits;
    private long _plainMisses;
    private long _dictHits;
    private long _dictMisses;
    private long _corruptFallbacks;
    private long _metadataKeyBytes;
    private long _framePayloadBytes;

    internal LabMemoCache(string policyFingerprint, string backendVersion)
    {
        PolicyFingerprint = policyFingerprint;
        BackendVersion = backendVersion;
    }

    internal string PolicyFingerprint { get; }

    internal string BackendVersion { get; }

    internal long PlainHits => Volatile.Read(ref _plainHits);

    internal long PlainMisses => Volatile.Read(ref _plainMisses);

    internal long DictHits => Volatile.Read(ref _dictHits);

    internal long DictMisses => Volatile.Read(ref _dictMisses);

    internal long CorruptFallbacks => Volatile.Read(ref _corruptFallbacks);

    internal int PlainEntryCount => _plainFrames.Count;

    internal int DictEntryCount => _dictFrames.Count;

    internal long MetadataOnlyBytes => Volatile.Read(ref _metadataKeyBytes);

    internal long TotalCacheBytes => Volatile.Read(ref _metadataKeyBytes) + Volatile.Read(ref _framePayloadBytes);

    internal Hash256 ComputePlainKey(ChunkId targetChunkId, string? overridePolicy = null, string? overrideBackend = null)
    {
        using var hasher = Hasher.New();
        hasher.Update("cs-meta-v1:plain\0"u8);
        UpdateString(hasher, overridePolicy ?? PolicyFingerprint);
        UpdateString(hasher, overrideBackend ?? BackendVersion);
        Span<byte> idBytes = stackalloc byte[32];
        targetChunkId.Value.CopyTo(idBytes);
        hasher.Update(idBytes);
        return FinalizeHash(hasher);
    }

    internal Hash256 ComputeDictKey(
        ChunkId targetChunkId,
        ReadOnlySpan<ChunkId> baseDictIds,
        string? overridePolicy = null,
        string? overrideBackend = null)
    {
        using var hasher = Hasher.New();
        hasher.Update("cs-meta-v1:dict\0"u8);
        UpdateString(hasher, overridePolicy ?? PolicyFingerprint);
        UpdateString(hasher, overrideBackend ?? BackendVersion);
        Span<byte> idBytes = stackalloc byte[32];
        targetChunkId.Value.CopyTo(idBytes);
        hasher.Update(idBytes);

        Span<byte> countBytes = stackalloc byte[4];
        BinaryPrimitives.WriteInt32LittleEndian(countBytes, baseDictIds.Length);
        hasher.Update(countBytes);

        for (int i = 0; i < baseDictIds.Length; i++)
        {
            baseDictIds[i].Value.CopyTo(idBytes);
            hasher.Update(idBytes);
        }

        return FinalizeHash(hasher);
    }

    internal bool TryGetPlain(ChunkId targetChunkId, int expectedChunkLength, out byte[] frame)
    {
        Hash256 key = ComputePlainKey(targetChunkId);
        if (_plainFrames.TryGetValue(key, out CachedFrameEntry? entry))
        {
            if (VerifyEntry(key, entry, expectedChunkLength))
            {
                _ = Interlocked.Increment(ref _plainHits);
                frame = entry.FrameBytes;
                return true;
            }

            _ = Interlocked.Increment(ref _corruptFallbacks);
        }

        _ = Interlocked.Increment(ref _plainMisses);
        frame = [];
        return false;
    }

    internal void PutPlain(ChunkId targetChunkId, ReadOnlySpan<byte> frameBytes)
    {
        Hash256 key = ComputePlainKey(targetChunkId);
        byte[] copy = frameBytes.ToArray();
        Hash256 digest = ComputeEntryDigest(key, copy);
        var entry = new CachedFrameEntry(copy, digest);
        if (_plainFrames.TryAdd(key, entry))
        {
            // Key (32 B) + Digest (32 B) + Length (4 B) = 68 B metadata per entry
            _ = Interlocked.Add(ref _metadataKeyBytes, 68);
            _ = Interlocked.Add(ref _framePayloadBytes, copy.Length);
        }
    }

    internal bool TryGetDict(
        ChunkId targetChunkId,
        ReadOnlySpan<ChunkId> baseDictIds,
        int expectedChunkLength,
        out byte[] frame)
    {
        Hash256 key = ComputeDictKey(targetChunkId, baseDictIds);
        if (_dictFrames.TryGetValue(key, out CachedFrameEntry? entry))
        {
            if (VerifyEntry(key, entry, expectedChunkLength))
            {
                _ = Interlocked.Increment(ref _dictHits);
                frame = entry.FrameBytes;
                return true;
            }

            _ = Interlocked.Increment(ref _corruptFallbacks);
        }

        _ = Interlocked.Increment(ref _dictMisses);
        frame = [];
        return false;
    }

    internal void PutDict(
        ChunkId targetChunkId,
        ReadOnlySpan<ChunkId> baseDictIds,
        ReadOnlySpan<byte> frameBytes)
    {
        Hash256 key = ComputeDictKey(targetChunkId, baseDictIds);
        byte[] copy = frameBytes.ToArray();
        Hash256 digest = ComputeEntryDigest(key, copy);
        var entry = new CachedFrameEntry(copy, digest);
        if (_dictFrames.TryAdd(key, entry))
        {
            _ = Interlocked.Add(ref _metadataKeyBytes, 68);
            _ = Interlocked.Add(ref _framePayloadBytes, copy.Length);
        }
    }

    internal void ResetStats()
    {
        Interlocked.Exchange(ref _plainHits, 0);
        Interlocked.Exchange(ref _plainMisses, 0);
        Interlocked.Exchange(ref _dictHits, 0);
        Interlocked.Exchange(ref _dictMisses, 0);
        Interlocked.Exchange(ref _corruptFallbacks, 0);
    }

    internal LabMemoCache CloneWithPolicy(string newPolicyFingerprint, string newBackendVersion)
    {
        var copy = new LabMemoCache(newPolicyFingerprint, newBackendVersion);
        foreach (KeyValuePair<Hash256, CachedFrameEntry> kv in _plainFrames)
        {
            _ = copy._plainFrames.TryAdd(kv.Key, new CachedFrameEntry((byte[])kv.Value.FrameBytes.Clone(), kv.Value.EntryDigest));
        }

        foreach (KeyValuePair<Hash256, CachedFrameEntry> kv in _dictFrames)
        {
            _ = copy._dictFrames.TryAdd(kv.Key, new CachedFrameEntry((byte[])kv.Value.FrameBytes.Clone(), kv.Value.EntryDigest));
        }

        return copy;
    }

    internal int CorruptAllFramesInPlace()
    {
        int count = 0;
        foreach (CachedFrameEntry entry in _dictFrames.Values)
        {
            if (entry.FrameBytes.Length > 0)
            {
                entry.FrameBytes[^1] ^= 0x01;
                count++;
            }
        }

        foreach (CachedFrameEntry entry in _plainFrames.Values)
        {
            if (entry.FrameBytes.Length > 0)
            {
                entry.FrameBytes[^1] ^= 0x01;
                count++;
            }
        }

        return count;
    }

    internal int CorruptAllDigestsInPlace()
    {
        int count = 0;
        Span<byte> buf = stackalloc byte[32];
        foreach (KeyValuePair<Hash256, CachedFrameEntry> kv in _dictFrames)
        {
            kv.Value.EntryDigest.CopyTo(buf);
            buf[0] ^= 0xFF;
            _dictFrames[kv.Key] = new CachedFrameEntry(kv.Value.FrameBytes, Hash256.FromBytes(buf));
            count++;
        }

        foreach (KeyValuePair<Hash256, CachedFrameEntry> kv in _plainFrames)
        {
            kv.Value.EntryDigest.CopyTo(buf);
            buf[0] ^= 0xFF;
            _plainFrames[kv.Key] = new CachedFrameEntry(kv.Value.FrameBytes, Hash256.FromBytes(buf));
            count++;
        }

        return count;
    }

    internal int MutateAllKeysInPlace()
    {
        var mutatedDict = new List<(Hash256 NewKey, CachedFrameEntry Entry)>();
        Span<byte> buf = stackalloc byte[32];
        foreach (KeyValuePair<Hash256, CachedFrameEntry> kv in _dictFrames)
        {
            kv.Key.CopyTo(buf);
            buf[0] ^= 0xAA;
            mutatedDict.Add((Hash256.FromBytes(buf), kv.Value));
        }

        _dictFrames.Clear();
        foreach ((Hash256 newKey, CachedFrameEntry entry) in mutatedDict)
        {
            _ = _dictFrames.TryAdd(newKey, entry);
        }

        return mutatedDict.Count;
    }

    private static bool VerifyEntry(Hash256 key, CachedFrameEntry entry, int expectedChunkLength)
    {
        if (ComputeEntryDigest(key, entry.FrameBytes) != entry.EntryDigest)
        {
            return false;
        }

        try
        {
            LabZstdEnvelope.Validate(entry.FrameBytes, expectedChunkLength);
            return true;
        }
        catch (InvalidDataException)
        {
            return false;
        }
    }

    private static Hash256 ComputeEntryDigest(Hash256 key, ReadOnlySpan<byte> frameBytes)
    {
        using var hasher = Hasher.New();
        Span<byte> keyBytes = stackalloc byte[32];
        key.CopyTo(keyBytes);
        hasher.Update("cs-meta-v1:entry\0"u8);
        hasher.Update(keyBytes);
        hasher.Update(frameBytes);
        return FinalizeHash(hasher);
    }

    private static void UpdateString(Hasher hasher, string value)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(value);
        Span<byte> len = stackalloc byte[4];
        BinaryPrimitives.WriteInt32LittleEndian(len, bytes.Length);
        hasher.Update(len);
        hasher.Update(bytes);
    }

    private static Hash256 FinalizeHash(Hasher hasher)
    {
        Span<byte> digest = stackalloc byte[32];
        hasher.Finalize(digest);
        return Hash256.FromBytes(digest);
    }

    private sealed class CachedFrameEntry(byte[] frameBytes, Hash256 entryDigest)
    {
        internal byte[] FrameBytes { get; } = frameBytes;

        internal Hash256 EntryDigest { get; } = entryDigest;
    }
}
