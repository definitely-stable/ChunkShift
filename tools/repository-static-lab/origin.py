"""One disposable nginx worker for a local read-only origin and cache."""

from contextlib import contextmanager, ExitStack
from pathlib import Path
import json
import signal
import socket
import subprocess
import time


def require(ok, message):
    if not ok:
        raise ValueError(message)


def configure(ports):
    base = """
        daemon off;
        master_process off;
        pid nginx.pid;
        error_log error.log notice;
        worker_shutdown_timeout 2s;
        events { worker_connections 128; }
        http {
            default_type application/octet-stream;
            gzip off;
            etag on;
            client_body_temp_path body;
            proxy_temp_path proxy;
            fastcgi_temp_path fcgi;
            uwsgi_temp_path uwsgi;
            scgi_temp_path scgi;
            log_format sample escape=json '["$request_method","$uri","$http_range",'
                '$status,$body_bytes_sent,"$upstream_cache_status","$sent_http_content_type",'
                '$connection,"$http_if_match"]';
            access_log off;
            proxy_cache_path data keys_zone=trial:2m max_size=32m inactive=5m;
    """
    for name in ("origin", "limited"):
        count = 8 if name == "origin" else 1
        base += f"""
            server {{
                listen 127.0.0.1:{ports[name]};
                root writer/objects;
                access_log {name}.jsonl sample;
                max_ranges {count};
                location / {{ limit_except GET {{ deny all; }} }}
            }}
        """
    return base + f"""
            server {{
                listen 127.0.0.1:{ports['edge']};
                access_log edge.jsonl sample;
                location / {{
                    limit_except GET {{ deny all; }}
                    proxy_pass http://127.0.0.1:{ports['origin']};
                    proxy_cache trial;
                    proxy_cache_key $uri;
                    proxy_cache_lock on;
                    proxy_cache_valid 200 5m;
                    proxy_force_ranges on;
                    max_ranges 8;
                }}
                location = /ref-main.head {{
                    limit_except GET {{ deny all; }}
                    proxy_pass http://127.0.0.1:{ports['origin']};
                }}
            }}
        }}
    """


@contextmanager
def serve(nginx, root):
    (root / "logs").mkdir()
    with ExitStack() as stack:
        ports = {}
        for name in ("origin", "limited", "edge"):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            ports[name] = sock.getsockname()[1]
        (root / "trial.conf").write_text(configure(ports), encoding="ascii")
    args = [str(nginx), "-p", str(root) + "/", "-c", "trial.conf"]
    process = subprocess.Popen(args, cwd=root, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL)
    try:
        until = time.monotonic() + 5
        for port in ports.values():
            while True:
                require(process.poll() is None, "nginx stopped before admission")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.2):
                        break
                except OSError:
                    require(time.monotonic() < until, "nginx startup timeout")
                    time.sleep(.025)
        yield ports
        require(process.poll() is None, "nginx stopped during transfer")
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGQUIT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
        require(process.returncode == 0, "nginx abnormal termination")


def records(root, name):
    rows = []
    objects = {}
    connections = {}
    for line in (root / (name + ".jsonl")).read_text().splitlines():
        verb, uri, intervals, status, size, state, content, connection, tag = json.loads(line)
        # Keep topology and range bytes without per-run object names,
        # socket numbers, timestamps or opaque validators.
        key = Path(uri)
        require(key.suffix in (".head", ".gen", ".root", ".gic", ".gix", ".csm", ".pack"),
                "unexpected object")
        label = objects.setdefault(uri, str(len(objects)) + key.suffix)
        rows.append(dict(method=verb, key=label, ranges=intervals, code=status, size=size,
                         cache=state, content=content.split(";")[0],
                         connection=connections.setdefault(connection, len(connections)),
                         conditional=tag not in ("", "-")))
    return rows
