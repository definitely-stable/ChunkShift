"""Hosted Linux disposable ext4 live source and native lease composition."""
import json
import os
import sys

from integrated_crash_oracle import require, sha, fixture_witness
from private_anchor_io import Identity, inode
from lease_lifetime_cases import assert_no_children, contend
from run_anchor_lease_lifetime import run_matrix
from run_reconciliation_negative import capture
from run_reconciliation_unstable import write_exact, sync_dir
from run_integrated_pack_observation import run_observer
from pack_observation_oracle import verify, verify_inventory, verifier_receipt
from pack_lease_trace_oracle import witness, reject_unlock_control
from pack_fd_lifecycle import prove
from live_source_lease_oracle import (CASES, MODES, scope_for, verify_outcome,
                                      verify_provider, verify_provider_stages, verify_child_receipts)
from intent_framing import encode_history
from intent_model import Binding, Kind, Record
from anchor_framing import Record as AnchorRecord, encode
from run import LAB, invoke


def case(mode, point, device, source, data, anchors, evidence):
    suite, name = mode.split("-", 1)
    count, present, cp_count, _, _, _, _ = CASES[name]
    gap = name == "lease-gap"
    suite_id = 2 if suite == "sha256" else 1
    pinned = evidence/(suite+"-source.pack")
    if not pinned.exists():
        fixture = invoke(["integrated-fixture", suite, pinned], evidence, suite+"-fixture")
    else:
        fixture = json.loads((evidence/(suite+"-fixture.stdout")).read_text(encoding="utf-8"))
    raw = pinned.read_bytes()
    fixture_witness(raw, fixture, suite)
    identity = Identity(bytes.fromhex("cd"*32), bytes.fromhex("ab"*32))
    binding = Binding("01"*32, fixture["pack_id"], sha(raw), len(raw))
    history = (Record(Kind.INTENT, binding), Record(Kind.PREPARED, binding))
    # Independently provisioned source history before namespace creation.
    host_history, _ = encode_history(identity.ledger, history[:cp_count])
    other = Binding("ee"*32, "dd"*32, "cc"*32, 236)
    newer, _ = encode_history(identity.ledger, history[:cp_count]+(Record(Kind.INTENT, other),))
    history_file=evidence/(mode+"-external-ledger.bin")
    newer_file=evidence/(mode+"-external-newer.bin")
    with history_file.open("xb") as stream:
        stream.write(host_history)
    with newer_file.open("xb") as stream:
        stream.write(newer)
    history_digest=sha(host_history)
    ledger, anchor = encode_history(identity.ledger, history[:count])
    path = point/mode
    path.mkdir(mode=0o700)
    write_exact(path/"anchor.lab", encode(AnchorRecord(identity, anchor)), True)
    write_exact(path/"intent.lab", ledger, True)
    if present:
        write_exact(path/"pack.lab", raw, True)
    sync_dir(path)
    sync_dir(point)
    dev, ino = inode(path.stat())
    require(dev == device.stat().st_rdev, "wrong fixture device")
    owner_ino = (path/"pack.lab").stat().st_ino if present else 0
    before = capture(path, None, evidence, mode+"-before")
    label = mode+"-observer"
    command = [sys.executable, "-B", str(LAB/"live_source_lease_observer.py"),
               str(path), str(evidence), label, str(dev), str(ino),
               identity.repository.hex(), identity.ledger.hex(), binding.transaction,
               binding.pack, binding.digest, str(binding.length), str(owner_ino),
               str(suite_id), scope_for(count, present), name,
               host_history.hex(), newer.hex(), history_digest]
    row, traces = run_observer(command, evidence, label)
    verify_outcome(mode, row, history_digest)
    pids=verify_provider(mode, row, host_history, newer, binding, identity, suite_id, path)
    verify_child_receipts(mode,row,evidence,label,pids)
    lifecycle = prove(traces, row["pid"], row["lease_fd"], path, command[2],
                      row["verifiers"], gap=gap)
    require(lifecycle["continuous"] is not gap, "lease trace differs")
    trace_receipt = (reject_unlock_control(traces, row, path, command[2]) if gap
                     else witness(traces, row, path, command[2]))
    stages = verify_provider_stages(traces, row, path, evidence, label,
                                    LAB/"live_source_lease_host.py", pids)
    for phase, field in (("issue", "issued"), ("consume", "consumed")):
        require(json.loads((evidence/(label+"-"+phase+".json")).read_text()) == row[field],
                "stage receipt differs")
    revoked = evidence/(label+"-revoke.json")
    require(revoked.exists() is gap, "revoke marker inventory differs")
    if gap:
        require(json.loads(revoked.read_text()) == dict(
            state="closed", lease_id=row["issued"]["lease_id"]), "wrong revoke receipt")
    after = capture(path, None, evidence, mode+"-after")
    original_mode = suite+"-"+("prepared-present" if count==2 else
                              "intent-present" if present else "intent-absent")
    verdict = verify(original_mode, row, before, after, fixture, raw)
    for phase in ("first", "second"):
        for member in before["members"]:
            require((evidence/(label+"-"+phase+"-"+member+".bin")).read_bytes() ==
                    (evidence/(mode+"-before-"+member+".bin")).read_bytes(),
                    "snapshot differs from actual fixture")
    require({p.name for p in evidence.glob(label+"-*.bin")} ==
            {label+"-"+phase+"-"+member+".bin" for phase in ("first","second")
             for member in before["members"]}, "snapshot image inventory differs")
    if present:
        for phase, receipt in zip(("first", "second"), row["verifiers"]):
            prefix=label+"-"+phase
            marker=json.loads((evidence/(prefix+"-ready.json")).read_text())
            actual=json.loads((evidence/(prefix+".stdout")).read_text())
            require(actual==receipt and (evidence/(prefix+"-release.txt")).read_bytes()==b"verify\n",
                    "verifier receipt differs")
            inventory=json.loads((evidence/(prefix+"-fd-inventory.json")).read_text())
            verify_inventory(inventory, receipt, before["directory"]["inode"],
                             before["members"]["pack.lab"]["inode"], path)
            verifier_receipt(marker, actual, receipt["pid"], receipt["fd"],
                             before["members"]["pack.lab"]["inode"], receipt["mount"], raw, suite, fixture)
    require(history_file.read_bytes()==host_history and newer_file.read_bytes()==newer and pinned.read_bytes()==raw,
            "external source changed")
    assert_no_children(evidence, mode+"-after-observer")
    final=contend(path, evidence, mode+"-final", "acquired")
    return dict(mode=mode, suite=suite, count=count, present=present, checkpoint_count=cp_count,
                observer=row, verdict=verdict, unchanged=True,
                authority="NONE", ack_status="UNKNOWN", final_contention=final,
                lifecycle=lifecycle, lease_trace=trace_receipt, stages=stages,
                outcome="pass")


if __name__ == "__main__":
    run_matrix(MODES, case, evidence_name="repository-live-source-lease-evidence",
               qualification="live-source-lease-only")
