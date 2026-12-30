using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

/// <summary>Child process driven by v1_process.py in a disposable, exclusive directory.</summary>
internal static class V1InstallProbe
{
    internal static async Task<int> RunAsync(string directory, string cut, string mode)
    {
        if (mode is not ("stop" or "fault" or "control") || (mode == "control") != (cut == "none"))
        {
            return 2;
        }
        // Raw abc + fixed RLE aaa. The sections begin at 0, 64, 77, 125, 197, 261.
        int prefix = cut switch
        {
            "header" => 32, "payload" => 69, "directory" => 101,
            "hash" => 161, "footer" => 229, "trailer" => 281,
            _ => -1
        };
        var suite = HashSuiteIds.Sha256V1;
        var limits = new PackLimits();
        using var pack = new PackFile(directory, (point, _) =>
        {
            if (point.ToString() == cut) Interrupt();
        });
        try
        {
            pack.Create();
            PackDescriptor expected;
            using (var stream = new SplitSink(pack.Output, prefix, Interrupt))
            using (var writer = PackWriter.ForFixture(stream, suite, limits, 4096, default))
            {
                var raw = "abc"u8.ToArray();
                var stored = Convert.FromHexString("28b52ffd20031b000061");
                try
                {
                    await writer.AppendAsync(PackInput.Raw(raw, Key(raw), limits)).ConfigureAwait(false);
                    await writer.AppendAsync(PackInput.ImportZstd(Key("aaa"u8), 3, stored,
                        ~RawPackCrc32C.Append(uint.MaxValue, stored, false), limits)).ConfigureAwait(false);
                    expected = await writer.CompleteAsync().ConfigureAwait(false);
                }
                catch (InjectedFailure)
                {
                    try
                    {
                        await writer.CompleteAsync().ConfigureAwait(false);
                    }
                    catch (InvalidOperationException)
                    {
                        throw new InjectedFailure();
                    }
                    throw new InvalidDataException("Writer resumed after failure.");
                }
            }
            if (expected.PhysicalBytes != 301)
            {
                throw new InvalidDataException("Probe geometry changed.");
            }
            await pack.SealAsync(expected, limits, default).ConfigureAwait(false);
            string path = await pack.PromoteAsync(limits, default).ConfigureAwait(false);
            using var source = File.OpenRead(path);
            await PackReader.VerifyAsync(source, limits, expected).ConfigureAwait(false);
            Console.WriteLine("VISIBLE authority=NONE ack=UNKNOWN");
            return mode == "control" ? 0 : 1;
        }
        catch (PackCollisionException) when (mode == "control")
        {
            Console.WriteLine("COLLISION");
            return 0;
        }
        catch (InjectedFailure) when (mode == "fault")
        {
            Console.WriteLine("FAILED");
            return 0;
        }
        catch (PackInstallUncertainException e) when (mode == "fault" && e.InnerException is InjectedFailure)
        {
            Console.WriteLine("UNCERTAIN");
            return 0;
        }

        ChunkObjectKey Key(ReadOnlySpan<byte> logical) => new(suite, new ChunkId(Hash256.FromBytes(SHA256.HashData(logical))));

        void Interrupt()
        {
            if (mode == "fault") throw new InjectedFailure();
            Console.WriteLine($"CUT {cut}");
            Console.Out.Flush();
            // The controller kills this process while stdin remains open.
            // If the controller exits first, EOF is an explicit test failure.
            _ = Console.ReadLine();
            throw new EndOfStreamException("Expected abrupt process loss.");
        }
    }

    private sealed class InjectedFailure : IOException;

    private sealed class SplitSink(FileStream target, int prefix, Action cut) : Stream
    {
        public override bool CanSeek => true;
        public override bool CanRead => false;
        public override bool CanWrite => true;
        public override long Length => target.Length;
        public override long Position { get => target.Position; set => throw new NotSupportedException(); }

        public override async ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            long until = prefix - Position;
            if (until > 0 && until <= buffer.Length)
            {
                await target.WriteAsync(buffer[..(int)until], cancellationToken).ConfigureAwait(false);
                // Drain only the managed buffer to expose the precise private prefix.
                await target.FlushAsync(cancellationToken).ConfigureAwait(false);
                cut();
                throw new InvalidOperationException("Checkpoint returned.");
            }
            await target.WriteAsync(buffer, cancellationToken).ConfigureAwait(false);
        }

        public override Task FlushAsync(CancellationToken cancellationToken) => target.FlushAsync(cancellationToken);
        public override void Flush() => target.Flush();
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
    }
}
