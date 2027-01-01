using System.Buffers.Binary;
using System.Runtime.ExceptionServices;
using ChunkShift.Patching.Encoding;
using ChunkShift.Patching.Format;
using ChunkShift.Patching.Hashing;
using ChunkShift.Patching.IO;
using ChunkShift.Primitives;

namespace ChunkShift.Patching.Application;

/// <summary>
/// Forward-only, single-pass CSP v1 applier for non-seekable patch streams
/// (docs/architecture/CSP-V1-CANDIDATE.md section 6 &amp; decision (k),
/// docs/architecture/CSP-V1-FORWARD-ONLY-APPLY.md, PATCHING-DECISIONS D11/D21).
/// </summary>
/// <remarks>
/// <para>
/// Reads the patch once, front to back, holding back only the 64-byte
/// <c>TRAILER</c> through <see cref="ForwardPatchSource"/>. Stored payload
/// bytes are never buffered past their decode: each eligible <c>PAYL</c> entry
/// is decoded in target first-occurrence order directly into a sibling
/// <see cref="PendingFile"/>, while repeated payload chunks are replayed from
/// that seekable temporary file and reused/dictionary chunks are read from
/// random-access <c>baseContent</c>.
/// </para>
/// <para>
/// No verdict is reached and nothing is published before physical EOF: every
/// stage failure is deferred and evaluated after EOF in exact D21 order
/// (A structure → B+C embedded CSM &amp; <c>FileDigest</c> → D payload entries
/// against target → E base binding → F reconstruction → G total length and
/// re-chunk check). On any failure or cancellation the temporary file is
/// deleted and the destination path is never modified.
/// </para>
/// </remarks>
internal static class CspForwardApplier
{
    private const int ManifestBatchEntries = 256;
    private const int ScratchBufferBytes = 64 * 1024;

    // Not a limit. Keep a direct read for the stable profile; on larger
    // unregistered records, prove actual input as the buffer grows.
    private const int DirectReadBytes = 1024 * 1024;

    // Field offsets inside a PAYL entry record (CSP-V1-CANDIDATE section 4.6).
    private const int EntryStoredLengthOffset = 32;
    private const int EntryEncodingOffset = 36;
    private const int EntryDictionaryCountOffset = 37;
    private const int EntryReservedOffset = 38;

    // Field offsets inside a PIDX entry record (section 4.7).
    private const int IndexStoredLengthOffset = 16;
    private const int IndexEncodingOffset = 20;
    private const int IndexDictionaryCountOffset = 21;
    private const int IndexReservedOffset = 22;

    // Field offsets inside the TRAILER (section 4.9).
    private const int TrailerFootOffsetOffset = 8;
    private const int TrailerPhysicalLengthOffset = 16;
    private const int TrailerFileDigestOffset = 24;
    private const int TrailerReservedOffset = 56;

    /// <summary>
    /// Applies a CSP v1 patch by reading <paramref name="patch"/> sequentially
    /// once from its current position to EOF.
    /// </summary>
    internal static async Task<PatchApplyResult> ApplyAsync(
        Stream patch,
        Stream? baseManifest,
        Stream? baseContent,
        string destinationPath,
        int maximumPayloadEntries,
        ChunkingCheck chunkingCheck,
        CancellationToken cancellationToken)
    {
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(maximumPayloadEntries);

        // The output belongs to the publisher. A reader never commits it.
        // Keep creation lazy so a failure in the prefix needs no writable path.
        PendingFile? pending = null;
        PendingFile OpenOutput() => pending ??= PendingFile.Create(destinationPath);

        try
        {
            PatchApplyResult verdict;
            await using (var session = new ForwardSession(
                patch,
                baseManifest,
                baseContent,
                OpenOutput,
                maximumPayloadEntries,
                chunkingCheck))
            {
                verdict = await session.VerifyAsync(cancellationToken).ConfigureAwait(false);
            }

            // All readers, workers and decoders must have closed successfully.
            if (verdict.IsApplied)
            {
                await pending!.CommitAsync(cancellationToken).ConfigureAwait(false);
            }

            return verdict;
        }
        finally
        {
            if (pending is not null)
            {
                await pending.DisposeAsync().ConfigureAwait(false);
            }
        }
    }

    private sealed class ForwardSession : IAsyncDisposable
    {
        private readonly ForwardPatchSource _source;
        private readonly Stream? _baseManifest;
        private readonly Stream? _baseContent;
        private readonly Func<PendingFile> _openOutput;
        private readonly int _maximumPayloadEntries;
        private readonly ChunkingCheck _requestedChunkingCheck;
        private readonly byte[] _scratch = new byte[ScratchBufferBytes];

        // Retained section metadata (O(entries) bounded by section 8).
        private readonly byte[] _preamble = new byte[CspFormat.PreambleSize];
        private readonly byte[] _footPayload = new byte[CspFormat.FootPayloadSize];
        private readonly List<PaylEntryMeta> _entries = [];
        private int _preambleLength;
        private Exception? _walkFailure;
        private bool _footReached;
        private ulong _tcsmSectionOffset;
        private ulong _tcsmPayloadLength;
        private ulong _baseSectionOffset;
        private ManifestId? _expectedBase;
        private ulong _firstPaylSectionOffset;
        private ulong _paylCount;
        private ulong _pidxSectionOffset;
        private ulong _footSectionOffset;
        private bool _anyDictionaryEntry;

        // Embedded TCSM state (deferred to Stage B+C).
        private readonly List<TargetRecord> _targetRecords = [];
        private readonly Dictionary<ChunkId, int> _firstTargetIndex = [];
        private ManifestVerificationResult? _targetManifestResult;
        private Exception? _tcsmException;
        private bool _tcsmLimitExceeded;

        // Deferred base-binding state (loaded at BASE when lockstep is active,
        // evaluated at Stage E).
        private readonly Dictionary<ChunkId, ChunkInfo> _baseLocator = [];
        private ManifestVerificationResult? _baseResult;
        private Exception? _baseException;
        private bool _baseLimitExceeded;
        private Stream? _baseStream;

        // Lockstep reconstruction state (speculative until Stages A-E pass).
        private readonly Dictionary<ChunkId, ResolvedChunk> _resolvedPayloadChunks = [];
        private readonly CspApplier.ApplyBuffer _chunkBuffer = new();
        private readonly CspApplier.ApplyBuffer _frameBuffer = new();
        private readonly CspApplier.ApplyBuffer _dictionaryBuffer = new();
        private readonly ChunkId[] _dictionaryIds = new ChunkId[CspFormat.MaximumDictionaryCount];
        private readonly CspPayloadDecoder _decoder = new();
        private ChunkingCheck _effectiveChunkingCheck;
        private BoundaryChunkingCheck? _boundary;
        private OverlappedChunkingCheck? _overlapped;
        private HashSuiteId? _hashSuite;
        private bool _lockstepActive;
        private int _nextRecordIndex;
        private long _writeOffset;
        private PatchApplyFailure _lockstepFailure;
        private Exception? _lockstepException;

