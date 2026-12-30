using System.Security.Cryptography;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.LocalityLab;

internal sealed record GcInvariantCheckResult(
    string CaseName,
    bool Passed,
    bool IsNegativeMutationControl,
    int ReachableKeysChecked,
    int SurvivingActivePacks,
    int RetiredPacks,
    int TotalActiveLocations,
    string Detail);

internal sealed record GcInvariantSuiteReport(
    int TotalCases,
    int PositiveCasesPassed,
    int NegativeControlsCaught,
    bool AllPassed,
    GcInvariantCheckResult[] Cases);

/// <summary>
/// Executable GC / repack reachability invariant model and fault/mutation test suite (#146):
/// Proves:
/// G1: GC never deletes the last valid active location of any reachable ChunkObjectKey.
/// G2: Alternate copies are independently collectable when another verified location exists.
/// G3: Repack can collapse useless alternates or promote/move primary designation without changing ChunkObjectKey.
/// G4: Deleting disposable access/hotness evidence causes zero correctness loss.
/// G5: Corrupting one physical copy fails verification and fails over to a verified alternate;
///     corrupting ALL copies fails closed (never returning unverified bytes).
/// Negative controls inject broken GC/verification mutations and assert the invariant checker catches them.
/// </summary>
internal sealed class GcReachabilityModel
{
    private readonly Dictionary<string, LogicalVersionManifest> _roots = new(StringComparer.Ordinal);
    private readonly Dictionary<(int PackOrdinal, int FrameOrdinal), byte[]> _physicalFrames = new();
    private readonly Dictionary<(int PackOrdinal, int FrameOrdinal), uint> _physicalChecksums = new();
    private readonly HashSet<int> _activePacks = new();
    private readonly HashSet<int> _retiredPacks = new();
    private readonly Dictionary<ChunkObjectKey, int> _disposableAccessCounts = new();
    private int _nextPackOrdinal;

    internal SparseLocationIndex Index { get; } = new();

    internal void RegisterRoot(string rootId, LogicalVersionManifest manifest)
    {
        _roots[rootId] = manifest;
    }

    internal void UnregisterRoot(string rootId)
    {
        _roots.Remove(rootId);
    }

    internal int WritePack(IEnumerable<(ChunkObjectKey Key, byte[] Payload)> frames)
    {
        int packOrdinal = _nextPackOrdinal++;
        _activePacks.Add(packOrdinal);
        long offset = RawPackLayout.HeaderBytes;
        int frameOrdinal = 0;

        foreach ((ChunkObjectKey key, byte[] payload) in frames)
        {
            uint crc = ~RawPackCrc32C.Append(uint.MaxValue, payload);
            byte[] copy = (byte[])payload.Clone();
            _physicalFrames[(packOrdinal, frameOrdinal)] = copy;
            _physicalChecksums[(packOrdinal, frameOrdinal)] = crc;
            Index.AddLocation(
                key,
                new PhysicalLocation(
                    PackOrdinal: packOrdinal,
                    FrameOrdinal: frameOrdinal,
                    PhysicalOffset: offset,
                    RawLength: copy.Length,
                    StoredLength: copy.Length,
                    Encoding: PhysicalEncodingKind.Raw,
                    GroupId: -1,
                    GroupStoredLength: copy.Length,
                    GroupDecodedLength: copy.Length,
                    DictionaryId: -1,
                    DictionaryStoredLength: 0,
                    PhysicalChecksum: crc));
            offset += copy.Length;
            frameOrdinal++;
        }

        return packOrdinal;
    }

    internal void RecordAccess(ChunkObjectKey key)
    {
        _disposableAccessCounts[key] = _disposableAccessCounts.GetValueOrDefault(key) + 1;
    }

    internal void WipeDisposableAccessEvidence()
    {
        _disposableAccessCounts.Clear();
    }

