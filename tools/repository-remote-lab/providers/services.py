"""Only localhost and disposable synthetic keys. Linux, no external API."""
import contextlib
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
BUCKET = "chunkshift-local-probe"


def ports(n):
    with contextlib.ExitStack() as held:
        sockets = [held.enter_context(socket.socket()) for _ in range(n)]
        for sock in sockets:
            sock.bind((HOST, 0))
        return [s.getsockname()[1] for s in sockets]


def listeners(pgrp):
    inodes = set()
    # Limit socket inspection to the child process group, including workerd.
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if os.getpgid(int(process.name)) != pgrp:
                continue
            for fd in (process / "fd").iterdir():
                try:
                    value = os.readlink(fd)
                except OSError:
                    continue
                if value.startswith("socket:["):
                    inodes.add(value[8:-1])
        except OSError:
            continue
    bound = set()
    for table in ("tcp", "tcp6", "udp", "udp6"):
        for line in Path("/proc/net", table).read_text().splitlines()[1:]:
            fields = line.split()
            if fields[9] not in inodes or (table.startswith("tcp") and fields[3] != "0A"):
                continue
            raw, port = fields[1].split(":")
            addr = ipaddress.ip_address(b"".join(
                bytes.fromhex(raw[i:i + 8])[::-1] for i in range(0, len(raw), 8)))
            mapped = getattr(addr, "ipv4_mapped", None)
            if not (mapped or addr).is_loopback:
                raise RuntimeError(f"Refusing non-loopback listener: {addr}")
            bound.add((table, str(addr), int(port, 16)))
    return sorted(bound)


def weed_command(tools, directory, local):
    internal = ("master.port", "master.port.grpc", "filer.port", "filer.port.grpc",
                "volume.port", "volume.port.grpc", "s3.port.grpc", "admin.port", "admin.port.grpc")
    assigned = ports(len(internal) + 1)
    local["port"] = assigned[0]
    user = {"name": "local-probe", "credentials": [{"accessKey": local["accessKeyId"],
            "secretKey": local["secretAccessKey"]}], "actions": ["Admin", "Read", "Write", "List", "Tagging"]}
    return {"identities": [user]}, [
        str(tools / "bin/weed"), "mini",
        f"-ip={HOST}", f"-ip.bind={HOST}", "-master.telemetry=false", "-admin.ui=false",
        "-admin.allowInsecureBind=false", "-admin.port.legacy=0",
        "-webdav=false", "-vector=false", "-mq.broker=false", "-s3.port.iceberg=0",
        "-s3.port.lance=0", "-s3.iam=false", "-s3.autoCreateBucket=false",
        "-s3.region=us-east-1", f"-s3.port={local['port']}",
        "-s3.preStopSeconds=0", "-volume.preStopSeconds=0", "-stopTimeoutSeconds=2",
        "-master.volumePreallocate=false", "-master.volumeSizeLimitMB=64", "-volume.max=10",
        "-s3.config=/dev/stdin", f"-dir={directory}", f"-grpc.localSocketDir={directory}",
        f"-filer.localSocket={directory / 'f.sock'}", f"-s3.localFilerSocket={directory / 'f.sock'}",
        f"-s3.localSocket={directory / 's.sock'}",
        *(f"-{name}={port}" for name, port in zip(internal, assigned[1:], strict=True))
    ]


@contextlib.contextmanager
def startup(config):
    # SeaweedFS reopens its config. A pipe would be empty on the second
    # read. Use one sealed, anonymous memory descriptor as child stdin.
    fd = os.memfd_create("local-probe", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        payload = json.dumps(config).encode("ascii")
        if os.write(fd, payload) != len(payload):
            raise OSError("Incomplete local service configuration")
        # Linux UAPI <linux/fcntl.h>. Some standalone Python builds
        # omit these constants despite exposing memfd_create.
        add_seals = getattr(fcntl, "F_ADD_SEALS", 1033)
        seals = (getattr(fcntl, "F_SEAL_SEAL", 1) | getattr(fcntl, "F_SEAL_SHRINK", 2)
                 | getattr(fcntl, "F_SEAL_GROW", 4) | getattr(fcntl, "F_SEAL_WRITE", 8))
        fcntl.fcntl(fd, add_seals, seals)
        os.lseek(fd, 0, os.SEEK_SET)
        yield fd
    finally:
        os.close(fd)


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(timeout=4)


@contextlib.contextmanager
def serve(provider, tools):
    tools = Path(tools).resolve(strict=True)
    metadata = tools.stat()
    if not tools.is_dir() or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077:
        raise ValueError("Provide a private tools directory owned by this user (mode 0700)")
    with tempfile.TemporaryDirectory(dir=tools, prefix="run-") as path:
        directory = Path(path)
        local = {"bucket": BUCKET, "accessKeyId": "LOCAL" + secrets.token_hex(9),
                 "secretAccessKey": secrets.token_hex(24)}
        if provider == "seaweedfs":
            if len(os.fsencode(path)) > 75:
                raise ValueError("Use a shorter tools path for the local control sockets")
            if Path("/etc/seaweedfs").exists() or Path("/usr/local/etc/seaweedfs").exists():
                raise RuntimeError("Run on a clean host, avoiding system SeaweedFS configuration.")
            config, cmd = weed_command(tools, directory, local)
            local.update(region="us-east-1", prefix="")
        elif provider == "miniflare":
            local.update(port=ports(1)[0], region="auto", prefix="/cdn-cgi/local/r2/s3")
            config = local
            cmd = ["node", str(ROOT / "r2-local.mjs")]
        else:
            raise ValueError(provider)
        env = dict(PATH=os.environ["PATH"], HOME=path, TMPDIR=path, XDG_CONFIG_HOME=path, XDG_CACHE_HOME=path,
                   WRANGLER_SEND_METRICS="false", GOMAXPROCS="2", GOMEMLIMIT="256MiB", NO_PROXY=HOST,
                   AWS_EC2_METADATA_DISABLED="true", LOCAL_LAB_TOOLS=str(tools))
        with startup(config) as stream:
            proc = subprocess.Popen(cmd, cwd=path, env=env, stdin=stream,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            deadline = time.monotonic() + 50
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"{provider} exited with code {proc.returncode}")
                if provider == "miniflare" and not (directory / "ready").exists():
                    time.sleep(0.1)
                    continue
                try:
                    with socket.create_connection((HOST, local["port"]), timeout=0.25):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"{provider} did not become ready")
            opened = listeners(proc.pid)
            if not any(item[2] == local["port"] for item in opened):
                raise RuntimeError("Could not attribute S3 listener to the new process group")
            yield local, len(opened)
            if proc.poll() is not None:
                raise RuntimeError("Provider exited unexpectedly")
            listeners(proc.pid)
        finally:
            stop(proc)
