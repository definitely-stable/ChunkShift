import unittest

from sqlite_pack_publication_oracle import PACK_BYTES
from sqlite_pack_generation_rotation_oracle import (
    QUALIFICATION, WORKER_MODES, MARKS, PACK_REL,
    expected_rot_states, verify_gen_meta, verify_shared_fdinfo, verify_exclusive_fdinfo,
    parse_rot_trace, qualify_rot_trace,
)

D = "/tmp/chunkshift-sqlite-packrot-example/mount/blake3-pinned-reader-blocks-rotation"
DB = D + "/resource.db"
J = DB + "-journal"
HEX = "b" * 64


def _mark(p):
    n = len("CS_MARK:" + p + "\n")
    return f'write(1<pipe:[1]>, "CS_MARK:{p}\\n", {n}) = {n}'


def _launch(mode):
    return (f'execve("/usr/bin/python", ["/usr/bin/python", "-B", '
            f'"/repo/run_sqlite_pack_generation_rotation.py", "--worker", "{DB}", "{mode}", '
            f'"/out/src.pack", "/out/inspect.json"], 0x1 /* 1 var */) = 0')


def _trace(mode, *, partial=False):
    if mode == "blocked-writer":
        return [
            _launch(mode), _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = -1 EAGAIN (Resource temporarily unavailable)',
            _mark("lease-busy"), f'close(3<{D}>) = 0', _mark("lease-released"),
        ]
    if mode == "pinned-read-park":
        lines = [
            _launch(mode), _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_SH|LOCK_NB) = 0',
            _mark("lease-acquired"), _mark("read-entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDONLY|O_CLOEXEC) = 4<{DB}>',
            f'close(4<{DB}>) = 0',
            _mark("pack-verified"), _mark("pinned-park"),
        ]
        if partial:
            lines.append("read(0<pipe:[2]>,  <unfinished ...>")
        else:
            lines.extend([_mark("released"), _mark("read-returned"), f'close(3<{D}>) = 0', _mark("lease-released")])
        return lines
    if mode in ("pinned-read-gB", "pinned-read-gA"):
        return [
            _launch(mode), _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_SH|LOCK_NB) = 0',
            _mark("lease-acquired"), _mark("read-entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDONLY|O_CLOEXEC) = 4<{DB}>',
            f'close(4<{DB}>) = 0',
            _mark("pack-verified"), _mark("read-returned"),
            f'close(3<{D}>) = 0', _mark("lease-released"),
        ]
    if mode in ("rotate-gB", "owner-B-rotate"):
        return [
            _launch(mode), _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
            _mark("lease-acquired"), _mark("pack-verified"),
            _mark("prepare-entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
            _mark("before-begin"), _mark("locked"), _mark("before-commit"),
            f'pwrite64(4<{DB}>, "p", 4, 0) = 4',
            f'fdatasync(4<{DB}>) = 0',
            _mark("after-commit"), f'close(4<{DB}>) = 0', _mark("prepare-returned"),
            _mark("publish-entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
            _mark("before-begin"), _mark("locked"),
            f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 5<{J}>',
            f'pwrite64(5<{J}>, "j", 4, 0) = 4',
            _mark("after-ref"), _mark("after-record"), _mark("before-commit"),
            f'fdatasync(5<{J}>) = 0',
            f'pwrite64(4<{DB}>, "d", 4, 0) = 4',
            f'fdatasync(4<{DB}>) = 0',
            f'close(5<{J}>) = 0',
            f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0',
            _mark("after-commit"), f'close(4<{DB}>) = 0', _mark("publish-returned"),
            f'close(3<{D}>) = 0', _mark("lease-released"),
        ]
    if mode == "cut-before-gB-commit":
        lines = [
            _launch(mode), _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
            _mark("lease-acquired"), _mark("pack-verified"),
            _mark("publish-entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
            _mark("before-begin"), _mark("locked"),
            f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 5<{J}>',
            f'pwrite64(5<{J}>, "j", 4, 0) = 4',
            _mark("after-ref"), _mark("after-record"), _mark("before-commit"),
            "read(0<pipe:[2]>,  <unfinished ...>",
        ]
        if not partial:
            lines.append("+++ killed by SIGKILL +++")
        return lines
    return [
        _launch(mode), _mark("lease-open"),
        f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
        f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
        _mark("lease-acquired"), _mark("pack-verified"),
        _mark("publish-entry"),
        f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
        _mark("before-begin"), _mark("locked"),
        f'close(4<{DB}>) = 0', _mark("publish-returned"),
        f'close(3<{D}>) = 0', _mark("lease-released"),
    ]


class Tests(unittest.TestCase):
    def test_states_and_meta(self):
        states = expected_rot_states()
        self.assertEqual(QUALIFICATION, "SQLITE_PACK_GENERATION_ROTATION_ONLY")
        self.assertEqual(states["after_gB_A"]["ref"], "gB")
        self.assertEqual(states["after_gB_A"]["revision"], 2)
        self.assertEqual(states["after_gB_B"]["owner"], "B")
        self.assertEqual(states["after_gB_B"]["epoch"], 2)
        self.assertEqual(states["after_gB_B"]["revision"], 2)
        for gen in ("gA", "gB"):
            verify_gen_meta(dict(candidate=gen, suite="blake3", pack_file=PACK_REL[gen],
                                 pack_id=HEX, pack_digest=HEX, bytes=PACK_BYTES, frames=[{}, {}]),
                            gen, "blake3", HEX, HEX)
        verify_shared_fdinfo("lock:\t1: FLOCK  ADVISORY  READ 123 00:1a:2 0 EOF\n")
        verify_exclusive_fdinfo("lock:\t1: FLOCK  ADVISORY  WRITE 123 00:1a:2 0 EOF\n")
        with self.assertRaises(AssertionError):
            verify_shared_fdinfo("lock:\t1: FLOCK  ADVISORY  WRITE 123 00:1a:2 0 EOF\n")

    def test_all_positive_modes(self):
        for mode in WORKER_MODES:
            if mode == "cut-before-gB-commit":
                pe = parse_rot_trace("\n".join(_trace(mode, partial=True)), D, mode, partial=True)
                ev = parse_rot_trace("\n".join(_trace(mode, partial=False)), D, mode, killed=True)
                w = qualify_rot_trace(ev, mode, parked=pe)
                self.assertTrue(w["killed"] and w["lease_held_at_kill"])
            elif mode == "pinned-read-park":
                pe = parse_rot_trace("\n".join(_trace(mode, partial=True)), D, mode, partial=True)
                self.assertEqual([e[1] for e in pe if e[0] == "mark"], MARKS["pinned-read-park-prefix"])
                ev = parse_rot_trace("\n".join(_trace(mode, partial=False)), D, mode)
                w = qualify_rot_trace(ev, mode, parked=pe)
                self.assertFalse(w["killed"])
                self.assertEqual(w["db_writes"], 0)
            else:
                ev = parse_rot_trace("\n".join(_trace(mode)), D, mode)
                w = qualify_rot_trace(ev, mode)
                self.assertFalse(w["killed"])

    def test_negative_mutations(self):
        # blocked-writer must not open DB
        bw = _trace("blocked-writer")
        bw.insert(4, f'openat(AT_FDCWD, "{DB}", O_RDONLY|O_CLOEXEC) = 4<{DB}>')
        bw.insert(5, f'close(4<{DB}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_rot_trace(parse_rot_trace("\n".join(bw), D, "blocked-writer"), "blocked-writer")
        # guard-conflict must not mutate DB
        gc = _trace("guard-conflict")
        gc.insert(gc.index(f'close(4<{DB}>) = 0'), f'pwrite64(4<{DB}>, "x", 4, 0) = 4')
        with self.assertRaises(AssertionError):
            qualify_rot_trace(parse_rot_trace("\n".join(gc), D, "guard-conflict"), "guard-conflict")
        # pinned-read-gB must use O_RDONLY
        pr = [l.replace("O_RDONLY|O_CLOEXEC", "O_RDWR|O_CLOEXEC") for l in _trace("pinned-read-gB")]
        with self.assertRaises(AssertionError):
            qualify_rot_trace(parse_rot_trace("\n".join(pr), D, "pinned-read-gB"), "pinned-read-gB")
        # cut-before-gB-commit must not close lease before kill
        cut = _trace("cut-before-gB-commit")
        cut.insert(-1, f'close(3<{D}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_rot_trace(parse_rot_trace("\n".join(cut), D, "cut-before-gB-commit", killed=True),
                               "cut-before-gB-commit")

    def test_pinned_read_gA_journal_inspection(self):
        # Allow O_RDONLY journal header inspection after pre-commit SIGKILL.
        ro_j = _trace("pinned-read-gA")
        idx = ro_j.index(f'close(4<{DB}>) = 0')
        ro_j.insert(idx, f'openat(AT_FDCWD, "{J}", O_RDONLY|O_CLOEXEC) = 5<{J}>')
        ro_j.insert(idx + 1, f'close(5<{J}>) = 0')
        w = qualify_rot_trace(parse_rot_trace("\n".join(ro_j), D, "pinned-read-gA"), "pinned-read-gA")
        self.assertEqual(w["db_writes"], 0)
        # Reject O_RDWR journal open.
        rw_j = [l.replace(f'"{J}", O_RDONLY|O_CLOEXEC', f'"{J}", O_RDWR|O_CLOEXEC') for l in ro_j]
        with self.assertRaises(AssertionError):
            qualify_rot_trace(parse_rot_trace("\n".join(rw_j), D, "pinned-read-gA"), "pinned-read-gA")
        # Reject mutation during pinned-read-gA.
        mut_j = list(ro_j)
        mut_j.insert(idx + 1, f'pwrite64(4<{DB}>, "x", 4, 0) = 4')
        with self.assertRaises(AssertionError):
            qualify_rot_trace(parse_rot_trace("\n".join(mut_j), D, "pinned-read-gA"), "pinned-read-gA")
        # Reject journal open on pinned-read-gB.
        gb_j = _trace("pinned-read-gB")
        gidx = gb_j.index(f'close(4<{DB}>) = 0')
        gb_j.insert(gidx, f'openat(AT_FDCWD, "{J}", O_RDONLY|O_CLOEXEC) = 5<{J}>')
        gb_j.insert(gidx + 1, f'close(5<{J}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_rot_trace(parse_rot_trace("\n".join(gb_j), D, "pinned-read-gB"), "pinned-read-gB")


if __name__ == "__main__":
    unittest.main()
