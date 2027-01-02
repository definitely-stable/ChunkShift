using System.Buffers;
using System.Diagnostics;
using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift;
using ChunkShift.Patching;
using ChunkShift.Primitives;
using Microsoft.Win32.SafeHandles;

namespace ChunkShift.CreateMetaLab;

internal static class Program
{
    private const int DictionaryChunks = 4;
    private const int MaxCandidates = 8;
    private const int SearchRadius = 256 * 1024;
    private const int DictionaryReferenceSize = 32;
    private const int WorkerCount = 2;

    internal static async Task<int> Main(string[] args)
    {
        if (args.Length == 0)
        {
            Console.Error.WriteLine("Usage: ChunkShift.CreateMetaLab <idle|bench-create|bench-fanout> ...");
            return 2;
        }

        string command = args[0];
        return command switch
        {
            "idle" => RunIdle(),
            "bench-create" => await RunBenchCreateAsync(args[1..]).ConfigureAwait(false),
            "bench-fanout" => await RunBenchFanoutAsync(args[1..]).ConfigureAwait(false),
            _ => throw new ArgumentException($"Unknown command '{command}'."),
        };
    }

    private static string Tfm =>
#if NET11_0_OR_GREATER
        "net11.0";
#else
        "net10.0";
#endif

    private static int RunIdle()
    {
        Console.WriteLine(JsonSerializer.Serialize(new
        {
            tfm = Tfm,
            vmHwmBytes = ReadVmHwmBytes(),
        }));
        return 0;
    }

    private static async Task<int> RunBenchCreateAsync(string[] args)
    {
        string basePath = args[0];
        string baseCsmPath = args[1];
        string targetPath = args[2];
        string targetCsmPath = args[3];
        string outPath = args[4];
        bool wrappedBase = args.Contains("--wrapped-base", StringComparer.Ordinal);
        bool wrappedTargetManifest = args.Contains("--wrapped-tm", StringComparer.Ordinal);
        int repeat = 1;
        for (int i = 5; i < args.Length - 1; i++)
        {
            if (args[i] == "--repeat")
            {
                repeat = int.Parse(args[i + 1], CultureInfo.InvariantCulture);
            }
        }

        var wallSamples = new List<double>(repeat);
        var cpuSamples = new List<double>(repeat);
        var allocSamples = new List<long>(repeat);
        long baseReads = 0;
        long baseSeeks = 0;
        long baseBytesRead = 0;
        long tmReads = 0;
        long tmSeeks = 0;
        long tmBytesRead = 0;
        long patchBytes = 0;
        long payloadEntries = 0;
        string patchSha256 = string.Empty;

        for (int iter = 0; iter < repeat; iter++)
        {
            long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
            TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
            var sw = Stopwatch.StartNew();

            CountingReadStream? countingBase = null;
            CountingReadStream? countingTm = null;

            await using var rawTm = new FileStream(targetCsmPath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.SequentialScan);
            Stream tmStream = wrappedTargetManifest ? (countingTm = new CountingReadStream(rawTm)) : rawTm;
            await using var tc = new FileStream(targetPath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.SequentialScan);
            await using var dst = new FileStream(outPath, FileMode.Create, FileAccess.Write, FileShare.None, 65536, FileOptions.Asynchronous);

            PatchInfo info;
            if (basePath == "-")
            {
                info = await ChunkPatch.CreateAsync(tmStream, tc, dst).ConfigureAwait(false);
            }
            else
            {
                await using var bm = new FileStream(baseCsmPath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.SequentialScan);
                await using var rawBase = new FileStream(basePath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.RandomAccess);
                Stream baseStream = wrappedBase ? (countingBase = new CountingReadStream(rawBase)) : rawBase;
                info = await ChunkPatch.CreateAsync(bm, baseStream, tmStream, tc, dst).ConfigureAwait(false);
            }

            await dst.FlushAsync().ConfigureAwait(false);
            sw.Stop();
            TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
            long allocAfter = GC.GetTotalAllocatedBytes(precise: true);

            wallSamples.Add(Math.Round(sw.Elapsed.TotalMilliseconds, 3));
            cpuSamples.Add(Math.Round((cpuAfter - cpuBefore).TotalMilliseconds, 3));
            allocSamples.Add(allocAfter - allocBefore);

            if (iter == repeat - 1)
            {
                baseReads = countingBase?.Reads ?? 0;
                baseSeeks = countingBase?.Seeks ?? 0;
                baseBytesRead = countingBase?.BytesRead ?? 0;
                tmReads = countingTm?.Reads ?? 0;
                tmSeeks = countingTm?.Seeks ?? 0;
                tmBytesRead = countingTm?.BytesRead ?? 0;
                patchBytes = info.PhysicalLength;
                payloadEntries = info.PayloadEntryCount;
            }
        }

        byte[] written = await File.ReadAllBytesAsync(outPath).ConfigureAwait(false);
        patchSha256 = Convert.ToHexString(SHA256.HashData(written)).ToLowerInvariant();
        long baseLen = basePath == "-" ? 0 : new FileInfo(basePath).Length;

        Console.WriteLine(JsonSerializer.Serialize(new
        {
            tfm = Tfm,
            wrappedBase,
            wrappedTargetManifest,
            repeat,
            wallMsSamples = wallSamples,
            wallMsMedian = Median(wallSamples),
            cpuMsSamples = cpuSamples,
            cpuMsMedian = Median(cpuSamples),
            allocBytesSamples = allocSamples,
            allocBytesMedian = MedianLong(allocSamples),
            allocBytesLast = allocSamples[^1],
            vmHwmBytes = ReadVmHwmBytes(),
            patchBytes,
            payloadEntries,
            patchSha256,
            baseReads,
            baseSeeks,
            baseBytesRead,
            baseReadAmplification = baseLen > 0 ? Math.Round((double)baseBytesRead / baseLen, 3) : 0.0,
            targetManifestReads = tmReads,
            targetManifestSeeks = tmSeeks,
            targetManifestBytesRead = tmBytesRead,
        }));
        return 0;
    }

