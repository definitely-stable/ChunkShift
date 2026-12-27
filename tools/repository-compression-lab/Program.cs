namespace ChunkShift.Repository.CompressionLab;

internal static class Program
{
    private static async Task<int> Main(string[] args)
    {
        if (args is ["--compression-a1e1b", var physicalSuite, var physicalPlan, var physicalSource, var physicalOutput])
        {
            try
            {
                return await CompressionA1EPhysical.RunAsync(physicalSuite, physicalPlan, physicalSource, physicalOutput).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a1e1a", var assemblerOutput])
        {
            try
            {
                return BoundedLifecycleSelfTest.Run(assemblerOutput);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a1e-trace", var traceSuite, var traceSource, var traceHash, var traceParent])
        {
            try
            {
                return await CompressionA1ETrace.RunAsync(traceSuite, traceSource, traceHash, traceParent).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a1d", var liveOutput])
        {
            try
            {
                return CompressionA1D.Run(liveOutput);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a1c", var repackOutput])
        {
            try
            {
                return CompressionA1C.Run(repackOutput);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a1b-selftest", var selfTestOutput])
        {
            try
            {
                return IndexedLabPackSelfTest.Run(selfTestOutput);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a1b", var indexedSuite, var indexedSource, var indexedHash, var indexedParent])
        {
            try
            {
                return await CompressionA1B.RunAsync(indexedSuite, indexedSource, indexedHash, indexedParent).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a1a", var output])
        {
            try
            {
                return CompressionA1.Run(output);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a2-real-prepare", var prepSuite, var prepPlan, var prepSource, var prepOutput])
        {
            try
            {
                return await CompressionA2RealRead.PrepareAsync(prepSuite, prepPlan, prepSource, prepOutput).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a2-real-read", var realSuite, var realLane, var realMode, var realKind, var realPlan, var realImage, var realHash])
        {
            try
            {
                return await CompressionA2RealRead.ReadAsync(realSuite, realLane, realMode, realKind, realPlan, realImage, realHash).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a2-reuse-read", var reuseSuite, var reuseLane, var reuseMode, var reuseKind, var reusePlan, var reuseImage, var reuseHash])
        {
            try
            {
                return await CompressionA2RealRead.ReadAsync(reuseSuite, reuseLane, reuseMode, reuseKind, reusePlan, reuseImage, reuseHash, true).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a2-crc-read", var crcSuite, var crcLane, var crcMode, var crcKind, var crcPlan, var crcImage, var crcHash])
        {
            try
            {
                return await CompressionA2RealRead.ReadAsync(crcSuite, crcLane, crcMode, crcKind, crcPlan, crcImage, crcHash, true, false, true).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a2-crc-selftest", var crcOutput])
        {
            try
            {
                return await CrcAccelerationSelfTest.RunAsync(crcOutput).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a2-profile-read", var profileSuite, var profileLane, var profileMode, var profileKind, var profilePlan, var profileImage, var profileHash])
        {
            try
            {
                return await CompressionA2RealRead.ReadAsync(profileSuite, profileLane, profileMode, profileKind, profilePlan, profileImage, profileHash, true, true).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a2-reuse-selftest", var reuseOutput])
        {
            try
            {
                return ReusableReaderSelfTest.Run(reuseOutput);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a24d", var a24dOutput])
        {
            try
            {
                return await CompressionA24d.RunAsync(a24dOutput).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-comp002", var comp002Output])
        {
            try
            {
                return await CompressionComp002.RunAsync(comp002Output).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a24d-selftest", var a24dSelfTestOutput])
        {
            try
            {
                return await A24dSelfTest.RunAsync(a24dSelfTestOutput).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is ["--compression-a2-calibration", var fixture, var measureSuite, var measureLane, var measureOutput])
        {
            try
            {
                return await CompressionA2Calibration.RunAsync(fixture, measureSuite, measureLane, measureOutput).ConfigureAwait(false);
            }
            catch (Exception failure)
            {
                Console.Error.WriteLine(failure);
                return 1;
            }
        }
        if (args is not ["--compression-a0", var suite, var source, var sha256, var parent])
        {
            Console.Error.WriteLine("Usage: --compression-a0 sha256|blake3 source expectedSha256 privateParent");
            return 2;
        }
        try
        {
            return await CompressionA0.RunAsync(suite, source, sha256, parent).ConfigureAwait(false);
        }
        catch (Exception failure)
        {
            Console.Error.WriteLine(failure);
            return 1;
        }
    }
}
