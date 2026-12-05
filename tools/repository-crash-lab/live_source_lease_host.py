"""Native-lease lab adapter: explicit subprocess, no spawn resource tracker.

Reuse the accepted host protocol on exactly two private inherited sockets.
No Repository directory/Pack descriptors are passed to the child. No host
or helper is permitted to outlive the observer's checked lease close.
"""
from multiprocessing import Pipe
from multiprocessing.connection import Connection
import os
from pathlib import Path
import secrets
import subprocess
import sys

from private_anchor_io import Identity
from checkpoint_provider import parse, wire
from checkpoint_provider_process import Host, TIMEOUT, _worker
from intent_model import Binding, InvalidIntent
from recovery_proposal import require


class LeaseHost(Host):
    def __init__(self, identity, binding, suite, history, namespace):
        self.epoch = secrets.token_hex(32)
        self.events = []
        self._read, r = Pipe()
        self._control, c = Pipe()
        self._process = None
        self._stopped = False
        try:
            self._process = subprocess.Popen(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--worker",
                 str(r.fileno()), str(c.fileno()), identity.repository.hex(),
                 identity.ledger.hex(), binding.transaction, binding.pack,
                 binding.digest, str(binding.length), str(suite), self.epoch,
                 history.hex()],
                close_fds=True, pass_fds=(r.fileno(), c.fileno()))
            r.close()
            c.close()
            self.pid = self._process.pid
            require(self.pid != os.getpid() and self.pid > 0, "host not separate")
            ready = parse(self._receive(self._control))
            require(ready == dict(ready=True, pid=self.pid, epoch=self.epoch, generation=1),
                    "wrong host handshake")
            proc = Path(f"/proc/{self.pid}/fd")
            inventory = {p.name: os.readlink(p) for p in proc.iterdir()}
            require(not any(v == str(namespace) or v.startswith(str(namespace)+"/")
                            for v in inventory.values()), "host inherited namespace descriptor")
            self.events.append(dict(kind="start", ready=ready, parent=os.getpid(),
                                    repository=identity.repository.hex(), ledger=identity.ledger.hex(),
                                    binding=binding.__dict__, suite=suite, history=history.hex(),
                                    fd_inventory=inventory))
        except BaseException:
            r.close()
            c.close()
            self._cleanup()
            raise

    @property
    def active_child(self):
        # Never pass a stopped/reaped child as a live snapshot exception.
        return None if self._stopped else self._process

    @property
    def read_fd(self):
        return None if self._stopped else self._read.fileno()

    def _exchange(self, channel, raw, kind):
        # InvalidIntent is a ValueError; the inherited generic transport
        # handler would otherwise misclassify this known terminal state.
        # Record the refused attempt without touching the closed descriptor.
        if self._stopped:
            self.events.append(dict(kind=kind, request=raw.decode("ascii"),
                                    response=None, error="host unavailable"))
            raise InvalidIntent("host unavailable")
        return super()._exchange(channel, raw, kind)

    def stop(self):
        require(not self._stopped, "host already stopped")
        try:
            reply = parse(self._exchange(self._control, wire(dict(op="stop")), "control"))
            require(reply == {"stopped": True}, "host stop not acknowledged")
            code = self._process.wait(timeout=TIMEOUT)
            require(code == 0, "host failed to exit")
            self.events.append(dict(kind="exit", exitcode=code))
        finally:
            self._cleanup()

    def _cleanup(self):
        self._stopped = True
        self._read.close()
        self._control.close()
        if self._process is not None and self._process.poll() is None:
            self._process.kill()
            self._process.wait(timeout=TIMEOUT)


if __name__ == "__main__":
    (mode, r, c, repo, lid, tx, pack, digest, length, suite, epoch, history) = sys.argv[1:]
    require(mode == "--worker", "invalid worker mode")
    _worker(Connection(int(r)), Connection(int(c)),
            Identity(bytes.fromhex(repo), bytes.fromhex(lid)),
            Binding(tx, pack, digest, int(length)), int(suite), epoch, bytes.fromhex(history))