    private static async Task<int> RunBenchFanoutAsync(string[] args)
    {
        // bench-fanout <arm0|arm0-ref|arm1|arm2> <targetPath> <targetCsm> <outDir> <b1Path> <b1Csm> ... [--negative-controls]
        string arm = args[0];
        string targetPath = args[1];
        string targetCsmPath = args[2];
        string outDir = args[3];
        bool runNegativeControls = args.Contains("--negative-controls", StringComparer.Ordinal);
        Directory.CreateDirectory(outDir);

        var bases = new List<(string BasePath, string BaseCsmPath)>();
        for (int i = 4; i + 1 < args.Length; i += 2)
        {
            if (args[i].StartsWith("--", StringComparison.Ordinal))
            {
                break;
            }

            bases.Add((args[i], args[i + 1]));
        }

        string backendVersion = LabZstdEncoder.BackendVersion;
        var cache = new LabMemoCache(LabMemoCache.DefaultPolicyFingerprint, backendVersion);
        var perBase = new List<object>();

        long allocBefore = GC.GetTotalAllocatedBytes(precise: true);
        TimeSpan cpuBefore = Process.GetCurrentProcess().TotalProcessorTime;
        var totalSw = Stopwatch.StartNew();

        for (int i = 0; i < bases.Count; i++)
        {
            (string basePath, string baseCsmPath) = bases[i];
            string outPatch = Path.Combine(outDir, $"{arm}_b{i + 1}_to_t.csp");
            var sw = Stopwatch.StartNew();
            long patchLen;

            if (arm == "arm0")
            {
                await using var bm = new FileStream(baseCsmPath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.SequentialScan);
                await using var bc = new FileStream(basePath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.RandomAccess);
                await using var tm = new FileStream(targetCsmPath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.SequentialScan);
                await using var tc = new FileStream(targetPath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.SequentialScan);
                await using var dst = new FileStream(outPatch, FileMode.Create, FileAccess.Write, FileShare.None, 65536, FileOptions.Asynchronous);
                PatchInfo info = await ChunkPatch.CreateAsync(bm, bc, tm, tc, dst).ConfigureAwait(false);
                patchLen = info.PhysicalLength;
            }
            else
            {
                bool usePlainCache = arm is "arm1" or "arm2";
                bool useDictCache = arm == "arm2";
                patchLen = await CreateFanoutPatchAsync(
                    basePath,
                    baseCsmPath,
                    targetPath,
                    targetCsmPath,
                    outPatch,
                    usePlainCache ? cache : null,
                    useDictCache).ConfigureAwait(false);
            }

            sw.Stop();
            byte[] patchBytes = await File.ReadAllBytesAsync(outPatch).ConfigureAwait(false);
            string sha = Convert.ToHexString(SHA256.HashData(patchBytes)).ToLowerInvariant();
            perBase.Add(new
            {
                baseIndex = i + 1,
                wallMs = Math.Round(sw.Elapsed.TotalMilliseconds, 2),
                patchBytes = patchLen,
                patchSha256 = sha,
                patchPath = outPatch,
            });
        }

        totalSw.Stop();
        TimeSpan cpuAfter = Process.GetCurrentProcess().TotalProcessorTime;
        long allocAfter = GC.GetTotalAllocatedBytes(precise: true);

        // Verify all emitted patches apply cleanly via ChunkPatch.ApplyAsync
        byte[] expectedTargetBytes = await File.ReadAllBytesAsync(targetPath).ConfigureAwait(false);
        string expectedTargetSha = Convert.ToHexString(SHA256.HashData(expectedTargetBytes)).ToLowerInvariant();
        for (int i = 0; i < bases.Count; i++)
        {
            string outPatch = Path.Combine(outDir, $"{arm}_b{i + 1}_to_t.csp");
            await VerifyApplyAsync(outPatch, bases[i].BasePath, bases[i].BaseCsmPath, expectedTargetSha).ConfigureAwait(false);
        }

        // Optional negative controls on arm2 (last base v5 -> v6)
        object? negativeControls = null;
        if (runNegativeControls && arm == "arm2" && bases.Count > 0)
        {
            (string bPath, string bCsmPath) = bases[^1];
            string cleanPatchPath = Path.Combine(outDir, $"{arm}_b{bases.Count}_to_t.csp");
            string cleanSha = Convert.ToHexString(SHA256.HashData(await File.ReadAllBytesAsync(cleanPatchPath).ConfigureAwait(false))).ToLowerInvariant();

            negativeControls = await RunNegativeControlsAsync(
                cache,
                bPath,
                bCsmPath,
                targetPath,
                targetCsmPath,
                outDir,
                cleanSha,
                expectedTargetSha).ConfigureAwait(false);
        }

        long totalPatchBytes = 0;
        for (int i = 0; i < bases.Count; i++)
        {
            totalPatchBytes += new FileInfo(Path.Combine(outDir, $"{arm}_b{i + 1}_to_t.csp")).Length;
        }

        long totalInputBytes = new FileInfo(targetPath).Length;
        foreach ((string bp, _) in bases)
        {
            totalInputBytes += new FileInfo(bp).Length;
        }

        Console.WriteLine(JsonSerializer.Serialize(new
        {
            tfm = Tfm,
            arm,
            backendVersion,
            policyFingerprint = LabMemoCache.DefaultPolicyFingerprint,
            baseCount = bases.Count,
            totalWallMs = Math.Round(totalSw.Elapsed.TotalMilliseconds, 2),
            totalCpuMs = Math.Round((cpuAfter - cpuBefore).TotalMilliseconds, 2),
            allocBytes = allocAfter - allocBefore,
            vmHwmBytes = ReadVmHwmBytes(),
            totalPatchBytes,
            totalInputBytes,
            plainHits = cache.PlainHits,
            plainMisses = cache.PlainMisses,
            dictHits = cache.DictHits,
            dictMisses = cache.DictMisses,
            corruptFallbacks = cache.CorruptFallbacks,
            cachePlainEntries = cache.PlainEntryCount,
            cacheDictEntries = cache.DictEntryCount,
            cacheMetadataOnlyBytes = cache.MetadataOnlyBytes,
            cacheTotalBytes = cache.TotalCacheBytes,
            cacheMetadataOverheadPctOfInput = Math.Round(100.0 * cache.MetadataOnlyBytes / totalInputBytes, 4),
            cacheTotalOverheadPctOfInput = Math.Round(100.0 * cache.TotalCacheBytes / totalInputBytes, 4),
            cacheMetadataOverheadPctOfPatches = totalPatchBytes > 0 ? Math.Round(100.0 * cache.MetadataOnlyBytes / totalPatchBytes, 4) : 0.0,
            perBase,
            negativeControls,
        }));
        return 0;
    }

