using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text.Json;
using ChunkShift.Primitives;
using ChunkShift.Repository;

namespace ChunkShift.Repository.CompressionLab;

internal static class CrcAccelerationSelfTest
{
    private static readonly int[] BoundaryLengths =
        [511, 512, 513, 4095, 4096, 4097, 65535, 65536, 65537, 262143, 262144];

    private static readonly bool[] CacheSchedule = [false, true, true];

    private static void Require(bool condition, string message)
    {
        if (!condition) throw new InvalidDataException(message);
    }

    // Independent reflected polynomial oracle; no table or hardware instruction.
    private static uint Reference(uint state, ReadOnlySpan<byte> data)
    {
        foreach (byte value in data)
        {
            state ^= value;
            for (int bit = 0; bit < 8; bit++)
                state = (state >> 1) ^ ((state & 1) == 0 ? 0u : 0x82f63b78u);
        }
        return state;
    }

    private static byte[] Fixture(int length)
    {
        byte[] bytes = new byte[length];
        Span<byte> seed = stackalloc byte[4];
        Span<byte> digest = stackalloc byte[32];
        for (int at = 0; at < length; at += 32)
        {
            BinaryPrimitives.WriteInt32LittleEndian(seed, at / 32);
            SHA256.HashData(seed, digest);
            digest[..Math.Min(32, length-at)].CopyTo(bytes.AsSpan(at));
        }
        return bytes;
    }

    private static string Key(byte[] bytes, HashSuiteId suite)
    {
        using var digest = new ChunkDigest(suite);
        digest.Append(bytes);
        return digest.Finish().Value.ToHexLower();
    }

    private static ChunkObjectKey ObjectKey(string hex, HashSuiteId suite) =>
        new(suite, new ChunkId(Hash256.FromBytes(Convert.FromHexString(hex))));

    private static async Task Reject(Func<Task> action, List<string> labels, string label)
    {
        try { await action().ConfigureAwait(false); }
        catch (InvalidDataException e) when (e.Message.Contains("CRC", StringComparison.Ordinal))
        {
            labels.Add(label);
            return;
        }
        throw new InvalidDataException("Expected CRC rejection: "+label);
    }

    private static async Task CheckCancellation(Func<Task> action, CancellationToken token)
    {
        try
        {
            await action().ConfigureAwait(false);
        }
        catch (OperationCanceledException e) when (e.CancellationToken == token)
        {
            return;
        }
        throw new InvalidDataException("Expected cancellation from verifier.");
    }