        internal ForwardSession(
            Stream patch,
            Stream? baseManifest,
            Stream? baseContent,
            Func<PendingFile> openOutput,
            int maximumPayloadEntries,
            ChunkingCheck chunkingCheck)
        {
            _source = new ForwardPatchSource(patch);
            _baseManifest = baseManifest;
            _baseContent = baseContent;
            _openOutput = openOutput;
            _maximumPayloadEntries = maximumPayloadEntries;
            _requestedChunkingCheck = chunkingCheck;
            _effectiveChunkingCheck = chunkingCheck;
        }

        public async ValueTask DisposeAsync()
        {
            // Unwind the worker first. Each using runs even if another fails.
            using (_source)
            using (_chunkBuffer)
            using (_frameBuffer)
            using (_dictionaryBuffer)
            using (_decoder)
            {
                if (_overlapped is not null)
                {
                    await _overlapped.DisposeAsync().ConfigureAwait(false);
                }
            }
        }

        internal async Task<PatchApplyResult> VerifyAsync(CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();

            try
            {
                await WalkAsync(cancellationToken).ConfigureAwait(false);
            }
            catch (Exception exception) when (exception is
                InvalidDataException or
                NotSupportedException or
                CspResourceLimitException)
            {
                _walkFailure = exception;
            }

            (ulong physicalLength, byte[] trailer) = await _source
                .DrainAndReadTrailerAsync(cancellationToken)
                .ConfigureAwait(false);

            return await DecideAsync(
                physicalLength,
                trailer,
                cancellationToken).ConfigureAwait(false);
        }

        // --- Forward section walk (physical order, deferred verdict) -----------

