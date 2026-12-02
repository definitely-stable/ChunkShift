using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

internal static class ReusableReaderSelfTest
{
    private static void Require(bool ok, string why)
    {
        if (!ok) throw new InvalidDataException(why);
    }

    internal static int Run(string output)
    {
        Directory.CreateDirectory(output);
        var labels = new List<string>();
        var rows = new List<object>();
        foreach (var (name,suite) in new[] { ("sha256",HashSuiteIds.Sha256V1), ("blake3",HashSuiteIds.Blake3256V1) })
        {
            byte[] entropy = new byte[262144];
            byte[] seed = new byte[4];
            for (int i=0;i<entropy.Length;i+=32)
            {
                BinaryPrimitives.WriteInt32LittleEndian(seed,i/32);
                SHA256.HashData(seed).CopyTo(entropy,i);
            }
            byte[][] data = [new byte[262144], entropy, Enumerable.Repeat((byte)19,16384).ToArray(),
                Enumerable.Repeat((byte)71,65536).ToArray()];
            string[] keys = data.Select(bytes =>
            {
                using var digest = new ChunkDigest(suite);
                digest.Append(bytes);
                return digest.Finish().Value.ToHexLower();
            }).ToArray();
            string path=Path.Combine(output,name+"-reuse.cslab2");
            IndexedLabPackWriter.Write(path,suite,262144,true,data);
            byte[] image=File.ReadAllBytes(path);
            int gs=checked((int)BinaryPrimitives.ReadInt64LittleEndian(image.AsSpan(40)));
            int[] offsets=Enumerable.Range(0,data.Length).Select(i=>checked((int)BinaryPrimitives.ReadInt64LittleEndian(image.AsSpan(gs+32*i)))).ToArray();
            Require(BinaryPrimitives.ReadInt32LittleEndian(image.AsSpan(gs+24))==1 &&
                BinaryPrimitives.ReadInt32LittleEndian(image.AsSpan(gs+32+24))==0,"Mixed encoding witness.");
            using var aStream=new MemoryStream((byte[])image.Clone(),writable:true);
            using var bStream=new MemoryStream((byte[])image.Clone(),writable:true);
            using var a=new IndexedLabPackReader(aStream,suite);
            using var b=new IndexedLabPackReader(bStream,suite,true);
            Require(a.PayloadScratchBytes==0 && b.PayloadScratchBytes is >0 and <=524288,"Workspace bound.");
            void Reject(string label,Action operation)
            {
                try {operation();}
                catch(Exception e) when(e is InvalidDataException or EndOfStreamException)
                {
                    labels.Add(name+":"+label);return;
                }
                throw new InvalidDataException("Unexpected accept: "+label);
            }
            Reject("before-verify",()=>{_=b.Read(keys[0],data[0].Length,false);});
            a.VerifyAll();b.VerifyAll();
            int checkedReads=0;
            void Compare(int i,bool cache)
            {
                var old=a.Read(keys[i],data[i].Length,cache);
                var next=b.Read(keys[i],data[i].Length,cache);
                Require(old.Fetched==next.Fetched && old.Decoded==next.Decoded &&
                    old.Bytes.AsSpan().SequenceEqual(data[i]) && next.Bytes.AsSpan().SequenceEqual(data[i]),"Reader equivalence.");
                // Caller-owned arrays may be mutated without affecting cache.
                next.Bytes[0]^=255;
                checkedReads++;
            }
            foreach(var (i,cache) in new (int,bool)[]{(0,true),(0,true),(1,false),(0,true),(2,true),(3,false),
                (2,true),(3,true),(1,true),(0,false),(1,true),(2,false)})
                Compare(i,cache);
            a.ClearCache();b.ClearCache();Compare(0,true);Compare(0,true);
            Reject("wrong-length",()=>{_=b.Read(keys[0],data[0].Length-1,false);});
            Reject("missing-key",()=>{_=b.Read(new string('f',64),1,false);});
            // Fail a cache miss after it has started overwriting the workspace.
            bStream.Position=offsets[1];bStream.WriteByte((byte)(image[offsets[1]]^1));
            Reject("corrupt-cache-miss",()=>{_=b.Read(keys[1],data[1].Length,true);});
            var reread=b.Read(keys[0],data[0].Length,true);
            Require(reread.Fetched>0 && reread.Bytes.AsSpan().SequenceEqual(data[0]),"Failed miss retained stale cache.");
            bStream.Position=offsets[1];bStream.WriteByte(image[offsets[1]]);
            a.ClearCache();b.ClearCache();Compare(1,true);
            bStream.Position=offsets[0];bStream.WriteByte((byte)(image[offsets[0]]^1));
            Reject("corrupt-no-cache",()=>{_=b.Read(keys[0],data[0].Length,false);});
            Reject("failed-reverify",b.VerifyAll);
            Reject("read-after-failed-reverify",()=>{_=b.Read(keys[1],data[1].Length,false);});
            bStream.Position=offsets[0];bStream.WriteByte(image[offsets[0]]);
            a.VerifyAll();b.VerifyAll();Compare(0,true);Compare(0,true);
            string groupPath=Path.Combine(output,name+"-multi.cslab2");
            IndexedLabPackWriter.Write(groupPath,suite,1048576,false,data);
            Reject("multi-group-mode",()=>
            {
                using var s=File.OpenRead(groupPath);
                using var reader=new IndexedLabPackReader(s,suite,true);
            });
            rows.Add(new {suite=name,checked_reads=checkedReads,workspace_bytes=b.PayloadScratchBytes,
                image_sha256=Convert.ToHexStringLower(SHA256.HashData(image))});
        }
        File.WriteAllText(Path.Combine(output,"result.json"),JsonSerializer.Serialize(new{phase="A2_4A_REUSE_CORRECTNESS",rows,labels}));
        return 0;
    }
}