    private static async Task<object> RunNegativeControlsAsync(
        LabMemoCache populatedCache,
        string basePath,
        string baseCsmPath,
        string targetPath,
        string targetCsmPath,
        string outDir,
        string expectedPatchSha,
        string expectedTargetSha)
    {
        // Control 1: Corrupt cached frame bytes
        LabMemoCache c1 = populatedCache.CloneWithPolicy(populatedCache.PolicyFingerprint, populatedCache.BackendVersion);
        int corruptedFrames = c1.CorruptAllFramesInPlace();
        string p1 = Path.Combine(outDir, "neg_corrupt_frame.csp");
        _ = await CreateFanoutPatchAsync(basePath, baseCsmPath, targetPath, targetCsmPath, p1, c1, useDictCache: true).ConfigureAwait(false);
        string sha1 = Convert.ToHexString(SHA256.HashData(await File.ReadAllBytesAsync(p1).ConfigureAwait(false))).ToLowerInvariant();
        await VerifyApplyAsync(p1, basePath, baseCsmPath, expectedTargetSha).ConfigureAwait(false);

        // Control 2: Corrupt cached entry digest
        LabMemoCache c2 = populatedCache.CloneWithPolicy(populatedCache.PolicyFingerprint, populatedCache.BackendVersion);
        int corruptedDigests = c2.CorruptAllDigestsInPlace();
        string p2 = Path.Combine(outDir, "neg_corrupt_digest.csp");
        _ = await CreateFanoutPatchAsync(basePath, baseCsmPath, targetPath, targetCsmPath, p2, c2, useDictCache: true).ConfigureAwait(false);
        string sha2 = Convert.ToHexString(SHA256.HashData(await File.ReadAllBytesAsync(p2).ConfigureAwait(false))).ToLowerInvariant();
        await VerifyApplyAsync(p2, basePath, baseCsmPath, expectedTargetSha).ConfigureAwait(false);

        // Control 3: Stale / mutated dict keys
        LabMemoCache c3 = populatedCache.CloneWithPolicy(populatedCache.PolicyFingerprint, populatedCache.BackendVersion);
        int mutatedKeys = c3.MutateAllKeysInPlace();
        string p3 = Path.Combine(outDir, "neg_stale_key.csp");
        _ = await CreateFanoutPatchAsync(basePath, baseCsmPath, targetPath, targetCsmPath, p3, c3, useDictCache: true).ConfigureAwait(false);
        string sha3 = Convert.ToHexString(SHA256.HashData(await File.ReadAllBytesAsync(p3).ConfigureAwait(false))).ToLowerInvariant();
        await VerifyApplyAsync(p3, basePath, baseCsmPath, expectedTargetSha).ConfigureAwait(false);

        // Control 4: Policy / backend version mismatch
        LabMemoCache c4 = populatedCache.CloneWithPolicy(
            LabMemoCache.DefaultPolicyFingerprint + ":stale-policy",
            populatedCache.BackendVersion + "-other");
        string p4 = Path.Combine(outDir, "neg_policy_mismatch.csp");
        _ = await CreateFanoutPatchAsync(basePath, baseCsmPath, targetPath, targetCsmPath, p4, c4, useDictCache: true).ConfigureAwait(false);
        string sha4 = Convert.ToHexString(SHA256.HashData(await File.ReadAllBytesAsync(p4).ConfigureAwait(false))).ToLowerInvariant();
        await VerifyApplyAsync(p4, basePath, baseCsmPath, expectedTargetSha).ConfigureAwait(false);

        return new
        {
            corruptFrame = new
            {
                corruptedEntries = corruptedFrames,
                corruptFallbacks = c1.CorruptFallbacks,
                hits = c1.PlainHits + c1.DictHits,
                byteIdentical = sha1 == expectedPatchSha,
                patchPath = p1,
            },
            corruptDigest = new
            {
                corruptedEntries = corruptedDigests,
                corruptFallbacks = c2.CorruptFallbacks,
                hits = c2.PlainHits + c2.DictHits,
                byteIdentical = sha2 == expectedPatchSha,
                patchPath = p2,
            },
            staleKey = new
            {
                mutatedDictKeys = mutatedKeys,
                dictHits = c3.DictHits,
                dictMisses = c3.DictMisses,
                byteIdentical = sha3 == expectedPatchSha,
                patchPath = p3,
            },
            policyBackendMismatch = new
            {
                hits = c4.PlainHits + c4.DictHits,
                misses = c4.PlainMisses + c4.DictMisses,
                byteIdentical = sha4 == expectedPatchSha,
                patchPath = p4,
            },
        };
    }