        private async ValueTask WalkAsync(CancellationToken cancellationToken)
        {
            _preambleLength = await _source
                .ReadAsync(_preamble, cancellationToken)
                .ConfigureAwait(false);

            if (_preambleLength < CspFormat.PreambleSize || !IsPreambleValid(_preamble))
            {
                // PREAMBLE rules (1, 2) and short-artifact rule (7) are
                // evaluated after EOF, behind the TRAILER checks (D21).
                return;
            }

            var phase = Phase.Start;
            var header = new byte[CspFormat.SectionHeaderSize];

            while (true)
            {
                ulong sectionOffset = _source.LogicalPosition;
                int headerRead = await _source
                    .ReadAsync(header, cancellationToken)
                    .ConfigureAwait(false);

                if (headerRead < CspFormat.SectionHeaderSize)
                {
                    throw Malformed("The FOOT section is missing before the TRAILER.");
                }

                uint kind = BinaryPrimitives.ReadUInt32LittleEndian(header.AsSpan(0, sizeof(uint)));
                uint flags = BinaryPrimitives.ReadUInt32LittleEndian(header.AsSpan(sizeof(uint), sizeof(uint)));
                ulong payloadLength = BinaryPrimitives.ReadUInt64LittleEndian(
                    header.AsSpan(2 * sizeof(uint), sizeof(ulong)));

                if ((flags & ~CspFormat.KnownSectionFlags) != 0)
                {
                    throw Malformed("A CSP section header sets a reserved flag bit.");
                }

                if (payloadLength > ulong.MaxValue - CspFormat.TrailerSize - _source.LogicalPosition)
                {
                    throw Malformed("A CSP section range exceeds UInt64.");
                }

                bool required = (flags & CspFormat.RequiredSectionFlag) != 0;

                // Header-only state-machine checks in D21 order; deferred until
                // rule 7 confirms payloadLength bytes exist before TRAILER.
                InvalidDataException? pendingError = ValidateSectionHeader(
                    phase,
                    kind,
                    required,
                    payloadLength);

                bool isKnownNonOptional =
                    kind == CspFormat.TargetManifest ||
                    kind == CspFormat.Base ||
                    kind == CspFormat.Payload ||
                    kind == CspFormat.PayloadIndex ||
                    kind == CspFormat.Footer;

                if (pendingError is not null || !isKnownNonOptional)
                {
                    if (await _source.SkipAsync(payloadLength, cancellationToken).ConfigureAwait(false) <
                        payloadLength)
                    {
                        throw Malformed(
                            "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                    }

                    if (pendingError is not null)
                    {
                        throw pendingError;
                    }

                    phase = Phase.Optional;
                    continue;
                }

                if (kind == CspFormat.TargetManifest)
                {
                    _tcsmSectionOffset = sectionOffset;
                    _tcsmPayloadLength = payloadLength;
                    await ReadTargetManifestSectionAsync(payloadLength, cancellationToken)
                        .ConfigureAwait(false);
                    phase = Phase.Tcsm;
                    continue;
                }

                if (kind == CspFormat.Base)
                {
                    _baseSectionOffset = sectionOffset;
                    await ReadBaseSectionAsync(cancellationToken).ConfigureAwait(false);
                    phase = Phase.Base;
                    continue;
                }

                if (kind == CspFormat.Payload)
                {
                    await ReadPaylSectionAsync(
                        sectionOffset,
                        header,
                        payloadLength,
                        cancellationToken).ConfigureAwait(false);

                    if (_paylCount == 0)
                    {
                        _firstPaylSectionOffset = sectionOffset;
                    }

                    _paylCount = checked(_paylCount + 1);
                    phase = Phase.Payl;
                    continue;
                }

                if (kind == CspFormat.PayloadIndex)
                {
                    await ReadPidxSectionAsync(
                        header,
                        payloadLength,
                        cancellationToken).ConfigureAwait(false);

                    _pidxSectionOffset = sectionOffset;
                    phase = Phase.Pidx;
                    continue;
                }

                // FOOT (payloadLength == 56 already validated above).
                if (await _source.ReadAsync(_footPayload, cancellationToken).ConfigureAwait(false) <
                    CspFormat.FootPayloadSize)
                {
                    throw Malformed(
                        "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                }

                if (!await _source.AtLogicalEndAsync(cancellationToken).ConfigureAwait(false))
                {
                    throw Malformed("Bytes lie between FOOT and the TRAILER.");
                }

                _footSectionOffset = sectionOffset;
                _footReached = true;
                return;
            }
        }

        private static bool IsPreambleValid(ReadOnlySpan<byte> preamble) =>
            preamble[..4].SequenceEqual(CspFormat.PreambleMagic) &&
            BinaryPrimitives.ReadUInt16LittleEndian(preamble[4..]) == CspFormat.FormatMajor &&
            BinaryPrimitives.ReadUInt16LittleEndian(preamble[6..]) == CspFormat.PreambleSize &&
            BinaryPrimitives.ReadUInt64LittleEndian(preamble[8..]) == 0 &&
            BinaryPrimitives.ReadUInt64LittleEndian(preamble[24..]) == 0;

        private static InvalidDataException? ValidateSectionHeader(
            Phase phase,
            uint kind,
            bool required,
            ulong payloadLength)
        {
            if (phase == Phase.Start && kind != CspFormat.TargetManifest)
            {
                return Malformed("The first CSP section must be TCSM.");
            }

            if (kind == CspFormat.TargetManifest)
            {
                return phase != Phase.Start
                    ? Malformed("A CSP patch holds exactly one TCSM section.")
                    : null;
            }

            if (kind == CspFormat.Base)
            {
                if (required)
                {
                    return Malformed("BASE is optional and must not be marked REQUIRED.");
                }

                if (phase != Phase.Tcsm)
                {
                    return Malformed("BASE is duplicated or not directly after TCSM.");
                }

                if (payloadLength != CspFormat.BasePayloadSize)
                {
                    return Malformed("The BASE payload must be 32 bytes.");
                }

                return null;
            }

            if (kind == CspFormat.Payload)
            {
                return phase is Phase.Tcsm or Phase.Base or Phase.Payl
                    ? null
                    : Malformed("PAYL lies outside the payload phase.");
            }

            if (kind == CspFormat.PayloadIndex)
            {
                return phase == Phase.Pidx
                    ? Malformed("A CSP patch holds exactly one PIDX section.")
                    : null;
            }

            if (kind == CspFormat.Footer)
            {
                if (phase != Phase.Pidx)
                {
                    return Malformed("FOOT must directly follow PIDX.");
                }

                if (payloadLength != CspFormat.FootPayloadSize)
                {
                    return Malformed("The FOOT payload must be 56 bytes.");
                }

                return null;
            }

            // AUX0 and unknown optional sections.
            if (required)
            {
                return Malformed("An optional or unknown CSP section is marked REQUIRED.");
            }

            if (phase == Phase.Pidx)
            {
                return Malformed("An optional or unknown CSP section lies after PIDX.");
            }

            return null;
        }

        private async ValueTask ReadTargetManifestSectionAsync(
            ulong payloadLength,
            CancellationToken cancellationToken)
        {
            var bounded = new BoundedForwardSectionStream(_source, payloadLength);

            try
            {
                await using ManifestReader reader = await ManifestReader
                    .OpenAsync(bounded, cancellationToken)
                    .ConfigureAwait(false);

                var batch = new ChunkInfo[ManifestBatchEntries];
                int count;

                while ((count = await reader
                    .ReadAsync(batch, cancellationToken)
                    .ConfigureAwait(false)) != 0)
                {
                    for (int index = 0; index < count; index++)
                    {
                        if (_targetRecords.Count >= CspApplier.MaximumManifestRecords)
                        {
                            _tcsmLimitExceeded = true;
                            _source.DisableDigest();
                            break;
                        }

                        ChunkInfo record = batch[index];
                        int recordIndex = _targetRecords.Count;
                        _targetRecords.Add(new TargetRecord(record.Id, record.Length));
                        _firstTargetIndex.TryAdd(record.Id, recordIndex);
                    }

                    if (_tcsmLimitExceeded)
                    {
                        break;
                    }
                }

                if (!_tcsmLimitExceeded)
                {
                    _targetManifestResult = reader.VerificationResult
                        ?? throw Malformed(
                            "The embedded CSM reader ended without a verification result.");
                }
            }
            catch (Exception exception) when (exception is
                InvalidDataException or
                NotSupportedException)
            {
                _tcsmException = exception;
                _source.DisableDigest();
            }

            // Always drain any remaining declared TCSM bytes so Stage A rule 7
            // (premature EOF) takes precedence over Stage B TCSM failures, and
            // so the next section header stays aligned.
            ulong remaining = payloadLength - bounded.BytesConsumed;
            if (bounded.HitPrematureEof ||
                (remaining > 0 &&
                 await _source.SkipAsync(remaining, cancellationToken).ConfigureAwait(false) < remaining))
            {
                throw Malformed(
                    "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
            }

            if (_tcsmLimitExceeded || _tcsmException is not null || _targetManifestResult is null)
            {
                return;
            }

            ManifestInfo target = _targetManifestResult.Manifest;

            // Even if the embedded CSM has integrity or ProfileSemantics
            // failures, select its HashSuite so Stage B+C still computes and
            // reports PatchFileDigest alongside them (D21 Stage 2).
            _source.SelectHashSuite(target.HashSuite);

            if (target.PhysicalLength < 0 ||
                (ulong)target.PhysicalLength != payloadLength ||
                !PatchHashing.IsSupported(target.HashSuite) ||
                _targetManifestResult.Failures != ManifestVerificationFailure.None)
            {
                return;
            }

            _hashSuite = target.HashSuite;

            if (_requestedChunkingCheck == ChunkingCheck.Boundary)
            {
                if (BoundaryChunkingCheck.AppliesTo(target))
                {
                    _boundary = new BoundaryChunkingCheck();
                }
                else
                {
                    _effectiveChunkingCheck = ChunkingCheck.Overlapped;
                }
            }

            _lockstepActive = true;
        }

        private async ValueTask ReadBaseSectionAsync(CancellationToken cancellationToken)
        {
            Memory<byte> baseBytes = _scratch.AsMemory(0, CspFormat.BasePayloadSize);

            if (await _source.ReadAsync(baseBytes, cancellationToken).ConfigureAwait(false) <
                CspFormat.BasePayloadSize)
            {
                throw Malformed(
                    "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
            }

            var expectedBase = new ManifestId(Hash256.FromBytes(baseBytes.Span));
            _expectedBase = expectedBase;

            if (!_lockstepActive || _baseManifest is null || _baseContent is null)
            {
                return;
            }

            // Read baseManifest once forward-only now so lockstep can resolve
            // reused and dictionary chunks while PAYL streams by. Any base
            // format/limit/integrity failure is deferred to Stage E (D21), and
            // lockstep stops immediately so no temp file or decode work runs.
            try
            {
                _baseResult = await CspApplier
                    .ReadBaseLocatorAsync(_baseManifest, _baseLocator, cancellationToken)
                    .ConfigureAwait(false);
            }
            catch (CspResourceLimitException)
            {
                _baseLimitExceeded = true;
                _lockstepActive = false;
                return;
            }
            catch (Exception exception) when (exception is
                InvalidDataException or
                NotSupportedException)
            {
                _baseException = exception;
                _lockstepActive = false;
                return;
            }

            if (_baseResult.Manifest.HashSuite != _hashSuite ||
                (_baseResult.Failures & ~ManifestVerificationFailure.ProfileSemantics) != 0 ||
                _baseResult.Manifest.ManifestId != expectedBase)
            {
                _lockstepActive = false;
                return;
            }

            _baseStream = _baseContent;
        }

        private async ValueTask ReadPaylSectionAsync(
            ulong sectionOffset,
            byte[] header,
            ulong payloadLength,
            CancellationToken cancellationToken)
        {
            if (payloadLength < CspFormat.PaylPrefixSize + CspFormat.CrcSize)
            {
                if (await _source.SkipAsync(payloadLength, cancellationToken).ConfigureAwait(false) <
                    payloadLength)
                {
                    throw Malformed(
                        "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                }

                throw Malformed("A PAYL payload is shorter than its prefix and CRC.");
            }

            uint crc = Crc32C.Append(Crc32C.Start(), header);
            ulong bodyLength = payloadLength - CspFormat.CrcSize;
            ulong consumed = 0;
            Exception? finding = null;

            async ValueTask ReadPaylIntoAsync(Memory<byte> destination)
            {
                int read = await _source
                    .ReadAsync(destination, cancellationToken)
                    .ConfigureAwait(false);

                consumed = checked(consumed + (ulong)read);
                crc = Crc32C.Append(crc, destination.Span[..read]);

                if (read < destination.Length)
                {
                    throw Malformed(
                        "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                }
            }

            Memory<byte> prefix = _scratch.AsMemory(0, CspFormat.PaylPrefixSize);
            await ReadPaylIntoAsync(prefix).ConfigureAwait(false);

            uint entryCount = BinaryPrimitives.ReadUInt32LittleEndian(prefix.Span);
            uint reserved = BinaryPrimitives.ReadUInt32LittleEndian(prefix.Span[sizeof(uint)..]);
            ulong firstEntryOrdinal = BinaryPrimitives.ReadUInt64LittleEndian(
                prefix.Span[(2 * sizeof(uint))..]);

            if (entryCount == 0 || entryCount > CspFormat.MaximumEntriesPerPayl)
            {
                finding = Malformed("A PAYL EntryCount must be 1..4096.");
            }
            else if (reserved != 0)
            {
                finding = Malformed("The PAYL prefix reserved field must be zero.");
            }
            else if (firstEntryOrdinal != (ulong)_entries.Count)
            {
                finding = Malformed(
                    "A PAYL FirstEntryOrdinal does not match the preceding entries.");
            }

            Memory<byte> entryHeader = _scratch.AsMemory(0, CspFormat.PaylEntryHeaderSize);

            for (uint index = 0; finding is null && index < entryCount; index++)
            {
                if (_entries.Count >= _maximumPayloadEntries)
                {
                    finding = new CspResourceLimitException(
                        $"The CSP patch holds more than the configured maximum of {_maximumPayloadEntries} payload entries.");
                    break;
                }

                ulong recordOffset = checked(sectionOffset + CspFormat.SectionHeaderSize + consumed);

                if (bodyLength - consumed < CspFormat.PaylEntryHeaderSize)
                {
                    finding = Malformed("A PAYL entry header overruns its section.");
                    break;
                }

                await ReadPaylIntoAsync(entryHeader).ConfigureAwait(false);

                var chunkId = new ChunkId(
                    Hash256.FromBytes(entryHeader.Span[..CspFormat.HashSize]));
                uint storedLength = BinaryPrimitives.ReadUInt32LittleEndian(
                    entryHeader.Span[EntryStoredLengthOffset..]);
                byte encoding = entryHeader.Span[EntryEncodingOffset];
                byte dictionaryCount = entryHeader.Span[EntryDictionaryCountOffset];
                ushort entryReserved = BinaryPrimitives.ReadUInt16LittleEndian(
                    entryHeader.Span[EntryReservedOffset..]);

                if (entryReserved != 0)
                {
                    finding = Malformed("A PAYL entry reserved field must be zero.");
                }
                else if (storedLength == 0)
                {
                    finding = Malformed("A PAYL StoredLength must be greater than zero.");
                }
                else if (encoding == CspFormat.EncodingRaw && dictionaryCount != 0)
                {
                    finding = Malformed("A raw PAYL entry must not name dictionary chunks.");
                }
                else if (encoding == CspFormat.EncodingZstd &&
                    dictionaryCount > CspFormat.MaximumDictionaryCount)
                {
                    finding = Malformed(
                        "An encoding-1 PAYL entry names more than four dictionary chunks.");
                }
                else
                {
                    ulong remainingInBody = bodyLength - consumed;
                    ulong dictAndStored = checked(
                        ((ulong)dictionaryCount * CspFormat.DictionaryReferenceSize) + storedLength);

                    if (remainingInBody < dictAndStored)
                    {
                        finding = Malformed("A PAYL entry overruns its section.");
                    }
                }

                if (finding is not null)
                {
                    break;
                }

                // Check unsupported encoding before copying dictionary IDs into
                // the 4-element buffer (an unsupported encoding may declare > 4
                // dictionary references; its bytes are drained for CRC below).
                if (encoding != CspFormat.EncodingRaw && encoding != CspFormat.EncodingZstd)
                {
                    finding = new NotSupportedException(
                        $"CSP payload encoding {encoding} is not implemented.");
                    break;
                }

                if (dictionaryCount > 0)
                {
                    _anyDictionaryEntry = true;
                    int dictBytesLength = dictionaryCount * CspFormat.DictionaryReferenceSize;
                    Memory<byte> dictBytes = _scratch.AsMemory(0, dictBytesLength);
                    await ReadPaylIntoAsync(dictBytes).ConfigureAwait(false);

                    for (int d = 0; d < dictionaryCount; d++)
                    {
                        _dictionaryIds[d] = new ChunkId(Hash256.FromBytes(
                            dictBytes.Span.Slice(
                                d * CspFormat.DictionaryReferenceSize,
                                CspFormat.HashSize)));
                    }
                }

                _entries.Add(new PaylEntryMeta(
                    chunkId,
                    recordOffset,
                    storedLength,
                    encoding,
                    dictionaryCount));

                // Decide lockstep eligibility before reading storedLength so an
                // invalid/unreferenced/oversized entry never allocates memory.
                int targetIndex = -1;
                bool eligible =
                    _lockstepActive &&
                    _lockstepFailure == PatchApplyFailure.None &&
                    _lockstepException is null &&
                    _firstTargetIndex.TryGetValue(chunkId, out targetIndex) &&
                    targetIndex >= _nextRecordIndex &&
                    storedLength <= (uint)_targetRecords[targetIndex].Length &&
                    (encoding != CspFormat.EncodingRaw ||
                     storedLength == (uint)_targetRecords[targetIndex].Length);

                if (eligible)
                {
                    await ResolveWithoutEntryAsync(targetIndex, cancellationToken)
                        .ConfigureAwait(false);
                    if (storedLength > Array.MaxLength &&
                        _lockstepFailure == PatchApplyFailure.None && _lockstepException is null)
                    {
                        _lockstepFailure = PatchApplyFailure.ResourceLimit;
                    }
                }

                if (!eligible || _lockstepFailure != PatchApplyFailure.None || _lockstepException is not null)
                {
                    (ulong skipped, crc) = await _source
                        .SkipWithCrcAsync(storedLength, crc, cancellationToken)
                        .ConfigureAwait(false);
                    consumed = checked(consumed + skipped);

                    if (skipped < storedLength)
                    {
                        throw Malformed(
                            "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                    }

                    continue;
                }

                int targetLength = _targetRecords[targetIndex].Length;
                Memory<byte> stored;
                if (storedLength <= DirectReadBytes)
                {
                    stored = encoding == CspFormat.EncodingRaw
                        ? _chunkBuffer.Get(targetLength)
                        : _frameBuffer.Get(checked((int)storedLength));
                    await ReadPaylIntoAsync(stored).ConfigureAwait(false);
                }
                else
                {
                    byte[] data = [];
                    while (data.Length < storedLength)
                    {
                        Memory<byte> part = Grow(ref data, checked((int)storedLength));
                        await ReadPaylIntoAsync(part).ConfigureAwait(false);
                    }

                    stored = data;
                }

                await DecodeAndEmitPayloadEntryAsync(
                    chunkId,
                    encoding,
                    dictionaryCount,
                    stored,
                    targetLength,
                    cancellationToken).ConfigureAwait(false);

                _nextRecordIndex = targetIndex + 1;
            }

            if (finding is null && consumed != bodyLength)
            {
                finding = Malformed("A PAYL PayloadLength does not match its entries.");
            }

            // Rule 7 first: every remaining declared byte and the 4-byte CRC
            // must exist before TRAILER.
            ulong remainingBody = bodyLength - consumed;
            if (remainingBody > 0)
            {
                (ulong skipped, crc) = await _source
                    .SkipWithCrcAsync(remainingBody, crc, cancellationToken)
                    .ConfigureAwait(false);

                if (skipped < remainingBody)
                {
                    throw Malformed(
                        "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                }
            }

            Memory<byte> storedCrcBytes = _scratch.AsMemory(0, CspFormat.CrcSize);
            if (await _source.ReadAsync(storedCrcBytes, cancellationToken).ConfigureAwait(false) <
                CspFormat.CrcSize)
            {
                throw Malformed(
                    "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
            }

            // Rule 9 before any field/limit/unsupported finding.
            uint storedCrc = BinaryPrimitives.ReadUInt32LittleEndian(storedCrcBytes.Span);
            if (Crc32C.Finalize(crc) != storedCrc)
            {
                throw Malformed("The PAYL CRC-32C does not match.");
            }

            if (finding is not null)
            {
                ExceptionDispatchInfo.Throw(finding);
            }
        }

        private async ValueTask ReadPidxSectionAsync(
            byte[] header,
            ulong payloadLength,
            CancellationToken cancellationToken)
        {
            if (payloadLength < CspFormat.PidxPrefixSize + CspFormat.CrcSize)
            {
                if (await _source.SkipAsync(payloadLength, cancellationToken).ConfigureAwait(false) <
                    payloadLength)
                {
                    throw Malformed(
                        "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                }

                throw Malformed("A PIDX payload is shorter than its prefix and CRC.");
            }

            uint crc = Crc32C.Append(Crc32C.Start(), header);
            ulong bodyLength = payloadLength - CspFormat.CrcSize;
            ulong consumed = 0;
            Exception? finding = null;

            async ValueTask ReadPidxIntoAsync(Memory<byte> destination)
            {
                int read = await _source
                    .ReadAsync(destination, cancellationToken)
                    .ConfigureAwait(false);

                consumed = checked(consumed + (ulong)read);
                crc = Crc32C.Append(crc, destination.Span[..read]);

                if (read < destination.Length)
                {
                    throw Malformed(
                        "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                }
            }

            Memory<byte> prefix = _scratch.AsMemory(0, CspFormat.PidxPrefixSize);
            await ReadPidxIntoAsync(prefix).ConfigureAwait(false);

            uint version = BinaryPrimitives.ReadUInt32LittleEndian(prefix.Span);
            uint entryCount = BinaryPrimitives.ReadUInt32LittleEndian(prefix.Span[sizeof(uint)..]);

            if (version != CspFormat.IndexVersion)
            {
                finding = Malformed("The PIDX IndexVersion must be 1.");
            }
            else if (payloadLength != checked(
                CspFormat.PidxPrefixSize +
                ((ulong)entryCount * CspFormat.PidxEntrySize) +
                CspFormat.CrcSize))
            {
                finding = Malformed("A PIDX PayloadLength does not match its EntryCount.");
            }
            else if ((ulong)entryCount > (ulong)_maximumPayloadEntries)
            {
                finding = new CspResourceLimitException(
                    $"The CSP patch index holds more than the configured maximum of {_maximumPayloadEntries} payload entries.");
            }
            else if ((ulong)entryCount != (ulong)_entries.Count)
            {
                finding = Malformed("The PIDX and PAYL sections disagree on the entry count.");
            }

            if (finding is null && entryCount > 0)
            {
                int total = (int)entryCount;
                int index = 0;
                bool hasPrevious = false;
                ulong previous = 0;
                int batchCapacity = _scratch.Length / CspFormat.PidxEntrySize;

                while (index < total && finding is null)
                {
                    int batch = Math.Min(total - index, batchCapacity);
                    Memory<byte> slice = _scratch.AsMemory(0, checked(batch * CspFormat.PidxEntrySize));
                    await ReadPidxIntoAsync(slice).ConfigureAwait(false);

                    for (int item = 0; item < batch; item++)
                    {
                        Span<byte> record = slice.Span.Slice(
                            item * CspFormat.PidxEntrySize,
                            CspFormat.PidxEntrySize);

                        ulong firstTargetIndex = BinaryPrimitives.ReadUInt64LittleEndian(record);
                        ulong payloadOffset = BinaryPrimitives.ReadUInt64LittleEndian(record[8..]);
                        uint storedLength = BinaryPrimitives.ReadUInt32LittleEndian(
                            record[IndexStoredLengthOffset..]);
                        byte encoding = record[IndexEncodingOffset];
                        byte dictionaryCount = record[IndexDictionaryCountOffset];
                        ushort reserved = BinaryPrimitives.ReadUInt16LittleEndian(
                            record[IndexReservedOffset..]);

                        PaylEntryMeta entry = _entries[index + item];

                        if (reserved != 0)
                        {
                            finding = Malformed("A PIDX entry reserved field must be zero.");
                            break;
                        }

                        if (storedLength != entry.StoredLength ||
                            encoding != entry.Encoding ||
                            dictionaryCount != entry.DictionaryCount)
                        {
                            finding = Malformed("A PIDX entry disagrees with its PAYL entry.");
                            break;
                        }

                        if (payloadOffset != entry.RecordOffset)
                        {
                            finding = Malformed(
                                "A PIDX PayloadOffset does not point at its PAYL entry.");
                            break;
                        }

                        if (hasPrevious && firstTargetIndex <= previous)
                        {
                            finding = Malformed(
                                "PIDX FirstTargetIndex values must strictly increase.");
                            break;
                        }

                        previous = firstTargetIndex;
                        hasPrevious = true;
                        _entries[index + item] = entry.WithFirstTargetIndex(firstTargetIndex);
                    }

                    index += batch;
                }
            }

            ulong remainingBody = bodyLength - consumed;
            if (remainingBody > 0)
            {
                (ulong skipped, crc) = await _source
                    .SkipWithCrcAsync(remainingBody, crc, cancellationToken)
                    .ConfigureAwait(false);

                if (skipped < remainingBody)
                {
                    throw Malformed(
                        "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
                }
            }

            Memory<byte> storedCrcBytes = _scratch.AsMemory(0, CspFormat.CrcSize);
            if (await _source.ReadAsync(storedCrcBytes, cancellationToken).ConfigureAwait(false) <
                CspFormat.CrcSize)
            {
                throw Malformed(
                    "A CSP section PayloadLength exceeds the bytes before the TRAILER.");
            }

            uint storedCrc = BinaryPrimitives.ReadUInt32LittleEndian(storedCrcBytes.Span);
            if (Crc32C.Finalize(crc) != storedCrc)
            {
                throw Malformed("The PIDX CRC-32C does not match.");
            }

            if (finding is not null)
            {
                ExceptionDispatchInfo.Throw(finding);
            }
        }

        // --- Lockstep reconstruction (speculative until Stages A-E pass) -------

        // The TCSM can describe any positive Int32 chunk. When it agrees
        // with an equally large PAYL or base declaration, neither declaration
        // proves the source has those bytes. Grow only after each successful
        // read, and never reserve more than the verified target record length.
        private static Memory<byte> Grow(ref byte[] data, int length)
        {
            int offset = data.Length;
            int next = checked((int)Math.Min(length, Math.Max(ScratchBufferBytes, 2L * offset)));
            Array.Resize(ref data, next);
            return data.AsMemory(offset);
        }

        private async ValueTask DecodeAndEmitPayloadEntryAsync(
            ChunkId chunkId,
            byte encoding,
            byte dictionaryCount,
            Memory<byte> stored,
            int targetLength,
            CancellationToken cancellationToken)
        {
            HashSuiteId hashSuite = _hashSuite!;
            Memory<byte> chunk = stored;

            if (encoding == CspFormat.EncodingZstd)
            {
                Memory<byte> dictionary = default;

                if (dictionaryCount > 0)
                {
                    ReadOnlyMemory<ChunkId> ids = _dictionaryIds.AsMemory(0, dictionaryCount);

                    if (_baseStream is null ||
                        !CspApplier.TryGetDictionaryLength(
                            ids.Span,
                            _baseLocator,
                            out int dictionaryLength))
                    {
                        _lockstepFailure = PatchApplyFailure.DictionaryChunk;
                        return;
                    }

                    dictionary = _dictionaryBuffer.Get(dictionaryLength);

                    if (!await CspApplier.TryFillDictionaryAsync(
                        ids,
                        _baseLocator,
                        _baseStream,
                        dictionary,
                        hashSuite,
                        cancellationToken).ConfigureAwait(false))
                    {
                        _lockstepFailure = PatchApplyFailure.DictionaryChunk;
                        return;
                    }

                    if (!CspDictionary.IsUsable(dictionary.Span))
                    {
                        _lockstepFailure = PatchApplyFailure.DictionaryChunk;
                        return;
                    }
                }

                try
                {
                    if (targetLength > DirectReadBytes)
                    {
                        // Check the physical frame extent before reserving
                        // an unusually large decoded target.
                        ZstdFrameEnvelope.Validate(stored.Span, targetLength, checkCapacity: true);
                        if (targetLength > Array.MaxLength)
                        {
                            _lockstepFailure = PatchApplyFailure.ResourceLimit;
                            return;
                        }
                    }

                    chunk = _chunkBuffer.Get(targetLength);
                    _decoder.Decode(encoding, stored.Span, dictionary, chunk.Span);
                }
                catch (InvalidDataException exception)
                {
                    // Defer rule 29/30 until Stage F so Stage A-E failures
                    // keep precedence per D21.
                    _lockstepException = exception;
                    return;
                }
            }

            if (PatchHashing.Hash(hashSuite, chunk.Span) != chunkId.Value)
            {
                _lockstepFailure = PatchApplyFailure.PayloadChunk;
                return;
            }

            long chunkOffset = _writeOffset;
            await EmitChunkAsync(chunk, cancellationToken).ConfigureAwait(false);
            _resolvedPayloadChunks[chunkId] = new ResolvedChunk(chunkOffset, chunk.Length);
        }

        private async ValueTask ResolveWithoutEntryAsync(
            int untilIndex,
            CancellationToken cancellationToken)
        {
            HashSuiteId hashSuite = _hashSuite!;

            while (_lockstepFailure == PatchApplyFailure.None &&
                _lockstepException is null &&
                _nextRecordIndex < untilIndex)
            {
                cancellationToken.ThrowIfCancellationRequested();
                TargetRecord record = _targetRecords[_nextRecordIndex];
                Memory<byte> chunk;

                if (_resolvedPayloadChunks.TryGetValue(record.Id, out ResolvedChunk replay))
                {
                    if (replay.Length != record.Length)
                    {
                        _lockstepFailure = PatchApplyFailure.PayloadChunk;
                        return;
                    }

                    chunk = _chunkBuffer.Get(replay.Length);
                    await CspApplier.ReadExactlyAtAsync(
                        _openOutput().Stream,
                        replay.Offset,
                        chunk,
                        cancellationToken).ConfigureAwait(false);
                }
                else
                {
                    if (_baseStream is null ||
                        !_baseLocator.TryGetValue(record.Id, out ChunkInfo located))
                    {
                        _lockstepFailure = PatchApplyFailure.MissingPayload;
                        return;
                    }

                    if (located.Length != record.Length)
                    {
                        _lockstepFailure = PatchApplyFailure.BaseChunk;
                        return;
                    }

                    if (record.Length > Array.MaxLength)
                    {
                        _lockstepFailure = PatchApplyFailure.ResourceLimit;
                        return;
                    }

                    if (record.Length <= DirectReadBytes)
                    {
                        chunk = _chunkBuffer.Get(record.Length);
                        if (!await CspApplier.TryReadExactlyAtAsync(
                            _baseStream,
                            located.Offset,
                            chunk,
                            cancellationToken).ConfigureAwait(false))
                        {
                            _lockstepFailure = PatchApplyFailure.BaseChunk;
                            return;
                        }
                    }
                    else
                    {
                        byte[] data = [];
                        while (data.Length < record.Length)
                        {
                            long offset = checked(located.Offset + data.Length);
                            Memory<byte> part = Grow(ref data, record.Length);
                            if (!await CspApplier.TryReadExactlyAtAsync(
                                _baseStream,
                                offset,
                                part,
                                cancellationToken).ConfigureAwait(false))
                            {
                                _lockstepFailure = PatchApplyFailure.BaseChunk;
                                return;
                            }
                        }

                        chunk = data;
                    }

                    if (PatchHashing.Hash(hashSuite, chunk.Span) != record.Id.Value)
                    {
                        _lockstepFailure = PatchApplyFailure.BaseChunk;
                        return;
                    }
                }

                await EmitChunkAsync(chunk, cancellationToken).ConfigureAwait(false);
                _nextRecordIndex++;
            }
        }

        private async ValueTask EmitChunkAsync(
            ReadOnlyMemory<byte> chunk,
            CancellationToken cancellationToken)
        {
            PendingFile pending = _openOutput();
            Stream output = pending.Stream;
            output.Position = _writeOffset;

            await output
                .WriteAsync(chunk, cancellationToken)
                .ConfigureAwait(false);

            if (_effectiveChunkingCheck == ChunkingCheck.Overlapped)
            {
                _overlapped ??= OverlappedChunkingCheck.Start(CheckChunkingAsync, cancellationToken);

                // Pipe backpressure is applied after each WriteAsync. Bound
                // the extra copy even when the profile allows very large chunks.
                ReadOnlyMemory<byte> remaining = chunk;
                while (!remaining.IsEmpty)
                {
                    int take = Math.Min(remaining.Length, OverlappedChunkingCheck.PauseBytes);
                    await _overlapped
                        .WriteAsync(remaining[..take], cancellationToken)
                        .ConfigureAwait(false);
                    remaining = remaining[take..];
                }
            }

            _boundary?.Append(chunk.Span);
            _writeOffset = checked(_writeOffset + chunk.Length);
        }

        // --- Post-EOF D21 verdict evaluation ----------------------------------

        private async Task<PatchApplyResult> DecideAsync(
            ulong physicalLength,
            byte[] trailer,
            CancellationToken cancellationToken)
        {
            // Stage A: short artifact, TRAILER, PREAMBLE, section walk, FOOT.
            if (physicalLength < CspFormat.PreambleSize + CspFormat.TrailerSize)
            {
                throw Malformed(
                    "The patch is shorter than the CSP PREAMBLE plus TRAILER.");
            }

            ReadOnlySpan<byte> trailerSpan = trailer;

            if (!trailerSpan[..4].SequenceEqual(CspFormat.TrailerMagic) ||
                BinaryPrimitives.ReadUInt16LittleEndian(trailerSpan[6..]) != CspFormat.TrailerSize)
            {
                throw Malformed("There is no CSP TRAILER at the physical end of the patch.");
            }

            if (BinaryPrimitives.ReadUInt16LittleEndian(trailerSpan[4..]) != CspFormat.FormatMajor)
            {
                throw Malformed("The CSP TRAILER FormatMajor is not 1.");
            }

            if (BinaryPrimitives.ReadUInt64LittleEndian(trailerSpan[TrailerReservedOffset..]) != 0)
            {
                throw Malformed("The CSP TRAILER reserved field must be zero.");
            }

            if (BinaryPrimitives.ReadUInt64LittleEndian(trailerSpan[TrailerPhysicalLengthOffset..]) !=
                physicalLength)
            {
                throw Malformed(
                    "The CSP TRAILER PhysicalLength does not equal the artifact length.");
            }

            ulong trailerFootOffset = BinaryPrimitives.ReadUInt64LittleEndian(
                trailerSpan[TrailerFootOffsetOffset..]);
            Hash256 storedFileDigest = Hash256.FromBytes(
                trailerSpan.Slice(TrailerFileDigestOffset, CspFormat.HashSize));

            ReadOnlySpan<byte> preambleSpan = _preamble;

            if (_preambleLength < CspFormat.PreambleSize ||
                !preambleSpan[..4].SequenceEqual(CspFormat.PreambleMagic) ||
                BinaryPrimitives.ReadUInt16LittleEndian(preambleSpan[4..]) != CspFormat.FormatMajor ||
                BinaryPrimitives.ReadUInt16LittleEndian(preambleSpan[6..]) != CspFormat.PreambleSize)
            {
                throw Malformed(
                    "The CSP PREAMBLE magic, FormatMajor or PreambleSize is wrong.");
            }

            if (BinaryPrimitives.ReadUInt64LittleEndian(preambleSpan[24..]) != 0)
            {
                throw Malformed("The CSP PREAMBLE reserved field must be zero.");
            }

            if (BinaryPrimitives.ReadUInt64LittleEndian(preambleSpan[8..]) != 0)
            {
                throw new NotSupportedException(
                    "The CSP PREAMBLE requires unknown physical feature bits.");
            }

            if (_walkFailure is CspResourceLimitException)
            {
                return new PatchApplyResult(PatchApplyFailure.ResourceLimit, target: null);
            }

            if (_walkFailure is not null)
            {
                ExceptionDispatchInfo.Throw(_walkFailure);
            }

            if (!_footReached)
            {
                throw Malformed("The FOOT section is missing before the TRAILER.");
            }

            ValidateFoot(trailerFootOffset);

            // Stage B + C: embedded CSM and patch FileDigest (reported together).
            if (_tcsmLimitExceeded)
            {
                return new PatchApplyResult(PatchApplyFailure.ResourceLimit, target: null);
            }

            if (_tcsmException is not null)
            {
                ExceptionDispatchInfo.Throw(_tcsmException);
            }

            ManifestVerificationResult targetResult = _targetManifestResult
                ?? throw Malformed(
                    "The embedded CSM reader ended without a verification result.");
            ManifestInfo target = targetResult.Manifest;

            if (target.PhysicalLength < 0 ||
                (ulong)target.PhysicalLength != _tcsmPayloadLength)
            {
                throw Malformed(
                    "The embedded CSM PhysicalLength differs from the TCSM PayloadLength.");
            }

            if (!PatchHashing.IsSupported(target.HashSuite))
            {
                throw new NotSupportedException(
                    $"Unsupported HashSuiteId '{target.HashSuite}'.");
            }

            CspVerificationFailure failures = CspVerificationFailure.None;

            if ((targetResult.Failures &
                (ManifestVerificationFailure.BlockCrc |
                 ManifestVerificationFailure.LogicalTotals |
                 ManifestVerificationFailure.ManifestId |
                 ManifestVerificationFailure.FileDigest)) != 0)
            {
                failures |= CspVerificationFailure.EmbeddedManifest;
            }

            if ((targetResult.Failures & ManifestVerificationFailure.ProfileSemantics) != 0)
            {
                failures |= CspVerificationFailure.ProfileSemantics;
            }

            if (_source.FinalizeDigest() != storedFileDigest)
            {
                failures |= CspVerificationFailure.FileDigest;
            }

            if (failures != CspVerificationFailure.None)
            {
                return new PatchApplyResult(CspApplier.MapFailures(failures), target);
            }

            // Stage D: payload entries against the target manifest.
            var seen = new HashSet<ChunkId>(_entries.Count);

            foreach (PaylEntryMeta entry in _entries)
            {
                cancellationToken.ThrowIfCancellationRequested();

                if (!seen.Add(entry.ChunkId))
                {
                    failures |= CspVerificationFailure.DuplicatePayload;
                    continue;
                }

                if (!_firstTargetIndex.TryGetValue(entry.ChunkId, out int first))
                {
                    failures |= CspVerificationFailure.PayloadNotInTarget;
                    continue;
                }

                // Rule 12 precedes rule 17/18 for the first entry of each target ID.
                if (entry.FirstTargetIndex != (ulong)first)
                {
                    throw Malformed(
                        "A PIDX FirstTargetIndex is not the first occurrence of its ChunkId.");
                }

                int targetLength = _targetRecords[first].Length;
                if (entry.StoredLength > (uint)targetLength ||
                    (entry.Encoding == CspFormat.EncodingRaw && entry.StoredLength != (uint)targetLength))
                {
                    failures |= CspVerificationFailure.PayloadLength;
                }
            }

            if (failures != CspVerificationFailure.None)
            {
                return new PatchApplyResult(CspApplier.MapFailures(failures), target);
            }

            // Stage E: base binding.
            bool dependsOnBase = seen.Count < _firstTargetIndex.Count || _anyDictionaryEntry;

            if (dependsOnBase && _expectedBase is null)
            {
                throw Malformed("The patch depends on a base but holds no BASE section.");
            }

            if (_expectedBase is ManifestId expectedBase &&
                (dependsOnBase || _baseManifest is not null))
            {
                if (_baseManifest is null || _baseContent is null)
                {
                    return new PatchApplyResult(PatchApplyFailure.BaseMismatch, target);
                }

                if (_baseLimitExceeded)
                {
                    return new PatchApplyResult(PatchApplyFailure.ResourceLimit, target);
                }

                if (_baseException is not null)
                {
                    ExceptionDispatchInfo.Throw(_baseException);
                }

                ManifestVerificationResult baseResult = _baseResult
                    ?? throw new InvalidOperationException(
                        "Base manifest verification did not complete.");

                if (baseResult.Manifest.HashSuite != target.HashSuite)
                {
                    return new PatchApplyResult(PatchApplyFailure.BaseMismatch, target);
                }

                if ((baseResult.Failures & ~ManifestVerificationFailure.ProfileSemantics) != 0)
                {
                    return new PatchApplyResult(PatchApplyFailure.BaseManifest, target);
                }

                if (baseResult.Manifest.ManifestId != expectedBase)
                {
                    return new PatchApplyResult(PatchApplyFailure.BaseMismatch, target);
                }
            }

            // Stage F: complete any trailing target records after the last PAYL entry.
            await ResolveWithoutEntryAsync(_targetRecords.Count, cancellationToken)
                .ConfigureAwait(false);

            if (_lockstepException is not null)
            {
                ExceptionDispatchInfo.Throw(_lockstepException);
            }

            if (_lockstepFailure != PatchApplyFailure.None)
            {
                return new PatchApplyResult(_lockstepFailure, target);
            }

            // Stage G: total reconstructed length, then optional re-chunk check.
            if (_writeOffset != target.ContentLength)
            {
                return new PatchApplyResult(PatchApplyFailure.ContentLength, target);
            }

            PendingFile pending = _openOutput();

            bool profileMatches = _effectiveChunkingCheck switch
            {
                ChunkingCheck.Off => true,
                ChunkingCheck.Boundary => _boundary!.Complete(),
                ChunkingCheck.Sequential => await VerifySequentialChunkingAsync(
                    pending.Stream,
                    cancellationToken).ConfigureAwait(false),
                ChunkingCheck.Overlapped => _overlapped is not null
                    ? await CspApplier.CompleteOverlappedAsync(
                        _overlapped,
                        pending,
                        cancellationToken).ConfigureAwait(false)
                    : await VerifySequentialChunkingAsync(
                        pending.Stream,
                        cancellationToken).ConfigureAwait(false),
                _ => throw new InvalidOperationException(
                    $"Unsupported chunking check '{_effectiveChunkingCheck}'."),
            };

            if (!profileMatches)
            {
                return new PatchApplyResult(PatchApplyFailure.ProfileContent, target);
            }

            return new PatchApplyResult(PatchApplyFailure.None, target);
        }

        private void ValidateFoot(ulong trailerFootOffset)
        {
            ReadOnlySpan<byte> foot = _footPayload;

            ulong tcsSectionOffset = BinaryPrimitives.ReadUInt64LittleEndian(foot);
            ulong baseSectionOffset = BinaryPrimitives.ReadUInt64LittleEndian(foot[8..]);
            ulong pidxSectionOffset = BinaryPrimitives.ReadUInt64LittleEndian(foot[16..]);
            ulong firstPaylSectionOffset = BinaryPrimitives.ReadUInt64LittleEndian(foot[24..]);
            ulong paylCount = BinaryPrimitives.ReadUInt64LittleEndian(foot[32..]);
            ulong payloadEntryCount = BinaryPrimitives.ReadUInt64LittleEndian(foot[40..]);
            ulong reserved = BinaryPrimitives.ReadUInt64LittleEndian(foot[48..]);

            if (reserved != 0)
            {
                throw Malformed("The FOOT reserved field must be zero.");
            }

            if (tcsSectionOffset != _tcsmSectionOffset ||
                baseSectionOffset != _baseSectionOffset ||
                pidxSectionOffset != _pidxSectionOffset ||
                firstPaylSectionOffset != _firstPaylSectionOffset ||
                paylCount != _paylCount ||
                payloadEntryCount != (ulong)_entries.Count)
            {
                throw Malformed("The FOOT fields disagree with the observed sections.");
            }

            if (trailerFootOffset != _footSectionOffset)
            {
                throw Malformed("The TRAILER FootSectionOffset does not locate FOOT.");
            }
        }

        private Task<bool> VerifySequentialChunkingAsync(
            Stream output,
            CancellationToken cancellationToken)
        {
            output.Position = 0;

            return CheckChunkingAsync(output, cancellationToken);
        }

        // The verified TCSM already binds its complete record sequence to
        // ManifestId. Recompute that identity with Core on the reconstruction,
        // discarding physical serialization. Optional TCSM metadata can be much
        // larger than the record table and is never needed for this comparison.
        private async Task<bool> CheckChunkingAsync(Stream content, CancellationToken cancellationToken)
        {
            ManifestInfo target = _targetManifestResult!.Manifest;
            var options = new ManifestCreationOptions
            {
                HashSuite = target.HashSuite,
                ProfileId = target.ProfileId,
                IncludeBlockIndex = false,
            };

            Task<ManifestInfo> operation;
            try
            {
                operation = ChunkManifest.CreateAsync(content, Stream.Null, options, cancellationToken);
            }
            catch (NotSupportedException)
            {
                // Core rejects an unregistered profile synchronously. An I/O or
                // decoder failure from the returned operation is never ignored.
                return true;
            }

            ManifestInfo actual = await operation.ConfigureAwait(false);
            return actual.ProfileFingerprint == target.ProfileFingerprint &&
                actual.ChunkCount == target.ChunkCount &&
                actual.ContentLength == target.ContentLength &&
                actual.ManifestId == target.ManifestId;
        }

        private static InvalidDataException Malformed(string message) => new(message);

        private enum Phase
        {
            Start,
            Tcsm,
            Base,
            Payl,
            Optional,
            Pidx,
        }

        private readonly record struct TargetRecord(ChunkId Id, int Length);

        private readonly record struct ResolvedChunk(long Offset, int Length);

        private readonly struct PaylEntryMeta
        {
            internal PaylEntryMeta(
                ChunkId chunkId,
                ulong recordOffset,
                uint storedLength,
                byte encoding,
                byte dictionaryCount,
                ulong firstTargetIndex = 0)
            {
                ChunkId = chunkId;
                RecordOffset = recordOffset;
                StoredLength = storedLength;
                Encoding = encoding;
                DictionaryCount = dictionaryCount;
                FirstTargetIndex = firstTargetIndex;
            }

            internal ChunkId ChunkId { get; }
            internal ulong RecordOffset { get; }
            internal uint StoredLength { get; }
            internal byte Encoding { get; }
            internal byte DictionaryCount { get; }
            internal ulong FirstTargetIndex { get; }

            internal PaylEntryMeta WithFirstTargetIndex(ulong firstTargetIndex) =>
                new(ChunkId, RecordOffset, StoredLength, Encoding, DictionaryCount, firstTargetIndex);
        }
    }
}
