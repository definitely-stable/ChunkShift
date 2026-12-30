using System.Diagnostics;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace ChunkShift.Repository.PackV1Bench;

internal static class Program
{
    internal sealed record Host(string Runtime, string Os, string Architecture, string Engine, int Cpus,
        string Crc, long Frequency, long TimestampCost);
    internal sealed record Report(Host Host, DirectoryControls.Observation[]? Micro, Workloads.Prepared? Workloads,
        PathBench.Result? Path = null);

    internal static async Task Main(string[] args)
    {
        Require(args.Length >= 3, "Use run.py to select a benchmark lane");
        bool smoke = args[0] == "smoke";
        Require(smoke || args[0] == "full", "Invalid mode");
        var host = new Host(RuntimeInformation.FrameworkDescription, RuntimeInformation.OSDescription,
            RuntimeInformation.ProcessArchitecture.ToString(), RuntimeFeature.IsDynamicCodeSupported ? "jit" : "aot",
            Environment.ProcessorCount, RawPackCrc32C.AcceleratedBackend, Stopwatch.Frequency, Clock.Cost);
        Report result = args[1] switch
        {
            "micro" when args.Length == 3 && args[2] is "forward" or "reverse" =>
                new(host, DirectoryControls.Measure(smoke, args[2] == "reverse"), null),
            "prepare" when args.Length == 5 =>
                new(host, null, await Workloads.PrepareAsync(args[2], args[3], args[4], smoke)),
            "path" when args.Length == 9 && args[7] is "forward" or "reverse" =>
                new(host, null, null, await PathBench.RunAsync(args[2], args[3], args[4],
                    int.Parse(args[5], System.Globalization.CultureInfo.InvariantCulture), args[6],
                    args[7] == "reverse", smoke || args[6].EndsWith("size", StringComparison.Ordinal), args[8])),
            _ => throw new ArgumentException("Expected micro, prepare or path")
        };
        Console.WriteLine(JsonSerializer.Serialize(result, Schema.Default.Report));
    }

    internal static void Require(bool good, string description)
    {
        if (!good) throw new InvalidDataException(description);
    }
}

[JsonSerializable(typeof(Program.Report))]
[JsonSourceGenerationOptions(DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull)]
internal sealed partial class Schema : JsonSerializerContext;
