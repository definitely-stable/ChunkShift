"""Linux-only sink prototype. Every directory is private to the disposable study."""

from contextlib import ExitStack
import ctypes
import errno
import fcntl
import os
from pathlib import Path
import stat
import struct
from time import perf_counter_ns, process_time_ns

WIDTH = 65536
LENGTH = WIDTH * 32 + 257
UNAVAILABLE = {errno.ENOSYS, errno.EXDEV, errno.ENOTTY, errno.EOPNOTSUPP, errno.EINVAL}
FICLONE = 0x40049409             # Linux x86-64, asm-generic/ioctl.h
FIEMAP = 0xC020660B
PUNCH_KEEP_SIZE = 0x02 | 0x01
libc = ctypes.CDLL(None, use_errno=True)


def check(ok, label):
    if not ok:
        raise ValueError(label)


def pin(info):
    check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Not a single-owner regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def exact(fd, expected, label):
    check(os.fstat(fd).st_size == len(expected) and os.pread(fd, len(expected), 0) == expected, label)


def write(fd, data, offset):
    while data:
        count = os.pwrite(fd, data, offset)
        check(count > 0, "Short write")
        offset += count
        data = data[count:]


def punch(fd, offset, length):
    if not hasattr(libc, "fallocate"):
        raise OSError(errno.ENOSYS, "fallocate")
    if libc.fallocate(fd, PUNCH_KEEP_SIZE, ctypes.c_longlong(offset), ctypes.c_longlong(length)):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def counters():
    try:
        lines = Path("/proc/self/io").read_text(encoding="ascii").splitlines()
        return {key: int(n) for key, n in (line.split(":") for line in lines)
                if key in ("write_bytes", "cancelled_write_bytes")}
    except OSError:
        return {}


def layout(path):
    # Report extent counts and flags only. Kernel physical addresses are never retained.
    with path.open("rb") as stream:
        fd = stream.fileno()
        info = os.fstat(fd)
        result = dict(allocated=512 * info.st_blocks, blocks=info.st_blocks)
        try:
            request = bytearray(32 + 128 * 56)
            struct.pack_into("=QQIIII", request, 0, 0, 2**64 - 1, 0, 0, 128, 0)
            fcntl.ioctl(fd, FIEMAP, request, True)
            count = struct.unpack_from("=I", request, 20)[0]
            check(count <= 128, "FIEMAP count")
            flags = [struct.unpack_from("=I", request, 32 + 56 * i + 40)[0] for i in range(count)]
            if flags and not flags[-1] & 1:
                result["fiemapError"] = "incomplete"
            else:
                result.update(extents=count, shared=sum(bool(v & 0x2000) for v in flags),
                              uncertain=sum(bool(v & 6) for v in flags))
        except OSError as exc:
            result["fiemapError"] = errno.errorcode[exc.errno]
        try:
            offset = 0
            holes = 0
            runs = 0
            while offset < info.st_size:
                try:
                    data = os.lseek(fd, offset, os.SEEK_DATA)
                except OSError as exc:
                    if exc.errno != errno.ENXIO:
                        raise
                    holes += info.st_size - offset
                    break
                end = os.lseek(fd, data, os.SEEK_HOLE)
                check(offset <= data < end <= info.st_size and runs < 1024, "SEEK_HOLE result")
                holes += data - offset
                offset = end
                runs += 1
            result.update(dataRuns=runs, holeBytes=holes)
        except OSError as exc:
            result["seekError"] = errno.errorcode[exc.errno]
        return result