    private sealed record BaseRec(long Offset, int Length, ChunkId Id);

    private static async Task<long> CreateFanoutPatchAsync(
        string basePath,
        string baseCsmPath,
        string targetPath,
        string targetCsmPath,
        string outPath,
        LabMemoCache? cache,
        bool useDictCache)
    {
        var baseRecords = new List<BaseRec>();
        var baseIds = new HashSet<ChunkId>();
        ManifestInfo baseInfo;
        await using (var fs = File.OpenRead(baseCsmPath))
        await using (var reader = await ManifestReader.OpenAsync(fs).ConfigureAwait(false))
        {
            var batch = new ChunkInfo[256];
            int count;
            while ((count = await reader.ReadAsync(batch).ConfigureAwait(false)) != 0)
            {
                for (int i = 0; i < count; i++)
                {
                    baseRecords.Add(new BaseRec(batch[i].Offset, batch[i].Length, batch[i].Id));
                    _ = baseIds.Add(batch[i].Id);
                }
            }

            baseInfo = reader.VerificationResult!.Manifest;
        }

        var targetRecords = new List<ChunkInfo>();
        await using (var fs = File.OpenRead(targetCsmPath))
        await using (var reader = await ManifestReader.OpenAsync(fs).ConfigureAwait(false))
        {
            var batch = new ChunkInfo[256];
            int count;
            while ((count = await reader.ReadAsync(batch).ConfigureAwait(false)) != 0)
            {
                for (int i = 0; i < count; i++)
                {
                    targetRecords.Add(batch[i]);
                }
            }
        }

        byte[] targetManifestBytes = await File.ReadAllBytesAsync(targetCsmPath).ConfigureAwait(false);
        var missing = new List<(ChunkInfo Chunk, byte[] Bytes)>();
        var emitted = new HashSet<ChunkId>();

        await using (var tc = new FileStream(targetPath, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.Asynchronous | FileOptions.SequentialScan))
        {
            foreach (ChunkInfo chunk in targetRecords)
            {
                byte[] bytes = new byte[chunk.Length];
                await tc.ReadExactlyAsync(bytes).ConfigureAwait(false);
                if (LabCspEmitter.HashBlake3(bytes) != chunk.Id.Value)
                {
                    throw new InvalidDataException($"Target chunk {chunk.Index} hash mismatch.");
                }

                if (baseIds.Contains(chunk.Id) || !emitted.Add(chunk.Id))
                {
                    continue;
                }

                missing.Add((chunk, bytes));
            }
        }

        var results = new LabPaylEntry[missing.Count];
        using SafeFileHandle baseHandle = File.OpenHandle(
            basePath,
            FileMode.Open,
            FileAccess.Read,
            FileShare.Read,
            FileOptions.RandomAccess);

        int nextIdx = -1;
        var workers = new Task[WorkerCount];
        for (int w = 0; w < WorkerCount; w++)
        {
            workers[w] = Task.Run(() =>
            {
                using var encoder = new LabZstdEncoder(level: 19);
                byte[] candidateBuf = ArrayPool<byte>.Shared.Rent(LabZstdEnvelope.MaximumDictionaryBytes);
                byte[] bestDictBuf = ArrayPool<byte>.Shared.Rent(LabZstdEnvelope.MaximumDictionaryBytes);
                ChunkId[] dictKeyScratch = new ChunkId[DictionaryChunks];

                try
                {
                    while (true)
                    {
                        int idx = Interlocked.Increment(ref nextIdx);
                        if (idx >= missing.Count)
                        {
                            break;
                        }

                        (ChunkInfo chunk, byte[] targetBytes) = missing[idx];
                        results[idx] = ChooseEntry(
                            encoder,
                            baseRecords,
                            baseHandle,
                            chunk,
                            targetBytes,
                            cache,
                            useDictCache,
                            ref candidateBuf,
                            ref bestDictBuf,
                            dictKeyScratch);
                    }
                }
                finally
                {
                    ArrayPool<byte>.Shared.Return(candidateBuf);
                    ArrayPool<byte>.Shared.Return(bestDictBuf);
                }
            });
        }

        await Task.WhenAll(workers).ConfigureAwait(false);
        return await LabCspEmitter.WritePatchAsync(
            outPath,
            targetManifestBytes,
            baseInfo.ManifestId,
            results,
            CancellationToken.None).ConfigureAwait(false);
    }

