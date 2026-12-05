"""Compose the live host and actual native lease, static cooperative fixture only."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import secrets
import sys

from integrated_crash_oracle import require, sha
from private_anchor_io import Identity, inode, open_dir, owned, observation
from lease_lifetime_cases import contend, fd_observation, assert_no_children, assert_only_owned_child
from integrated_pack_observer import snapshot
from integrated_pack_observation import observe
from intent_model import Binding, InvalidIntent
from recovery_proposal import Scope, Sample
from checkpoint_provider import Reader, ProviderSession
from live_source_lease_host import LeaseHost
from live_source_lease_oracle import CASES


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def marker(evidence, label, phase, row):
    with (evidence / (label + "-" + phase + ".json")).open("x", encoding="ascii",
                                                           newline="\n") as out:
        out.write(canonical(row) + "\n")


def sample(identity, binding, suite, lease_id, ordinal, snap):
    values = snap[1]
    # The static cooperative fixture has no writer during the lease. Revision
    # zero is a model assumption, NOT a durable or native change counter.
    return Sample(identity, binding, suite, lease_id, 0, ordinal, True,
                  observation(values["anchor.lab"][0]), observation(values["intent.lab"][0]),
                  observation(None), snap[2])


def capture_with_provider(lease,path,evidence,label,owner,host):
    child=host.active_child
    snap=snapshot(lease,path,evidence,label,owner,owned_provider=child)
    # The Pack-absent branch does not start a verifier. Check the same
    # process inventory at both completed snapshot boundaries regardless.
    if snap[3] is None:
        if child is None:
            assert_no_children(evidence,label+"-after-verifier")
        else:
            assert_only_owned_child(evidence,label+"-after-verifier",child)
    return snap


def attempt(call):
    try:
        return call(), None
    except InvalidIntent as exc:
        return None, str(exc)


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.getuid() != 0,
            "hosted only")
    (path, evidence, label, dev, ino, repo, lid, tx, pack_id, digest, length,
     owner_ino, suite_text, scope_text, scenario, history_hex, newer_hex, history_digest) = sys.argv[1:]
    path, evidence = Path(path), Path(evidence)
    expected, owner = (int(dev), int(ino)), (int(dev), int(owner_ino))
    identity = Identity(bytes.fromhex(repo), bytes.fromhex(lid))
    binding = Binding(tx, pack_id, digest, int(length))
    suite, scope = int(suite_text), Scope[scope_text]
    require(scenario in CASES, "invalid scenario")
    gap = scenario == "lease-gap"
    history, newer = bytes.fromhex(history_hex), bytes.fromhex(newer_hex)
    require(history.hex() == history_hex and newer.hex() == newer_hex and
            sha(history) == history_digest, "external history binding differs")
    lease_id = secrets.token_hex(32)
    new_lease_id = lease_id
    with owned(open_dir(path)) as lease:
        require(inode(os.fstat(lease)) == expected, "wrong namespace")
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ident, cloexec = fd_observation(os.getpid(), lease, path, evidence, label)
        require(tuple(ident) == expected and cloexec, "lease identity differs")
        contend(path, evidence, label+"-held", "blocked")
        with ExitStack() as stack:
            sources = []
            calls = []
            host = stack.enter_context(LeaseHost(identity, binding, suite, history, path))
            sources.append(host)
            if scenario == "stop-issue":
                host.stop()
            first_reply = None

            def transport(raw):
                nonlocal first_reply
                n = len(calls) + 1
                request = raw.decode("ascii")
                marker(evidence, label, f"source-{n}-begin", dict(request=request))
                event = dict(request=request, response=None, error=None, fd=None,
                             epoch=host.epoch, injected=False)
                try:
                    active = host
                    if n == 2 and scenario == "replay":
                        event["injected"] = True
                        response = first_reply
                    else:
                        if n == 2 and scenario == "restart":
                            active = stack.enter_context(LeaseHost(identity, binding, suite, history, path))
                            sources.append(active)
                            require(active.epoch != host.epoch, "host epoch reused")
                            host.stop()
                        if (n == 2 and scenario == "advance-before") or (n == 3 and scenario == "advance-final"):
                            require(host.advance(1, newer) == dict(advanced=True, generation=2,
                                    count=len(newer)//192), "valid host CAS refused")
                        if (n == 2 and scenario == "stop-before") or (n == 3 and scenario == "stop-final"):
                            host.stop()
                        event["fd"] = active.read_fd
                        event["epoch"] = active.epoch
                        response = active.read(raw)
                    event["response"] = response.decode("ascii")
                    if n == 1:
                        first_reply = response
                    return response
                except InvalidIntent as exc:
                    event["error"] = str(exc)
                    raise
                finally:
                    calls.append(event)
                    marker(evidence, label, f"source-{n}-end", event)

            reader = Reader(transport, identity=identity, binding=binding, suite=suite,
                            epoch=host.epoch, floor=1)
            session = ProviderSession(reader, lease_id=lease_id, revision=0, ordinal_floor=0)
            stack.callback(session.revoke)
            first = capture_with_provider(lease, path, evidence, label+"-first", owner, host)
            first_sample = sample(identity, binding, suite, lease_id, 1, first)
            token, error = attempt(lambda: session.issue(first_sample, scope))
            issued = dict(issued=token is not None, error=error, state=session.state,
                          lease_id=lease_id, ordinal=1, scope=scope.name)
            marker(evidence, label, "issue", issued)
            if gap:
                # The only intentional lease violation is this negative
                # control. Revoke before losing the lease; never renew it.
                session.revoke()
                marker(evidence, label, "revoke", dict(state=session.state, lease_id=lease_id))
                fcntl.flock(lease, fcntl.LOCK_UN)
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                new_lease_id = secrets.token_hex(32)
                require(new_lease_id != lease_id, "lease identity reused")
            second = capture_with_provider(lease, path, evidence, label+"-second", owner, host)
            require(first[:3] == second[:3] and
                    inode(os.fstat(lease)) == inode(path.stat()) == expected,
                    "unstable physical snapshots")
            fresh = sample(identity, binding, suite, new_lease_id, 2, second)
            receipt, error = attempt(lambda: session.consume(token, fresh, scope))
            require(receipt is None or
                    (receipt.scope is scope and receipt.authority == "NONE" and
                     receipt.ack_status == "UNKNOWN"), "receipt granted authority")
            _, replay_error = attempt(lambda: session.consume(token, fresh, scope))
            _, issue_error = attempt(lambda: session.issue(first_sample, scope))
            require(replay_error == "foreign or reused provider proposal" and
                    issue_error == "provider session already used" and session.state == "closed",
                    "session reused")
            consumed = dict(validated=receipt is not None, error=error,
                            replay_denied=True, reissue_denied=True, state=session.state,
                            lease_id=new_lease_id, ordinal=2, authority="NONE",
                            ack_status="UNKNOWN")
            marker(evidence, label, "consume", consumed)
            snapshots = []
            for phase, snap in (("first", first), ("second", second)):
                files = {}
                for name, (raw, file_id) in snap[1].items():
                    if raw is not None:
                        with (evidence / (label+"-"+phase+"-"+name+".bin")).open("xb") as out:
                            out.write(raw)
                        files[name] = dict(bytes=len(raw), sha256=sha(raw), inode=list(file_id))
                snapshots.append(dict(phase=phase, names=snap[0], files=files))
            verdict = observe(identity, first_sample.current, first_sample.ledger,
                              first_sample.temporary, binding, first_sample.pack,
                              stable_exclusive=True)
            row = dict(pid=os.getpid(), lease_fd=lease, directory_inode=ident,
                       cloexec=cloexec, names=first[0], files=snapshots[0]["files"],
                       owned=first[2].owned, stable_twice=True, contention="blocked",
                       pair=verdict.pair.name, verdict=verdict.verdict.name,
                       authority="NONE", snapshots=snapshots,
                       verifiers=[s[3] for s in (first, second) if s[3] is not None],
                       history_sha256=history_digest, issued=issued, consumed=consumed,
                       gap=gap, revision=0, scenario=scenario)
        # ExitStack closes/reaps every provider process before checked lease close.
        assert_no_children(evidence,label+"-after-provider")
        transcript = dict(calls=calls, sources=[h.events for h in sources])
        marker(evidence, label, "provider-transcript", transcript)
        row["provider"] = transcript
    row["lease_closed"] = True
    print(json.dumps(row))


if __name__ == "__main__":
    main()