    internal static async Task<int> RunAsync(string output)
    {
        Directory.CreateDirectory(output);
        Require(~RawPackCrc32C.Append(uint.MaxValue, "123456789"u8, true)==0xe3069283u, "Published check vector.");
        byte[] source = Fixture(262144+16);
        int[] lengths = Enumerable.Range(0,258).Concat(BoundaryLengths).ToArray();
        uint[] seeds = [0, uint.MaxValue, 0x12345678, 0x80000001];
        using var vectors = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        byte[] row = new byte[16];
        int cases = 0, splitCases = 0;
        for (int offset=0;offset<16;offset++)
        foreach (int length in lengths)
        foreach (uint seed in seeds)
        {
            uint reference=Reference(seed,source.AsSpan(offset,length));
            uint portable=RawPackCrc32C.Append(seed,source.AsSpan(offset,length));
            uint accelerated=RawPackCrc32C.Append(seed,source.AsSpan(offset,length),true);
            Require(portable==reference && accelerated==reference &&
                RawPackCrc32C.Append(seed,source.AsSpan(offset,length),false)==reference,"CRC mismatch.");
            foreach(int split in new[]{0,length/2,length}.Distinct())
            {
                uint state=RawPackCrc32C.Append(seed,source.AsSpan(offset,split),true);
                Require(RawPackCrc32C.Append(state,source.AsSpan(offset+split,length-split),true)==reference &&
                    RawPackCrc32C.Append(state,source.AsSpan(offset+split,length-split))==reference,"Split CRC.");
                splitCases++;
            }
            BinaryPrimitives.WriteInt32LittleEndian(row,offset);
            BinaryPrimitives.WriteInt32LittleEndian(row.AsSpan(4),length);
            BinaryPrimitives.WriteUInt32LittleEndian(row.AsSpan(8),seed);
            BinaryPrimitives.WriteUInt32LittleEndian(row.AsSpan(12),reference);
            vectors.AppendData(row);
            cases++;
        }
        var labels=new List<string>();
        int cancellationCases=0;
        var images=new List<object>();
        foreach (var (name,suite) in new[]{("sha256",HashSuiteIds.Sha256V1),("blake3",HashSuiteIds.Blake3256V1)})
        {
            byte[][] data=[new byte[262144],Fixture(65537),Enumerable.Repeat((byte)17,16385).ToArray()];
            string[] keys=data.Select(x=>Key(x,suite)).ToArray();
            string rawPath=Path.Combine(output,name+".raw"), compPath=Path.Combine(output,name+".cslab2");
            RawPackDescriptor descriptor;
            using(var stream=new FileStream(rawPath,FileMode.CreateNew,FileAccess.ReadWrite,FileShare.None))
            using(var writer=new PrivateRawPackWriter(stream,new RawPackPolicy(32L*1048576,40L*1048576,8192,8192*68),suite))
            {
                for(int i=0;i<data.Length;i++)
                    Require(await writer.AppendMemoryAsync(data[i],ObjectKey(keys[i],suite)).ConfigureAwait(false)==RawPackPlacement.Append,"Raw fixture.");
                descriptor=await writer.CompleteAsync().ConfigureAwait(false);
            }
            byte[] rawBytes=File.ReadAllBytes(rawPath);
            var limits=new RawPackReadLimits(40L*1048576,8192,8192*68,262144);
            using(var stream=new MemoryStream((byte[])rawBytes.Clone(),writable:true))
            {
                var canceled=new CancellationToken(canceled:true);
                stream.Position=7;
                await CheckCancellation(async()=>{_ = await RawPackReader.VerifyAsync(stream,limits,descriptor,canceled).ConfigureAwait(false);},canceled).ConfigureAwait(false);
                Require(stream.Position==7,"Portable canceled verifier read source.");
                await CheckCancellation(async()=>{_ = await RawPackReader.VerifyWithCrcAsync(stream,limits,true,descriptor,canceled).ConfigureAwait(false);},canceled).ConfigureAwait(false);
                Require(stream.Position==7,"Accelerated canceled verifier read source.");
                cancellationCases+=2;
                var a=await RawPackReader.VerifyAsync(stream,limits,descriptor).ConfigureAwait(false);
                var b=await RawPackReader.VerifyWithCrcAsync(stream,limits,true,descriptor).ConfigureAwait(false);
                for(int i=0;i<data.Length;i++)
                {
                    var x=await a.ReadFrameAsync(stream,ObjectKey(keys[i],suite),data[i].Length).ConfigureAwait(false);
                    var y=await b.ReadFrameAsync(stream,ObjectKey(keys[i],suite),data[i].Length).ConfigureAwait(false);
                    Require(x.AsSpan().SequenceEqual(data[i]) && y.AsSpan().SequenceEqual(data[i]),"Raw equality.");
                }
                stream.Position=64;stream.WriteByte((byte)(rawBytes[64]^1));
                await Reject(async()=>{_ = await b.ReadFrameAsync(stream,ObjectKey(keys[0],suite),data[0].Length).ConfigureAwait(false);},labels,name+":raw-read").ConfigureAwait(false);
                await Reject(async()=>{_ = await RawPackReader.VerifyWithCrcAsync(stream,limits,true).ConfigureAwait(false);},labels,name+":raw-verify").ConfigureAwait(false);
                stream.Position=64;stream.WriteByte(rawBytes[64]);
                stream.Position=rawBytes.Length-8;stream.WriteByte((byte)(rawBytes[^8]^1));
                await Reject(async()=>{_ = await RawPackReader.VerifyWithCrcAsync(stream,limits,true).ConfigureAwait(false);},labels,name+":raw-trailer").ConfigureAwait(false);
            }
            IndexedLabPackWriter.Write(compPath,suite,262144,true,data);
            byte[] compBytes=File.ReadAllBytes(compPath);
            using(var stream=new MemoryStream((byte[])compBytes.Clone(),writable:true))
            using(var a=new IndexedLabPackReader(stream,suite,true))
            using(var b=new IndexedLabPackReader(stream,suite,true,acceleratedCrc:true))
            {
                a.VerifyAll();b.VerifyAll();
                for(int i=0;i<data.Length;i++)
                foreach(bool cache in CacheSchedule)
                {
                    var x=a.Read(keys[i],data[i].Length,cache);var y=b.Read(keys[i],data[i].Length,cache);
                    Require(x.Fetched==y.Fetched && x.Decoded==y.Decoded && x.Bytes.AsSpan().SequenceEqual(data[i]) &&
                        y.Bytes.AsSpan().SequenceEqual(data[i]),"Compressed equality.");
                }
                stream.Position=64;stream.WriteByte((byte)(compBytes[64]^1));
                await Reject(()=>{_ = b.Read(keys[0],data[0].Length,false);return Task.CompletedTask;},labels,name+":compressed-read").ConfigureAwait(false);
                await Reject(()=>{b.VerifyAll();return Task.CompletedTask;},labels,name+":compressed-verify").ConfigureAwait(false);
            }
            images.Add(new {suite=name,raw_sha256=Convert.ToHexStringLower(SHA256.HashData(rawBytes)),
                compressed_sha256=Convert.ToHexStringLower(SHA256.HashData(compBytes)),raw_bytes=rawBytes.Length,compressed_bytes=compBytes.Length});
        }
        File.WriteAllText(Path.Combine(output,"result.json"),JsonSerializer.Serialize(new
        {
            phase="A2_4C_CRC_EQUIVALENCE",backend=RawPackCrc32C.AcceleratedBackend,cases,split_cases=splitCases,
            vectors_sha256=Convert.ToHexStringLower(vectors.GetHashAndReset()),labels,images,cancellation_cases=cancellationCases
        }));
        return 0;
    }
}