    private static LabPaylEntry ChooseEntry(
        LabZstdEncoder encoder,
        List<BaseRec> baseRecords,
        SafeFileHandle baseHandle,
        ChunkInfo targetChunk,
        byte[] targetBytes,
        LabMemoCache? cache,
        bool useDictCache,
        ref byte[] candidateBuf,
        ref byte[] bestDictBuf,
        ChunkId[] dictKeyScratch)
    {
        byte bestEncoding = 0;
        byte[] bestStored = targetBytes;
        int bestCost = targetBytes.Length;
        bool haveDict = false;
        int bestStart = 0;
        int bestCount = 0;
        bool bestDictVerifiedByCache = false;

        // 1. Plain zstd L19 trial (optionally memoized across bases)
        byte[] plainFrame;
        if (cache is not null && cache.TryGetPlain(targetChunk.Id, targetBytes.Length, out byte[] cachedPlain))
        {
            plainFrame = cachedPlain;
        }
        else
        {
            ReadOnlySpan<byte> encoded = encoder.Encode(targetBytes, ReadOnlyMemory<byte>.Empty);
            plainFrame = encoded.ToArray();
            cache?.PutPlain(targetChunk.Id, plainFrame);
        }

        if (plainFrame.Length < bestCost)
        {
            bestEncoding = 1;
            bestStored = plainFrame;
            bestCost = plainFrame.Length;
        }

        // 2. Exhaustive D15 dictionary candidates (optionally memoized by (TargetChunkId, BaseDictChunkIds, Policy, Backend))
        List<int> starts = FindCandidateStarts(baseRecords, targetChunk.Offset);
        foreach (int start in starts)
        {
            if (!TryMeasureCandidate(baseRecords, start, out int count, out int dictLength))
            {
                continue;
            }

            for (int k = 0; k < count; k++)
            {
                dictKeyScratch[k] = baseRecords[start + k].Id;
            }

            ReadOnlySpan<ChunkId> dictIdsSpan = dictKeyScratch.AsSpan(0, count);

            if (useDictCache && cache is not null &&
                cache.TryGetDict(targetChunk.Id, dictIdsSpan, targetBytes.Length, out byte[] cachedDictFrame))
            {
                int cachedCost = cachedDictFrame.Length + (count * DictionaryReferenceSize);
                if (cachedCost < bestCost)
                {
                    bestCost = cachedCost;
                    bestEncoding = 1;
                    bestStored = cachedDictFrame;
                    haveDict = true;
                    bestStart = start;
                    bestCount = count;
                    bestDictVerifiedByCache = true;
                }

                continue;
            }

            long runStart = baseRecords[start].Offset;
            ReadExactlyRandomAccess(baseHandle, runStart, candidateBuf.AsSpan(0, dictLength));
            if (!LabZstdEnvelope.IsUsableDictionary(candidateBuf.AsSpan(0, dictLength)))
            {
                continue;
            }

            ReadOnlySpan<byte> dictFrame = encoder.Encode(targetBytes, candidateBuf.AsMemory(0, dictLength));
            if (useDictCache && cache is not null)
            {
                cache.PutDict(targetChunk.Id, dictIdsSpan, dictFrame);
            }

            int cost = dictFrame.Length + (count * DictionaryReferenceSize);
            if (cost < bestCost)
            {
                bestCost = cost;
                bestEncoding = 1;
                bestStored = dictFrame.ToArray();
                (candidateBuf, bestDictBuf) = (bestDictBuf, candidateBuf);
                haveDict = true;
                bestStart = start;
                bestCount = count;
                bestDictVerifiedByCache = false;
            }
        }

        if (!haveDict)
        {
            return new LabPaylEntry(targetChunk.Id, checked((ulong)targetChunk.Index), bestEncoding, [], bestStored);
        }

        // Verify the chosen dictionary chunks against baseContent (never skip base verification!)
        if (bestDictVerifiedByCache)
        {
            _ = TryMeasureCandidate(baseRecords, bestStart, out _, out int chosenLen);
            ReadExactlyRandomAccess(baseHandle, baseRecords[bestStart].Offset, bestDictBuf.AsSpan(0, chosenLen));
        }

        var chosenIds = new ChunkId[bestCount];
        int verified = 0;
        for (int k = 0; k < bestCount; k++)
        {
            BaseRec rec = baseRecords[bestStart + k];
            if (LabCspEmitter.HashBlake3(bestDictBuf.AsSpan(verified, rec.Length)) != rec.Id.Value)
            {
                throw new InvalidDataException("Base content does not match base manifest for chosen dictionary chunk.");
            }

            chosenIds[k] = rec.Id;
            verified += rec.Length;
        }

        return new LabPaylEntry(targetChunk.Id, checked((ulong)targetChunk.Index), bestEncoding, chosenIds, bestStored);
    }

