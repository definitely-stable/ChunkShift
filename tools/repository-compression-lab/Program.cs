namespace ChunkShift.Repository.CompressionLab;

internal static class Program
{
    private static async Task<int> Main(string[] args)
    {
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