    internal HashSet<ChunkObjectKey> ComputeReachableKeys()
    {
        var reachable = new HashSet<ChunkObjectKey>();
        foreach (LogicalVersionManifest root in _roots.Values)
        {
            foreach (ManifestEntry entry in root.Entries)
            {
                reachable.Add(entry.Key);
            }
        }

        return reachable;
    }

    internal bool PromoteAlternateToPrimary(ChunkObjectKey key, int packOrdinal, int frameOrdinal) =>
        Index.TryPromoteLocationToPrimary(key, packOrdinal, frameOrdinal);

    internal int CollapseRedundantAlternatesOutsidePack(int preferredPackOrdinal)
    {
        HashSet<ChunkObjectKey> reachable = ComputeReachableKeys();
        int collapsed = 0;
        var scratch = new List<PhysicalLocation>(4);
        foreach (ChunkObjectKey key in reachable)
        {
            scratch.Clear();
            Index.CopyActiveLocations(key, scratch);
            if (scratch.Count <= 1)
            {
                continue;
            }

            bool hasPreferred = scratch.Any(l => l.PackOrdinal == preferredPackOrdinal);
            if (!hasPreferred)
            {
                continue;
            }

            foreach (PhysicalLocation loc in scratch)
            {
                if (loc.PackOrdinal != preferredPackOrdinal)
                {
                    if (Index.TryDeactivateLocation(key, loc.PackOrdinal, loc.FrameOrdinal, allowDeletingLastActive: false))
                    {
                        collapsed++;
                    }
                }
            }
        }

        return collapsed;
    }

    internal bool TryRetirePack(int packOrdinal, bool faultInjectAllowLastCopyDeletion = false)
    {
        if (!_activePacks.Contains(packOrdinal))
        {
            return false;
        }

        HashSet<ChunkObjectKey> reachable = ComputeReachableKeys();
        bool ok = Index.TryRetirePack(packOrdinal, reachable, out _, allowUnsafeLastCopyDeletion: faultInjectAllowLastCopyDeletion);
        if (!ok)
        {
            return false;
        }

        _activePacks.Remove(packOrdinal);
        _retiredPacks.Add(packOrdinal);
        return true;
    }

    internal void CorruptPhysicalFrame(int packOrdinal, int frameOrdinal)
    {
        byte[] data = _physicalFrames[(packOrdinal, frameOrdinal)];
        if (data.Length > 0)
        {
            data[data.Length / 2] ^= 0xFF;
        }
    }

    internal (bool Ok, string FailureReason) VerifyReachabilityAndReconstructAllRoots(bool faultInjectSkipChunkIdVerify = false)
    {
        HashSet<ChunkObjectKey> reachable = ComputeReachableKeys();
        foreach (ChunkObjectKey key in reachable)
        {
            if (Index.CountActiveLocations(key) < 1)
            {
                return (false, $"Invariant G1 violated: reachable key {key.ChunkId} has 0 active locations.");
            }
        }

        var scratch = new List<PhysicalLocation>(4);
        foreach (KeyValuePair<string, LogicalVersionManifest> kvp in _roots)
        {
            LogicalVersionManifest manifest = kvp.Value;
            using var fileHasher = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);

            foreach (ManifestEntry entry in manifest.Entries)
            {
                scratch.Clear();
                int count = Index.CopyActiveLocations(entry.Key, scratch);
                if (count == 0)
                {
                    return (false, $"Root {kvp.Key} missing active location for {entry.Key.ChunkId}.");
                }

                byte[]? verifiedPayload = null;
                foreach (PhysicalLocation loc in scratch)
                {
                    if (!_activePacks.Contains(loc.PackOrdinal))
                    {
                        continue;
                    }

                    if (!_physicalFrames.TryGetValue((loc.PackOrdinal, loc.FrameOrdinal), out byte[]? bytes))
                    {
                        continue;
                    }

                    if (!faultInjectSkipChunkIdVerify)
                    {
                        uint observedCrc = ~RawPackCrc32C.Append(uint.MaxValue, bytes);
                        if (observedCrc != loc.PhysicalChecksum)
                        {
                            continue;
                        }

                        using var digest = new ChunkDigest(entry.Key.HashSuite);
                        digest.Append(bytes);
                        if (!digest.Finish().Value.FixedTimeEquals(entry.Key.ChunkId.Value))
                        {
                            continue;
                        }
                    }

                    verifiedPayload = bytes;
                    break;
                }

                if (verifiedPayload is null)
                {
                    return (false, $"All active locations corrupt or unreadable for {entry.Key.ChunkId} in root {kvp.Key}.");
                }

                fileHasher.AppendData(verifiedPayload);
            }

            string observedDigest = Convert.ToHexStringLower(fileHasher.GetHashAndReset());
            if (!string.Equals(observedDigest, manifest.FileDigest.ToHexLower(), StringComparison.Ordinal))
            {
                return (false, $"Root {kvp.Key} FileDigest mismatch: expected {manifest.FileDigest.ToHexLower()}, observed {observedDigest}.");
            }
        }

