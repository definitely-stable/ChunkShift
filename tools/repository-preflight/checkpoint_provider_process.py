"""Actual separate host process and two private bounded pipes (lab only)."""
import multiprocessing as mp
from multiprocessing.connection import wait
import os
import secrets

from checkpoint_provider import HostAuthority, MAX_MESSAGE, parse, shape, wire
from intent_model import InvalidIntent
from recovery_proposal import require

TIMEOUT = 15


def _worker(read, control, identity, binding, suite, epoch, history):
    try:
        authority = HostAuthority(identity, binding, suite, epoch, history)
        control.send_bytes(wire(dict(ready=True, pid=os.getpid(), epoch=epoch, generation=1)))
        while True:
            for channel in wait((control, read)):
                raw = channel.recv_bytes(MAX_MESSAGE)
                if channel is read:
                    # The observation side has no mutation or stop operation.
                    try:
                        reply = authority.read(raw)
                    except InvalidIntent:
                        reply = wire(dict(error="read-only"))
                    read.send_bytes(reply)
                    continue
                try:
                    value = parse(raw)
                    if value == {"op": "stop"}:
                        control.send_bytes(wire(dict(stopped=True)))
                        return
                    shape(value, ("op", "expected", "history"))
                    require(value["op"] == "advance" and type(value["history"]) is str,
                            "invalid host command")
                    history = bytes.fromhex(value["history"])
                    require(history.hex() == value["history"], "noncanonical host history")
                    v = authority.advance(value["expected"], history)
                    reply = dict(advanced=True, generation=v.generation,
                                 count=v.checkpoint.anchor.count)
                except (InvalidIntent, ValueError):
                    reply = dict(advanced=False)
                control.send_bytes(wire(reply))
    finally:
        read.close()
        control.close()


class Host:
    """Supervisor owns the child and control pipe, never the reader session.

    No remote endpoint discovery, network, external executable or user data.
    Spawn is deliberate on every OS; forked state is not a restart guarantee.
    """
    def __init__(self, identity, binding, suite, history):
        self.epoch = secrets.token_hex(32)
        self.events = []
        self._ctx = mp.get_context("spawn")
        self._read, r = self._ctx.Pipe()
        self._control, c = self._ctx.Pipe()
        self._process = self._ctx.Process(target=_worker, args=(
            r, c, identity, binding, suite, self.epoch, history))
        self._stopped = False
        try:
            self._process.start()
            r.close()
            c.close()
            self.pid = self._process.pid
            require(self.pid != os.getpid() and self.pid > 0, "host not separate")
            ready = parse(self._receive(self._control))
            require(ready == dict(ready=True, pid=self.pid, epoch=self.epoch, generation=1),
                    "wrong host handshake")
            self.events.append(dict(kind="start", ready=ready, parent=os.getpid(),
                                    repository=identity.repository.hex(), ledger=identity.ledger.hex(),
                                    binding=binding.__dict__, suite=suite, history=history.hex()))
        except BaseException:
            r.close()
            c.close()
            self._cleanup()
            raise

    def _receive(self, channel):
        require(channel.poll(TIMEOUT), "host response timeout")
        return channel.recv_bytes(MAX_MESSAGE)

    def _exchange(self, channel, raw, kind):
        row = dict(kind=kind, request=raw.decode("ascii"), response=None)
        try:
            require(not self._stopped, "host unavailable")
            channel.send_bytes(raw)
            response = self._receive(channel)
            row["response"] = response.decode("ascii")
            return response
        except (OSError, EOFError, ValueError) as exc:
            row["error"] = "transport failure"
            raise InvalidIntent("host transport failure") from exc
        except InvalidIntent as exc:
            row["error"] = str(exc)
            raise
        finally:
            self.events.append(row)

    def read(self, raw):
        return self._exchange(self._read, raw, "read")

    def advance(self, expected, history):
        return parse(self._exchange(self._control,
                     wire(dict(op="advance", expected=expected, history=history.hex())), "control"))

    def stop(self):
        require(not self._stopped, "host already stopped")
        try:
            reply = parse(self._exchange(self._control, wire(dict(op="stop")), "control"))
            require(reply == {"stopped": True}, "host stop not acknowledged")
            self._process.join(TIMEOUT)
            require(self._process.exitcode == 0, "host failed to exit")
            self.events.append(dict(kind="exit", exitcode=self._process.exitcode))
        finally:
            self._cleanup()

    def _cleanup(self):
        self._stopped = True
        self._read.close()
        self._control.close()
        if self._process.pid is not None:
            if self._process.is_alive():
                self._process.terminate()
                self._process.join(TIMEOUT)
                require(not self._process.is_alive(), "owned host did not terminate")
            self._process.close()

    def __enter__(self):
        return self

    def __exit__(self, typ, value, tb):
        if not self._stopped:
            if typ is None:
                self.stop()
            else:
                self._cleanup()
