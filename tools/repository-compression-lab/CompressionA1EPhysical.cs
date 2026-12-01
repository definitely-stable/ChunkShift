using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

// One actual old pack at a time, replaying an independently checked trace.
// Raw PackId is random; compare contents and extents, not raw image identity.
internal static class CompressionA1EPhysical
{
    private sealed record Frame(string Key, int Length, long Offset, string Sha256, bool Live);
    private sealed record Plan(string SourceSha256, long RawPhysicalBytes, Frame[] Frames);
    private const int MiB = 1048576;
    private static readonly RawPackReadLimits Limits = new(40L * MiB, 8192, 8192 * 68, 262144);
    private static string Sha(byte[] b) => Convert.ToHexStringLower(SHA256.HashData(b));
    private static string ImageSha(string path)
    {
        using var s = File.OpenRead(path);
        return Convert.ToHexStringLower(SHA256.HashData(s));
    }
    private static ChunkObjectKey Key(HashSuiteId suite, string key) =>
        new(suite, new ChunkId(Hash256.FromBytes(Convert.FromHexString(key))));

    private static void Check(byte[] data, Frame f, HashSuiteId suite)
    {
        using var digest = new ChunkDigest(suite);
        digest.Append(data);
        Require(data.Length == f.Length && Sha(data) == f.Sha256 &&
            digest.Finish().Value.FixedTimeEquals(Key(suite,f.Key).ChunkId.Value), "Logical bytes.");
    }

    private static async Task<long> WriteRaw(string path, HashSuiteId suite, Frame[] frames, IReadOnlyList<byte[]> data)
    {
        Require(frames.Length == data.Count, "Raw write inventory.");
        if (frames.Length == 0) return 0;
        using var stream = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
        using var writer = new PrivateRawPackWriter(stream, new RawPackPolicy(32L*MiB, 40L*MiB,8192,8192*68), suite);
        for (int i=0;i<frames.Length;i++)
        {
            Check(data[i],frames[i],suite);
            var p=await writer.AppendMemoryAsync(data[i],Key(suite,frames[i].Key)).ConfigureAwait(false);
            Require(p is RawPackPlacement.Append or RawPackPlacement.AppendDedicated,"Raw admission.");
        }
        var descriptor=await writer.CompleteAsync().ConfigureAwait(false);
        var verified=await RawPackReader.VerifyAsync(stream,Limits,descriptor).ConfigureAwait(false);
        Require(verified.GetLocations().Select(x=>(x.Key.ChunkId.Value.ToHexLower(),x.Length))
            .SequenceEqual(frames.Select(x=>(x.Key,(long)x.Length))),"Raw output order.");
        Require(stream.Length==frames.Sum(x=>(long)x.Length)+168+68L*frames.Length,"Raw extent.");
        return stream.Length;
    }

