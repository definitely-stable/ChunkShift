using System.Security.Cryptography;
using System.Text;
using ChunkShift.Primitives;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.Catalogs;

// Immutable inventory. A missing head is never evidence that a registered
// ref has stopped retaining objects. Existing CSGC0001 stores mean main only.
internal sealed class RetentionPolicy
{
    internal const int MaxRefs = 256;
    private const int Header = 20;
    private const int Footer = 32;
    private const int MaximumSize = Header + 2 + MaxRefs * 49 + Footer;
    internal TimeSpan Grace { get; }
    internal int Keep { get; }
    internal Hash256 Digest { get; }
    internal IReadOnlyList<string> Names { get; }

    private RetentionPolicy(TimeSpan grace, int keep, Hash256 digest, string[] names) =>
        (Grace, Keep, Digest, Names) = (grace, keep, digest, Array.AsReadOnly(names));

    internal static byte[] Encode(TimeSpan grace, int keep, IReadOnlyCollection<string> names)
    {
        ArgumentNullException.ThrowIfNull(names);
        ArgumentOutOfRangeException.ThrowIfLessThan(grace, TimeSpan.Zero);
        ArgumentOutOfRangeException.ThrowIfLessThan(keep, 1);
        var ordered = new SortedSet<string>(StringComparer.Ordinal);
        int size = Header + 2 + Footer;
        foreach (var name in names)
        {
            CatalogGeneration.CheckName(name);
            if (ordered.Count == MaxRefs || !ordered.Add(name))
                throw new ArgumentException("Repeated or excessive managed ref names.", nameof(names));
            size += 1 + name.Length;
        }
        if (ordered.Count == 0) throw new ArgumentException("Missing managed ref.", nameof(names));
        byte[] image = new byte[size];
        Span<byte> data = image;
        "CSGC0002"u8.CopyTo(data);
        WriteInt64LittleEndian(data[8..], grace.Ticks);
        WriteInt32LittleEndian(data[16..], keep);
        WriteUInt16LittleEndian(data[Header..], (ushort)ordered.Count);
        int next = Header + 2;
        foreach (string name in ordered)
        {
            data[next++] = (byte)name.Length;
            next += Encoding.ASCII.GetBytes(name, data[next..]);
        }
        SHA256.HashData(data[..next], data[next..]);
        return image;
    }

    internal static RetentionPolicy Read(FileStream file)
    {
        long size = file.Length;
        if (size is < Header + Footer or > MaximumSize) throw new InvalidDataException("Invalid guard size.");
        Span<byte> data = new byte[(int)size];
        file.ReadExactly(data);
        var body = data[..^Footer];
        var digest = SHA256.HashData(body);
        var grace = TimeSpan.FromTicks(ReadInt64LittleEndian(body[8..]));
        int keep = ReadInt32LittleEndian(body[16..]);
        if (file.Length != size || keep < 1 || grace < TimeSpan.Zero || !data[^Footer..].SequenceEqual(digest))
            throw new InvalidDataException("Invalid retention policy.");
        if (body[..8].SequenceEqual("CSGC0001"u8) && body.Length == Header)
            return new(grace, keep, Hash256.FromBytes(digest), ["main"]);
        if (!body[..8].SequenceEqual("CSGC0002"u8) || body.Length < Header + 2)
            throw new InvalidDataException("Unknown guard version.");
        int count = ReadUInt16LittleEndian(body[Header..]);
        if (count is < 1 or > MaxRefs) throw new InvalidDataException("Invalid ref count.");
        var names = new string[count];
        var tail = body[(Header + 2)..];
        for (int i = 0; i < count; ++i)
        {
            if (tail.IsEmpty || tail[0] is < 1 or > 48 || tail[0] >= tail.Length)
                throw new InvalidDataException("Invalid ref name size.");
            var name = Encoding.ASCII.GetString(tail.Slice(1, tail[0]));
            // ASCII fallback produces '?', which the name grammar rejects.
            try { CatalogGeneration.CheckName(name); }
            catch (ArgumentException e) { throw new InvalidDataException("Invalid managed ref.", e); }
            if (i > 0 && string.CompareOrdinal(names[i - 1], name) >= 0)
                throw new InvalidDataException("Noncanonical managed refs.");
            names[i] = name;
            tail = tail[(1 + tail[0])..];
        }
        if (!tail.IsEmpty) throw new InvalidDataException("Unexpected guard tail.");
        return new(grace, keep, Hash256.FromBytes(digest), names);
    }
}