        return (true, "All reachable keys have >=1 verified active location and all roots reconstruct with exact FileDigest.");
    }

    internal static GcInvariantSuiteReport RunFullInvariantSuite(WorkloadSuiteData workload)
    {
        ArgumentNullException.ThrowIfNull(workload);
        var results = new List<GcInvariantCheckResult>();

        // Helper to seed model with v1..v4 + alternate repack pack for v4.
        GcReachabilityModel BuildSeededModel(out int pack0, out int pack1, out int repackPack)
        {
            var m = new GcReachabilityModel();
            var v1 = workload.Versions[0];
            var v2 = workload.Versions[1];
            var vLast = workload.Versions[^1];
            m.RegisterRoot("v1", v1);
            m.RegisterRoot("v2", v2);
            m.RegisterRoot("vLast", vLast);

            var uniqueV1 = v1.Entries.Select(e => e.Key).Distinct().ToList();
            pack0 = m.WritePack(uniqueV1.Select(k => (k, workload.ChunkPayloads[k])));

            var newInV2AndLast = v2.Entries.Concat(vLast.Entries)
                .Select(e => e.Key)
                .Distinct()
                .Where(k => !m.Index.ContainsKey(k))
                .ToList();
            pack1 = m.WritePack(newInV2AndLast.Select(k => (k, workload.ChunkPayloads[k])));

            // Repack pack holds complete contiguous copy of vLast (creating alternates for chunks shared with pack0/pack1).
            var uniqueVLast = vLast.Entries.Select(e => e.Key).Distinct().ToList();
            repackPack = m.WritePack(uniqueVLast.Select(k => (k, workload.ChunkPayloads[k])));

            foreach (ChunkObjectKey k in uniqueVLast)
            {
                m.RecordAccess(k);
            }

            return m;
        }

        // Case 1 (G1): Safe GC refuses to delete a pack holding unique reachable keys.
        {
            GcReachabilityModel m = BuildSeededModel(out int pack0, out _, out _);
            bool retired = m.TryRetirePack(pack0, faultInjectAllowLastCopyDeletion: false);
            // pack0 may contain chunks unique to v1 not in vLast; if so retired MUST be false.
            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots();
            bool expectedRefusalOrSafe = ok && (!retired || m.ComputeReachableKeys().All(k => m.Index.CountActiveLocations(k) >= 1));
            results.Add(new GcInvariantCheckResult(
                "G1-SafeGcRefusesLastCopyDeletion",
                expectedRefusalOrSafe,
                IsNegativeMutationControl: false,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                $"Retire pack0 returned {retired}; {detail}"));
        }

        // Case 2 (G2): Alternate copies in repackPack are independently collectable.
        {
            GcReachabilityModel m = BuildSeededModel(out _, out _, out int repackPack);
            bool retired = m.TryRetirePack(repackPack, faultInjectAllowLastCopyDeletion: false);
            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots();
            results.Add(new GcInvariantCheckResult(
                "G2-AlternatePackIndependentlyCollectable",
                retired && ok,
                IsNegativeMutationControl: false,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                $"Retired repackPack={retired}; {detail}"));
        }

        // Case 3 (G3): Promote alternates to primary, collapse useless old copies, retire old roots + packs without changing ChunkObjectKey.
        {
            GcReachabilityModel m = BuildSeededModel(out int pack0, out int pack1, out int repackPack);
            var vLast = workload.Versions[^1];
            var uniqueVLast = vLast.Entries.Select(e => e.Key).Distinct().ToList();
            int promoted = 0;
            var scratch = new List<PhysicalLocation>(4);
            foreach (ChunkObjectKey k in uniqueVLast)
            {
                scratch.Clear();
                m.Index.CopyActiveLocations(k, scratch);
                PhysicalLocation? inRepack = scratch.FirstOrDefault(l => l.PackOrdinal == repackPack);
                if (inRepack is { } loc && loc.PackOrdinal == repackPack)
                {
                    if (m.PromoteAlternateToPrimary(k, loc.PackOrdinal, loc.FrameOrdinal))
                    {
                        promoted++;
                    }
                }
            }

            int collapsed = m.CollapseRedundantAlternatesOutsidePack(repackPack);
            // Retire older logical roots so pack0 and pack1 become completely unreferenced by live roots.
            m.UnregisterRoot("v1");
            m.UnregisterRoot("v2");
            bool retired0 = m.TryRetirePack(pack0);
            bool retired1 = m.TryRetirePack(pack1);
            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots();
            results.Add(new GcInvariantCheckResult(
                "G3-PromotePrimaryCollapseAlternatesAndRetireOldPacks",
                promoted == uniqueVLast.Count && collapsed > 0 && retired0 && retired1 && ok,
                IsNegativeMutationControl: false,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                $"Promoted={promoted}, Collapsed={collapsed}, RetiredOld=({retired0},{retired1}); {detail}"));
        }

        // Case 4 (G4): Wiping disposable access/hotness evidence causes zero correctness loss.
        {
            GcReachabilityModel m = BuildSeededModel(out _, out _, out _);
            m.WipeDisposableAccessEvidence();
            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots();
            results.Add(new GcInvariantCheckResult(
                "G4-DisposableAccessEvidenceDeletionPreservesCorrectness",
                ok && m._disposableAccessCounts.Count == 0,
                IsNegativeMutationControl: false,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                detail));
        }

        // Case 5 (G5a): Corrupting primary copy fails CRC/ChunkId check and transparently fails over to verified alternate.
        {
            GcReachabilityModel m = BuildSeededModel(out _, out _, out _);
            ChunkObjectKey sharedKey = workload.Versions[^1].Entries[0].Key;
            m.Index.TryGetPrimary(sharedKey, out PhysicalLocation primaryLoc);
            m.CorruptPhysicalFrame(primaryLoc.PackOrdinal, primaryLoc.FrameOrdinal);
            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots();
            results.Add(new GcInvariantCheckResult(
                "G5a-CorruptPrimaryFailsOverToVerifiedAlternate",
                ok,
                IsNegativeMutationControl: false,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                $"Corrupted primary ({primaryLoc.PackOrdinal},{primaryLoc.FrameOrdinal}); {detail}"));
        }

        // Case 6 (G5b): Corrupting ALL physical copies of a reachable key MUST fail closed.
        {
            GcReachabilityModel m = BuildSeededModel(out _, out _, out _);
            ChunkObjectKey sharedKey = workload.Versions[^1].Entries[0].Key;
            var scratch = new List<PhysicalLocation>(4);
            m.Index.CopyActiveLocations(sharedKey, scratch);
            foreach (PhysicalLocation loc in scratch)
            {
                m.CorruptPhysicalFrame(loc.PackOrdinal, loc.FrameOrdinal);
            }

            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots();
            results.Add(new GcInvariantCheckResult(
                "G5b-AllCopiesCorruptFailsClosed",
                !ok,
                IsNegativeMutationControl: false,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                $"Expected fail-closed (!ok={!ok}): {detail}"));
        }

        // Case 7 (Randomized interleaved stress): 40 randomized operations (repack, promote, collapse, retire attempts).
        {
            GcReachabilityModel m = BuildSeededModel(out _, out _, out _);
            var rng = new Random(146_2026);
            var uniqueV1 = workload.Versions[0].Entries.Select(e => e.Key).Distinct().ToList();
            for (int step = 0; step < 40; step++)
            {
                int op = rng.Next(4);
                if (op == 0 && m._activePacks.Count < 8)
                {
                    int subsetLen = Math.Min(uniqueV1.Count, 12);
                    int start = rng.Next(Math.Max(1, uniqueV1.Count - subsetLen));
                    m.WritePack(uniqueV1.Skip(start).Take(subsetLen).Select(k => (k, workload.ChunkPayloads[k])));
                }
                else if (op == 1)
                {
                    int targetPack = m._activePacks.ElementAt(rng.Next(m._activePacks.Count));
                    m.TryRetirePack(targetPack, faultInjectAllowLastCopyDeletion: false);
                }
                else if (op == 2)
                {
                    int targetPack = m._activePacks.ElementAt(rng.Next(m._activePacks.Count));
                    m.CollapseRedundantAlternatesOutsidePack(targetPack);
                }
                else
                {
                    m.WipeDisposableAccessEvidence();
                }
            }

            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots();
            results.Add(new GcInvariantCheckResult(
                "G6-Randomized40StepInterleavedRepackGcStress",
                ok,
                IsNegativeMutationControl: false,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                detail));
        }

        // Negative Mutation Control 1: Fault-injected GC bypasses reachability guard and deletes last copy -> MUST be caught!
        {
            GcReachabilityModel m = BuildSeededModel(out int pack0, out int pack1, out int repackPack);
            // Delete ALL packs via fault injection; verifier must detect G1 violation.
            m.TryRetirePack(pack0, faultInjectAllowLastCopyDeletion: true);
            m.TryRetirePack(pack1, faultInjectAllowLastCopyDeletion: true);
            m.TryRetirePack(repackPack, faultInjectAllowLastCopyDeletion: true);
            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots();
            results.Add(new GcInvariantCheckResult(
                "NEG1-FaultInjectedBlindPackDeletionCaught",
                !ok,
                IsNegativeMutationControl: true,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                $"Mutation caught (!ok={!ok}): {detail}"));
        }

        // Negative Mutation Control 2: Skipping ChunkId verification on a corrupt primary returns wrong FileDigest -> MUST be caught!
        {
            GcReachabilityModel m = BuildSeededModel(out _, out _, out _);
            ChunkObjectKey key = workload.Versions[^1].Entries[0].Key;
            m.Index.TryGetPrimary(key, out PhysicalLocation primaryLoc);
            m.CorruptPhysicalFrame(primaryLoc.PackOrdinal, primaryLoc.FrameOrdinal);
            var (ok, detail) = m.VerifyReachabilityAndReconstructAllRoots(faultInjectSkipChunkIdVerify: true);
            results.Add(new GcInvariantCheckResult(
                "NEG2-FaultInjectedSkipChunkIdVerifyCaughtByFileDigest",
                !ok,
                IsNegativeMutationControl: true,
                m.ComputeReachableKeys().Count,
                m._activePacks.Count,
                m._retiredPacks.Count,
                m.Index.ComputeFootprint().ActivePhysicalCopies,
                $"Mutation caught (!ok={!ok}): {detail}"));
        }

        int posPass = results.Count(r => !r.IsNegativeMutationControl && r.Passed);
        int negCaught = results.Count(r => r.IsNegativeMutationControl && r.Passed);
        bool allPassed = results.All(r => r.Passed);

        return new GcInvariantSuiteReport(results.Count, posPass, negCaught, allPassed, results.ToArray());
    }
}
