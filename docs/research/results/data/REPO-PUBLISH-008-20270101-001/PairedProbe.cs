// Diagnostic only. Load the unchanged REPO-PUBLISH-007 worker twice in
// one process. Keep each Repository assembly and its static state isolated.
using System;
using System.IO;
using System.Reflection;
using System.Runtime.Loader;

internal sealed class PairedProbe(string directory) : AssemblyLoadContext
{
    protected override Assembly? Load(AssemblyName name) =>
        name.Name is "ChunkShift.Repository" or "ChunkShift" or "Blake3" or "ZstdSharp"
            ? LoadFromAssemblyPath(Path.Combine(directory, name.Name + ".dll"))
            : null;

    private Action<string[]> Entry() => LoadFromAssemblyPath(
        Path.Combine(directory, "ChunkShift.Repository.PackLab.dll"))
        .EntryPoint!.CreateDelegate<Action<string[]>>();

    public static void Main(string[] args)
    {
        if (args.Length != 6) throw new ArgumentException("Expected two workers, G1 path and three pins.");
        var original = new PairedProbe(args[0]).Entry();
        var candidate = new PairedProbe(args[1]).Entry();
        string[] input = ["admit", args[2], "16777224", args[3], args[4], args[5]];
        foreach (char lane in "AB" + "ABBABAAB")
        {
            GC.Collect(2, GCCollectionMode.Forced, blocking: true, compacting: true);
            Console.Error.WriteLine(lane);
            (lane == 'A' ? original : candidate)(input);
        }
    }
}
