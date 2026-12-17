"""Clean-unmount image reattachment evidence, not ext4 crash replay."""
import re
from pathlib import PurePosixPath

from sqlite_reopen_extent import Image,SIZE
from sqlite_reopen_oracle import (SOURCES,DB,J,NONCLAIMS as BASE,canonical,need,digest,
    extract,admission,expected_reply,io_trace,qualify_trace,CONFIG,prediction)
from sqlite_journal_sync_eio_oracle import mount_evidence

QUALIFICATION="SQLITE_CLEAN_IMAGE_REMOUNT_ONLY"
NONCLAIMS=dict(BASE,restored_fileset_only=False,clean_image_remount_only=True,
               filesystem_replay_qualified=False,dirty_filesystem_recovery_qualified=False)
ENGINE=dict(kind="ENGINE_REOPEN",operations=0,config=CONFIG)


def phases(source):
    need(source in SOURCES,"source label")
    return ("initial-ro","engine-rw","final-ro") if source=="db-fault" else ("initial-ro",)


def probes(phase):
    need(phase in ("initial-ro","engine-rw","final-ro"),"phase")
    if phase=="engine-rw":
        return (("recover","exact"),)
    kind="ro" if phase=="initial-ro" else "recovered"
    return ((kind,"exact"),(kind,"changed"))


def mount_record(row,phase):
    need(set(row)=={"mode","loop","loop_identity","backing","mountpoint","device","root_device",
                    "source","fstype","options","effective","block_ro","statvfs_ro","capacity"},"mount fields")
    ro=phase!="engine-rw"
    need(row["mode"]==("ro" if ro else "rw") and row["fstype"]=="ext4" and
         re.fullmatch(r"/dev/loop[0-9]+",row["loop"]) and row["source"]==row["loop"] and
         re.fullmatch(r"[0-9]+:[0-9]+",row["loop_identity"]) and
         type(row["device"]) is int and row["device"]>0 and
         type(row["root_device"]) is int and row["root_device"]==row["device"] and
         type(row["block_ro"]) is int and row["block_ro"]==int(ro) and
         type(row["statvfs_ro"]) is bool and row["statvfs_ro"]==ro and
         type(row["capacity"]) is int and row["capacity"]==SIZE,"mount identity/mode")
    # Decode the Linux dev_t representation independently of the host
    # running the offline auditor (including Windows regression tests).
    dev=row["device"]
    major=((dev>>8)&0xfff)|((dev>>32)&~0xfff)
    minor=(dev&0xff)|((dev>>12)&~0xff)
    need(major==7 and row["loop_identity"]==f"{major}:{minor}","loop dev_t binding")
    point=PurePosixPath(row["mountpoint"])
    backing=PurePosixPath(row["backing"])
    need(point.is_absolute() and point.name=="mount" and
         point.parent.name.startswith("chunkshift-remount-") and backing==point.parent/"clone.img" and
         re.fullmatch(r"/[A-Za-z0-9_./-]+",str(point)),"private mount path")
    opts=row["options"].split(",")
    effective=row["effective"].splitlines()
    need(all(x in opts for x in ("nodev","nosuid","noexec","noatime")),"mount safety")
    if ro:
        need(opts.count("ro")==1 and "rw" not in opts+effective and
             any(x in opts+effective for x in ("noload","norecovery")) and
             not any(x in opts+effective for x in ("discard","errors=panic")),
             "read-only no-replay policy")
    else:
        need(not any(x in opts+effective for x in ("noload","norecovery")),"unexpected RW no-replay mode")
        mount_evidence(row["options"],row["effective"])


def probe_result(raw,directory,source,kind,binding,files):
    events=io_trace(raw,directory,kind,binding,files[DB],worker_name="run_sqlite_remount.py")
    witness=qualify_trace(events,kind,J in files)
    if kind=="recover":
        need(source=="db-fault" and binding=="exact" and J in files,"engine authorization")
        return ENGINE,{DB:files[DB]},witness
    return expected_reply(source,kind,binding),files,witness


def image_result(source,phase,before,after,files):
    need(source in SOURCES and phase in phases(source) and len(before)==len(after)==SIZE,"image/phase")
    old,old_map=Image(before).files()
    need(old==files,"pre-phase physical namespace")
    final,final_map=Image(after).files()
    need(final_map[DB]==old_map[DB],"DB extent drift")
    if phase=="engine-rw":
        need(J in old and final=={DB:old[DB]},"recovered physical file set")
        need(digest(before)!=digest(after),"engine phase image unchanged")
    else:
        need(before==after and final==old and final_map==old_map,"RO image mutation")
    return final,dict(before_sha256=digest(before),after_sha256=digest(after),
                      db_sha256=digest(final[DB]),journal_present=J in final,
                      db_blocks=final_map[DB])