    private static void ReadExactlyRandomAccess(SafeFileHandle handle, long offset, Span<byte> destination)
    {
        int written = 0;
        while (written < destination.Length)
        {
            int read = RandomAccess.Read(handle, destination[written..], offset + written);
            if (read == 0)
            {
                throw new InvalidDataException("Base content ended early.");
            }

            written += read;
        }
    }

    private static bool TryMeasureCandidate(List<BaseRec> records, int start, out int count, out int length)
    {
        count = Math.Min(DictionaryChunks, records.Count - start);
        long total = 0;
        for (int i = start; i < start + count; i++)
        {
            total += records[i].Length;
        }

        length = total > LabZstdEnvelope.MaximumDictionaryBytes ? 0 : (int)total;
        return total <= LabZstdEnvelope.MaximumDictionaryBytes;
    }

    private static List<int> FindCandidateStarts(List<BaseRec> records, long targetOffset)
    {
        var starts = new List<int>(MaxCandidates);
        int windowStart = FirstAtOrAbove(records, targetOffset - SearchRadius);
        int windowEnd = FirstAtOrAbove(records, targetOffset + SearchRadius + 1);
        int right = FirstAtOrAbove(records, targetOffset);
        int left = right - 1;

        while (starts.Count < MaxCandidates && (left >= windowStart || right < windowEnd))
        {
            bool takeLeft = left >= windowStart &&
                (right >= windowEnd || targetOffset - records[left].Offset <= records[right].Offset - targetOffset);
            starts.Add(takeLeft ? left-- : right++);
        }

        return starts;
    }

