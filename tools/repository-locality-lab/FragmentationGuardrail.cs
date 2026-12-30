namespace ChunkShift.Repository.LocalityLab;

internal readonly record struct GuardrailTransition(
    int ObservationIndex,
    double RollingChunksPerFetchedRange,
    bool PreviousMitigationActive,
    bool NewMitigationActive,
    string Reason);

internal readonly record struct CandidateCostDecision(
    bool AdmitDuplicate,
    double BenefitScore,
    double CostScore,
    string Reason);

/// <summary>
/// Guardrail against locality collapse (#146):
/// Tracks a rolling window of reconstructed chunks per fetched range with
/// explicit hysteresis (EnterThreshold &lt; ExitThreshold) to prevent constant
/// policy oscillation on borderline workloads.
/// </summary>
internal sealed class FragmentationGuardrail
{
    private readonly Queue<double> _window = new();
    private readonly List<GuardrailTransition> _transitions = new();
    private double _windowSum;
    private int _observations;

    internal FragmentationGuardrail(double enterThreshold, double exitThreshold, int windowSize)
    {
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(enterThreshold);
        ArgumentOutOfRangeException.ThrowIfLessThanOrEqual(exitThreshold, enterThreshold);
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(windowSize);

        EnterThreshold = enterThreshold;
        ExitThreshold = exitThreshold;
        WindowSize = windowSize;
    }

    internal double EnterThreshold { get; }
    internal double ExitThreshold { get; }
    internal int WindowSize { get; }
    internal bool IsMitigationActive { get; private set; }
    internal double CurrentRollingChunksPerRange => _window.Count == 0 ? double.PositiveInfinity : _windowSum / _window.Count;
    internal IReadOnlyList<GuardrailTransition> Transitions => _transitions;

    internal bool Observe(double chunksPerFetchedRange)
    {
        if (double.IsNaN(chunksPerFetchedRange) || chunksPerFetchedRange < 0)
        {
            throw new ArgumentOutOfRangeException(nameof(chunksPerFetchedRange));
        }

        _observations++;
        _window.Enqueue(chunksPerFetchedRange);
        _windowSum += chunksPerFetchedRange;
        while (_window.Count > WindowSize)
        {
            _windowSum -= _window.Dequeue();
        }

        double rolling = CurrentRollingChunksPerRange;
        bool prev = IsMitigationActive;
        if (!IsMitigationActive && rolling < EnterThreshold)
        {
            IsMitigationActive = true;
            _transitions.Add(new GuardrailTransition(
                _observations,
                rolling,
                prev,
                true,
                $"Entered mitigation: rolling {rolling:F2} < enter {EnterThreshold:F2}"));
        }
        else if (IsMitigationActive && rolling >= ExitThreshold)
        {
            IsMitigationActive = false;
            _transitions.Add(new GuardrailTransition(
                _observations,
                rolling,
                prev,
                false,
                $"Exited mitigation: rolling {rolling:F2} >= exit {ExitThreshold:F2}"));
        }

        return IsMitigationActive;
    }

    /// <summary>
    /// Normalized candidate benefit vs cost gate from #146.
    /// Runtime/policy heuristic only; numeric weights are explicitly NOT frozen into any wire format.
    /// </summary>
    internal static CandidateCostDecision EvaluateDuplicateCandidate(
        long chunkStoredBytes,
        int expectedRequestsAvoided,
        double expectedPackFanoutReduction,
        long readAmpBytesAvoided,
        double expectedFutureReads,
        int currentCopiesForChunk,
        int maxAlternateCopiesPerChunk,
        long currentExtraPhysicalBytes,
        long maxExtraPhysicalBytes)
    {
        if (currentCopiesForChunk >= checked(1 + maxAlternateCopiesPerChunk))
        {
            return new CandidateCostDecision(false, 0, 0, "MaxAlternateCopiesPerChunk cap reached.");
        }

        if (chunkStoredBytes > maxExtraPhysicalBytes - currentExtraPhysicalBytes)
        {
            return new CandidateCostDecision(false, 0, 0, "MaxExtraPhysicalBytes budget exhausted.");
        }

        // Normalized byte-equivalent units (1 remote GET request ~= 256 KiB equivalent cost,
        // 1 pack fanout reduction ~= 96 KiB connection/index/metadata cost).
        const double RequestByteEquivalent = 256.0 * 1024.0;
        const double PackFanoutByteEquivalent = 96.0 * 1024.0;
        const double LatencyBonusPerAvoidedReq = 64.0 * 1024.0;

        double benefit =
            expectedFutureReads *
            (expectedRequestsAvoided * (RequestByteEquivalent + LatencyBonusPerAvoidedReq)
             + expectedPackFanoutReduction * PackFanoutByteEquivalent
             + readAmpBytesAvoided);

        // Cost = ExtraStoredBytes + ExtraUploadBytes (1.0x) + FutureRepack/GC amortized (0.25x)
        //      + ExtraIndexMetadata (32 B alternate node + 68 B pack directory/hash index).
        double extraIndexMetadata = SparseLocationIndex.CompactAlternateRecordBytes + RawPackLayout.IndexBytesPerFrame;
        double cost = chunkStoredBytes * (1.0 + 1.0 + 0.25) + extraIndexMetadata;

        bool admit = benefit > cost;
        string reason = admit
            ? $"Admitted: benefit {benefit:F0} > cost {cost:F0}"
            : $"Rejected: benefit {benefit:F0} <= cost {cost:F0}";
        return new CandidateCostDecision(admit, benefit, cost, reason);
    }
}
