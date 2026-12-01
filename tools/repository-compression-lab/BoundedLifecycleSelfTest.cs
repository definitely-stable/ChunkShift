using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;

namespace ChunkShift.Repository.CompressionLab;

internal static class BoundedLifecycleSelfTest
{
    private static string Sha(byte[] b) => Convert.ToHexStringLower(SHA256.HashData(b));
    private static void Require(bool ok, string why)
    {
        if (!ok) throw new InvalidDataException(why);
    }

    private static byte[][] Fixture()
    {
        var result = new byte[96][];
        for (int i = 0; i < result.Length; i++)
        {
            byte[] data = new byte[16384];
            if (i < 48) Array.Fill(data, (byte)(i + 1));
            else
            {
                byte[] seed = new byte[8];
                BinaryPrimitives.WriteInt32LittleEndian(seed, i);
                for (int j = 0; j < data.Length; j += 32)
                {
                    BinaryPrimitives.WriteInt32LittleEndian(seed.AsSpan(4), j / 32);
                    SHA256.HashData(seed).CopyTo(data, j);
                }
            }
            result[i] = data;
        }
        return result;
    }

    internal static int Run(string output)
    {
        Directory.CreateDirectory(output);
        var fixture = Fixture();
        var rows = new List<object>();
        var negatives = new List<string>();
        foreach (var (name,suite) in new[] { ("sha256",HashSuiteIds.Sha256V1), ("blake3",HashSuiteIds.Blake3256V1) })
        foreach (var (lane,bound,single) in new[] { ("C1",262144,true), ("C2",262144,false), ("C3",1048576,false) })
        {
            string tag = name + "-" + lane;
            string sourceFile = Path.Combine(output,tag+"-source.cslab2");
            IndexedLabPackWriter.Write(sourceFile,suite,bound,single,fixture);
            using var stream = File.OpenRead(sourceFile);
            string sourceSha = Sha(File.ReadAllBytes(sourceFile));
            var source = new CopyThroughSource(stream,suite,sourceSha);
            var keys = source.Groups.SelectMany(g=>g.Chunks).Select(c=>c.Key).ToArray();
            Require(keys.Length == 96 && (!single || source.Groups.Count == 96),"Fixture geometry.");
            foreach (var (schedule,indices) in new (string,int[])[]
            {
                ("all",Enumerable.Range(0,96).ToArray()),
                ("alternating-half",Enumerable.Range(0,96).Where(i=>i%2==0).ToArray()),
                ("empty",[])
            })
            foreach (string policy in new[] {"H","K"})
            {
                string file = tag+"-"+schedule+"-"+policy+".cslab2";
                string path = Path.Combine(output,file);
                string[] live = indices.Select(i=>keys[i]).ToArray();
                var result = BoundedLifecycleRepack.Write(path,stream,suite,sourceSha,live,policy=="K");
                Require(result.TemporaryImages == 0 && result.LiveChunks == live.Length,"Live count.");
                if (live.Length == 0)
                {
                    Require(!File.Exists(path) && result.PhysicalBytes == 0 && result.ImageSha256 is null,
                        "Empty plan produced a file.");
                }
                else
                {
                    using var destStream = File.OpenRead(path);
                    using var dest = new IndexedLabPackReader(destStream,suite);
                    dest.VerifyAll();
                    foreach (int i in indices)
                        Require(dest.Read(keys[i],fixture[i].Length,false).Bytes.AsSpan().SequenceEqual(fixture[i]),
                            "Live restore.");
                    var inventory = new CopyThroughSource(destStream,suite,result.ImageSha256!);
                    var wanted = policy == "H" ? live : source.Groups.Where(g=>g.Chunks.Any(c=>live.Contains(c.Key)))
                        .SelectMany(g=>g.Chunks).Select(c=>c.Key).ToArray();
                    Require(inventory.Groups.SelectMany(g=>g.Chunks).Select(c=>c.Key).SequenceEqual(wanted),
                        "Retained keys.");
                    if (single) Require(result.CopiedGroups == live.Length && result.RewrittenGroups == 0,
                        "C1 large selection coverage.");
                }
                rows.Add(new {suite=name,lane,schedule,policy,file=live.Length==0?null:file,source_sha256=sourceSha,result});
            }
            string rejected=Path.Combine(output,tag+"-rejected");
            void Reject(string label, Action operation)
            {
                try {operation();}
                catch (InvalidDataException)
                {
                    Require(!File.Exists(rejected),"Rejected output left behind.");
                    negatives.Add(tag+":"+label);
                    return;
                }
                throw new InvalidDataException("Unexpected accept: "+label);
            }
            Reject("missing-key",()=>{_=BoundedLifecycleRepack.Write(rejected,stream,suite,sourceSha,[new string('0',64)],false);});
            Reject("duplicate-key",()=>{_=BoundedLifecycleRepack.Write(rejected,stream,suite,sourceSha,[keys[0],keys[0]],false);});
            Reject("wrong-source-digest",()=>{_=BoundedLifecycleRepack.Write(rejected,stream,suite,new string('0',64),[keys[0]],false);});
            File.WriteAllBytes(rejected,[1,2,3]);
            bool denied=false;
            try { _=BoundedLifecycleRepack.Write(rejected,stream,suite,sourceSha,[],false); }
            catch (InvalidDataException) { denied=true; }
            Require(denied && File.ReadAllBytes(rejected).AsSpan().SequenceEqual(new byte[]{1,2,3}),"Existing destination.");
            File.Delete(rejected);
            negatives.Add(tag+":existing-output");
        }
        File.WriteAllText(Path.Combine(output,"result.json"),JsonSerializer.Serialize(new
        {
            phase="A1E1A_BOUNDED_ASSEMBLER_ONLY",rows,negatives
        }));
        return 0;
    }
}