    private static int FirstAtOrAbove(List<BaseRec> records, long value)
    {
        int low = 0;
        int high = records.Count;
        while (low < high)
        {
            int mid = (low + high) >>> 1;
            if (records[mid].Offset < value)
            {
                low = mid + 1;
            }
            else
            {
                high = mid;
            }
        }

        return low;
    }

    private static async Task VerifyApplyAsync(
        string patchPath,
        string basePath,
        string baseCsmPath,
        string expectedTargetSha)
    {
        string tempOut = patchPath + ".verified.tmp";
        try
        {
            await using var p = File.OpenRead(patchPath);
            await using var bm = File.OpenRead(baseCsmPath);
            await using var bc = File.OpenRead(basePath);
            PatchApplyResult apply = await ChunkPatch.ApplyAsync(p, bm, bc, tempOut).ConfigureAwait(false);
            if (!apply.IsApplied)
            {
                throw new InvalidDataException($"Apply failed for {patchPath}: {apply.Failures}");
            }

            string actualSha = Convert.ToHexString(SHA256.HashData(await File.ReadAllBytesAsync(tempOut).ConfigureAwait(false))).ToLowerInvariant();
            if (actualSha != expectedTargetSha)
            {
                throw new InvalidDataException($"Applied target SHA mismatch for {patchPath}.");
            }
        }
        finally
        {
            if (File.Exists(tempOut))
            {
                File.Delete(tempOut);
            }
        }
    }

    private static long ReadVmHwmBytes()
    {
        foreach (string line in File.ReadLines("/proc/self/status"))
        {
            if (line.StartsWith("VmHWM:", StringComparison.Ordinal))
            {
                string[] parts = line.Split(' ', StringSplitOptions.RemoveEmptyEntries);
                return long.Parse(parts[1], CultureInfo.InvariantCulture) * 1024L;
            }
        }

        return -1;
    }

    private static double Median(List<double> values)
    {
        double[] sorted = [.. values];
        Array.Sort(sorted);
        return sorted[sorted.Length / 2];
    }

    private static long MedianLong(List<long> values)
    {
        long[] sorted = [.. values];
        Array.Sort(sorted);
        return sorted[sorted.Length / 2];
    }
}
