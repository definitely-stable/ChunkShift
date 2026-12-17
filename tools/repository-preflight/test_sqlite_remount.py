import unittest
from unittest.mock import patch

from sqlite_remount_oracle import (SOURCES,SIZE,phases,probes,mount_record,probe_result,image_result)
from sqlite_reopen_oracle import io_trace

D="/tmp/chunkshift-remount-example/mount/private"
DB=D+"/resource.db"


def mount(mode):
    ro=mode=="ro"
    return dict(mode=mode,loop="/dev/loop5",loop_identity="7:5",
        backing="/tmp/chunkshift-remount-example/clone.img",mountpoint="/tmp/chunkshift-remount-example/mount",
        device=1797,root_device=1797,source="/dev/loop5",fstype="ext4",
        options=("ro,norecovery" if ro else "rw,commit=600")+",nodev,nosuid,noexec,noatime",
        effective="ro\nnorecovery\n" if ro else "rw\nbarrier\ndata=ordered\nerrors=remount-ro\ncommit=600\n",
        block_ro=int(ro),statvfs_ro=ro,capacity=SIZE)


class Tests(unittest.TestCase):
    def test_population(self):
        plan=[p for s in SOURCES for p in phases(s)]
        self.assertEqual(len(plan),6)
        self.assertEqual(sum(len(probes(p)) for p in plan),11)
        self.assertEqual(plan.count("engine-rw"),1)
        with self.assertRaises(AssertionError):
            phases("other")

    def test_mount(self):
        mount_record(mount("ro"),"initial-ro")
        mount_record(mount("rw"),"engine-rw")
        for patch in (dict(block_ro=0),dict(statvfs_ro=False),dict(source="/dev/loop6"),
                      dict(root_device=0),dict(loop_identity="7:6"),
                      dict(device=2053,root_device=2053),
                      dict(options="ro,nodev,nosuid,noexec,noatime",effective="ro\n"),
                      dict(backing="/tmp/source.img"),dict(capacity=SIZE+4096)):
            with self.subTest(patch=patch),self.assertRaises(AssertionError):
                mount_record(dict(mount("ro"),**patch),"initial-ro")
        with self.assertRaises(AssertionError):
            mount_record(mount("ro"),"engine-rw")
        with self.assertRaises(AssertionError):
            mount_record(dict(mount("rw"),effective=mount("rw")["effective"]+"nobarrier\n"),"engine-rw")

    def test_phase_image_gate(self):
        # Isolate the transition gate from the separately tested ext4
        # parser. The actual hosted gate must parse full original images.
        before=b"a"*SIZE
        after=b"b"+before[1:]
        hot={"resource.db":b"db","resource.db-journal":b"journal"}
        cold={"resource.db":b"db"}
        maps={"resource.db":[100],"resource.db-journal":[200]}
        def parse(data):
            class Fake:
                def files(self):
                    return (hot,maps) if data==before else (cold,{"resource.db":[100]})
            return Fake()
        with patch("sqlite_remount_oracle.Image",side_effect=parse):
            final,witness=image_result("db-fault","initial-ro",before,before,hot)
            self.assertEqual(final,hot)
            self.assertEqual(witness["before_sha256"],witness["after_sha256"])
            final,witness=image_result("db-fault","engine-rw",before,after,hot)
            self.assertEqual(final,cold)
            self.assertFalse(witness["journal_present"])
            with self.assertRaises(AssertionError):
                image_result("db-fault","initial-ro",before,after,hot)
            with self.assertRaises(AssertionError):
                image_result("db-fault","engine-rw",before,before,hot)
            with self.assertRaises(AssertionError):
                image_result("db-control","engine-rw",before,after,hot)
            with self.assertRaises(AssertionError):
                image_result("db-fault","initial-ro",before,before,cold)

    def test_worker_binding(self):
        def mark(p):
            n=len("CS_REOPEN:"+p+"\n")
            return f'write(1<pipe:[1]>, "CS_REOPEN:{p}\\n", {n}) = {n}'
        lines=[f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_remount.py", "--worker", "{DB}", "ro", "exact"], 0x123 /* 10 vars */) = 0',
               mark("entry"),f'openat(AT_FDCWD, "{DB}", O_RDONLY|O_CLOEXEC) = 3<{DB}>',
               f'close(3<{DB}>) = 0',mark("returned")]
        raw="\n".join(lines)
        result,files,witness=probe_result(raw,D,"db-control","ro","exact",{"resource.db":b"x"})
        self.assertEqual(result["status"],"HISTORICAL_COMMIT")
        self.assertEqual(witness["db_writes"],0)
        with self.assertRaises(AssertionError):
            io_trace(raw,D,"ro","exact")
        with self.assertRaises(AssertionError):
            probe_result(raw.replace("run_sqlite_remount.py","run_sqlite_reopen.py"),D,
                         "db-control","ro","exact",files)
        with self.assertRaises(AssertionError):
            probe_result(raw.replace("O_RDONLY","O_RDWR"),D,"db-control","ro","exact",files)


if __name__=="__main__":
    unittest.main()