def publish(directory, seed, expected_base, verified, selected, mode, at=lambda _: None, force=None):
    """Exclusive cooperative writer. Caller supplies complete checked bytes and the observed destination pin."""
    check(mode in ("dense", "fresh-sparse", "clone", "copy-punch"), "Unknown mode")
    check(len(expected_base) == len(verified) == LENGTH, "Unexpected input length")
    output, private = directory / "output", directory / "pending"
    metrics = dict(mode=mode, writeBytes=0, reused=0, skipped=0, punched=0, zeroWritten=0,
                   cloneNs=None, fallback=None, punchFallback=None)
    before = counters()
    start, cpu = perf_counter_ns(), process_time_ns()
    with ExitStack() as stack:
        def opened(path, flags):
            fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
            stack.callback(os.close, fd)
            return fd

        parent = opened(directory, os.O_DIRECTORY | os.O_RDONLY)
        lock = opened(directory / "lock", os.O_RDWR | os.O_CREAT)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        source = opened(seed, os.O_RDONLY)
        base_pin = pin(os.fstat(source))
        current = opened(output, os.O_RDONLY)
        check(pin(os.fstat(current)) == selected and base_pin[:2] != selected[:2], "Stale output or alias")
        exact(source, expected_base, "Stale base")
        exact(current, expected_base, "Stale output")
        fd = opened(private, os.O_RDWR | os.O_CREAT | os.O_EXCL)
        owned = pin(os.fstat(fd))[:2]
        installed = False
        try:
            at("created")
            populated = mode in ("clone", "copy-punch")
            if mode == "clone":
                started = perf_counter_ns()
                try:
                    if force in ("unsupported", "io"):
                        # Simulate a partially populated failed request. A fallback must reset it.
                        write(fd, b"stale", LENGTH)
                        raise OSError(errno.EOPNOTSUPP if force == "unsupported" else errno.EIO, "control")
                    fcntl.ioctl(fd, FICLONE, source)
                except OSError as exc:
                    if exc.errno not in UNAVAILABLE:
                        raise
                    populated = False
                    metrics["fallback"] = errno.errorcode[exc.errno]
                    metrics["fallbackErrno"] = exc.errno
                finally:
                    metrics["cloneNs"] = perf_counter_ns() - started
            elif mode == "copy-punch":
                write(fd, expected_base, 0)
                metrics["writeBytes"] += LENGTH
            if populated:
                exact(fd, expected_base, "Bad clone or copy")
            else:
                os.ftruncate(fd, 0)
                os.ftruncate(fd, LENGTH)
            at("ready")
            for offset in range(0, LENGTH, WIDTH):
                if offset == 16 * WIDTH:
                    at("midwrite")
                chunk = verified[offset:offset + WIDTH]
                size = len(chunk)
                if populated and chunk == expected_base[offset:offset + size]:
                    metrics["reused"] += size
                    continue
                zeros = chunk == bytes(size)
                if zeros and mode == "fresh-sparse":
                    metrics["skipped"] += size
                    continue
                if zeros and populated and not metrics["punchFallback"]:
                    try:
                        if force == "no-punch":
                            raise OSError(errno.EOPNOTSUPP, "control")
                        punch(fd, offset, size)
                        metrics["punched"] += size
                        continue
                    except OSError as exc:
                        if exc.errno not in UNAVAILABLE:
                            raise
                        metrics["punchFallback"] = errno.errorcode[exc.errno]
                        metrics["punchFallbackErrno"] = exc.errno
                write(fd, chunk, offset)
                metrics["writeBytes"] += size
                if zeros:
                    metrics["zeroWritten"] += size
            at("staged")
            os.fsync(fd)
            sealed = pin(os.fstat(fd))
            exact(fd, verified, "Invalid reconstructed output")
            at("checked")
            exact(source, expected_base, "Changed base")
            exact(current, expected_base, "Changed destination")
            check(pin(seed.lstat()) == pin(os.fstat(source)) == base_pin, "Base identity changed")
            check(pin(output.lstat()) == pin(os.fstat(current)) == selected, "Destination changed")
            check(pin(private.lstat()) == pin(os.fstat(fd)) == sealed, "Temporary changed")
            os.replace(private, output)
            installed = True
            at("renamed")
            os.fsync(parent)
            at("synced")
        finally:
            # Never remove a colliding or subsequently replaced private name.
            if not installed and private.exists():
                info = private.lstat()
                if (info.st_dev, info.st_ino) == owned:
                    private.unlink()
    metrics.update(wallNs=perf_counter_ns() - start, cpuNs=process_time_ns() - cpu)
    metrics.update({key: value - before[key] for key, value in counters().items() if key in before})
    metrics.update(layout(output))
    return metrics