    internal static async Task<int> RunAsync(string suiteName,string planPath,string sourcePath,string output)
    {
        Require(suiteName is "sha256" or "blake3","Suite.");
        HashSuiteId suite=suiteName=="sha256"?HashSuiteIds.Sha256V1:HashSuiteIds.Blake3256V1;
        Require(new FileInfo(planPath).Length<=4L*MiB,"Plan cap.");
        var plan=JsonSerializer.Deserialize<Plan>(File.ReadAllText(planPath)) ?? throw new InvalidDataException("Plan.");
        var frames=plan.Frames;
        Require(frames.Length is >0 and <=8192 && frames.Select(f=>f.Key).Distinct(StringComparer.Ordinal).Count()==frames.Length &&
            frames.All(f=>f.Length is >0 and <=262144) && frames.Sum(f=>(long)f.Length)<=32L*MiB &&
            plan.RawPhysicalBytes==frames.Sum(f=>(long)f.Length)+168+68L*frames.Length,"Plan geometry.");
        Directory.CreateDirectory(output);
        string rawPath=Path.Combine(output,"source.raw");
        var chunks=new List<byte[]>(frames.Length);
        using (var source=File.OpenRead(sourcePath))
        {
            Require(source.Length is >0 and <=128L*MiB &&
                Convert.ToHexStringLower(SHA256.HashData(source))==plan.SourceSha256,"Source identity.");
            foreach(var f in frames)
            {
                Require(f.Offset>=0 && f.Offset<=source.Length-f.Length,"Source slice.");
                source.Position=f.Offset;
                byte[] data=new byte[f.Length];
                source.ReadExactly(data);
                Check(data,f,suite);
                chunks.Add(data);
            }
        }
        long rawPhysical=await WriteRaw(rawPath,suite,frames,chunks).ConfigureAwait(false);
        Require(rawPhysical==plan.RawPhysicalBytes,"Reconstructed old raw extent.");
        foreach(var (lane,bound,single) in new[]{("C1",262144,true),("C2",262144,false),("C3",MiB,false)})
            IndexedLabPackWriter.Write(Path.Combine(output,lane+"-source.cslab2"),suite,bound,single,chunks);
        chunks.Clear();

        using var rawStream=File.OpenRead(rawPath);
        var raw=await RawPackReader.VerifyAsync(rawStream,Limits).ConfigureAwait(false);
        Require(raw.Descriptor.HashSuite==suite,"Raw source suite.");
        var live=frames.Where(f=>f.Live).ToArray();
        var liveKeys=live.Select(f=>f.Key).ToHashSet(StringComparer.Ordinal);
        var rows=new List<object>();
        foreach(var (lane,bound,single) in new[]{("C0",262144,true),("C1",262144,true),("C2",262144,false),("C3",MiB,false)})
        {
            string? oldFile=lane=="C0"?null:Path.Combine(output,lane+"-source.cslab2");
            using var oldStream=oldFile is null?null:File.OpenRead(oldFile);
            using var oldReader=oldStream is null?null:new IndexedLabPackReader(oldStream,suite);
            oldReader?.VerifyAll();
            string? oldSha=oldFile is null?null:ImageSha(oldFile);
            var oldInventory=oldStream is null?null:new CopyThroughSource(oldStream,suite,oldSha!);
            Require(oldInventory is null || oldInventory.Groups.SelectMany(g=>g.Chunks).Select(c=>(c.Key,c.Length))
                .SequenceEqual(frames.Select(f=>(f.Key,f.Length))),"Old candidate inventory.");
            long oldCandidate=oldStream?.Length??0;
            bool compressedSource=oldStream is not null && oldCandidate<rawPhysical;
            long oldChosen=compressedSource?oldCandidate:rawPhysical;

            foreach(string policy in new[]{"R","H","K"})
            {
                var wanted=liveKeys;
                if(compressedSource && policy=="K")
                    wanted=oldInventory!.Groups.Where(g=>g.Chunks.Any(c=>liveKeys.Contains(c.Key)))
                        .SelectMany(g=>g.Chunks).Select(c=>c.Key).ToHashSet(StringComparer.Ordinal);
                Frame[] retained=frames.Where(f=>wanted.Contains(f.Key)).ToArray();
                string stem=lane+"-"+policy;
                string rawName=stem+".raw", compName=stem+".cslab2";
                long rawBytes=0,compBytes=0,copyBytes=0,fetch=0,decode=0,rewriteInput=0;
                int copiedGroups=0,rewrittenGroups=0;
                long retainedBytes=retained.Sum(f=>(long)f.Length);
                if(retained.Length>0)
                {
                    // Materialize the matched raw comparator from the chosen source.
                    // Comparator work is separate from movement counters, not free.
                    var data=new List<byte[]>(retained.Length);
                    oldReader?.ClearCache();
                    foreach(var f in retained)
                    {
                        byte[] bytes;
                        if(compressedSource)
                        {
                            var read=oldReader!.Read(f.Key,f.Length,true);
                            bytes=read.Bytes;
                            if(policy=="R"){fetch+=read.Fetched;decode+=read.Decoded;}
                        }
                        else bytes=await raw.ReadFrameAsync(rawStream,Key(suite,f.Key),f.Length).ConfigureAwait(false);
                        Check(bytes,f,suite);
                        data.Add(bytes);
                    }
                    rawBytes=await WriteRaw(Path.Combine(output,rawName),suite,retained,data).ConfigureAwait(false);
                    if(lane!="C0" && policy=="R")
                    {
                        IndexedLabPackWriter.Write(Path.Combine(output,compName),suite,bound,single,data);
                        compBytes=new FileInfo(Path.Combine(output,compName)).Length;
                        rewriteInput=retainedBytes;
                        if(!compressedSource){fetch=retainedBytes;decode=retainedBytes;rewrittenGroups=retained.Length;}
                        else rewrittenGroups=oldInventory!.Groups.Count(g=>g.Chunks.Any(c=>liveKeys.Contains(c.Key)));
                    }
                    data.Clear();
                    if(compressedSource && policy!="R")
                    {
                        var moved=BoundedLifecycleRepack.Write(Path.Combine(output,compName),oldStream!,suite,oldSha!,
                            live.Select(f=>f.Key).ToArray(),policy=="K");
                        compBytes=moved.PhysicalBytes;
                        copyBytes=moved.CopiedBytes;copiedGroups=moved.CopiedGroups;
                        fetch=moved.RewriteFetched;decode=moved.RewriteDecoded;
                        rewriteInput=moved.RewriteInput;rewrittenGroups=moved.RewrittenGroups;
                        Require(moved.RetainedChunks==retained.Length && moved.LiveBytes==live.Sum(f=>(long)f.Length)
                            && moved.DeadRawBytes==retainedBytes-moved.LiveBytes,"Assembler ledger.");
                    }
                    if(compBytes>0)
                    {
                        using var destStream=File.OpenRead(Path.Combine(output,compName));
                        using var dest=new IndexedLabPackReader(destStream,suite);
                        dest.VerifyAll();
                        var inventory=new CopyThroughSource(destStream,suite,ImageSha(Path.Combine(output,compName)));
                        Require(inventory.Groups.SelectMany(g=>g.Chunks).Select(c=>(c.Key,c.Length))
                            .SequenceEqual(retained.Select(f=>(f.Key,f.Length))),"Compressed destination inventory.");
                        foreach(var f in retained)Check(dest.Read(f.Key,f.Length,true).Bytes,f,suite);
                    }
                }
                else
                {
                    if(compressedSource && policy!="R")
                    {
                        var empty=BoundedLifecycleRepack.Write(Path.Combine(output,compName),oldStream!,suite,oldSha!,[],policy=="K");
                        Require(empty.PhysicalBytes==0 && !File.Exists(Path.Combine(output,compName)),"Empty assembler outcome.");
                    }
                }
                bool choose=compBytes>0 && compBytes<rawBytes;
                rows.Add(new {lane,policy,source_kind=compressedSource?"compressed":"raw",source_raw_bytes=rawPhysical,
                    source_candidate_bytes=oldCandidate,source_chosen_bytes=oldChosen,
                    live_chunks=live.Length,live_bytes=live.Sum(f=>(long)f.Length),retained_chunks=retained.Length,
                    retained_bytes=retainedBytes,dead_bytes=retainedBytes-live.Sum(f=>(long)f.Length),
                    raw_file=rawBytes==0?null:rawName,raw_bytes=rawBytes,
                    candidate_file=compBytes==0?null:compName,candidate_bytes=compBytes,
                    chosen=rawBytes==0?"none":choose?"compressed":"raw",chosen_bytes=choose?compBytes:rawBytes,
                    copied_groups=copiedGroups,copied_bytes=copyBytes,rewritten_groups=rewrittenGroups,
                    rewrite_fetched=fetch,rewrite_decoded=decode,rewrite_input=rewriteInput,
                    raw_comparator_input=retainedBytes});
            }
        }
        Require(ImageSha(sourcePath)==plan.SourceSha256,"Source postflight.");
        Console.WriteLine(JsonSerializer.Serialize(new{phase="A1E1B_PHYSICAL_LIFECYCLE_ONLY",suite=suiteName,rows}));
        return 0;
    }

    private static void Require(bool ok,string why)
    {
        if(!ok)throw new InvalidDataException(why);
    }
}
