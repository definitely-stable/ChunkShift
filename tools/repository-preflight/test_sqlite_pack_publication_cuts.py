import unittest

from sqlite_pack_publication_cuts_oracle import (
    PACK_NAME, PACK_BYTES, WORKER_MODES, CUT_MODES, PARK_MARKS,
    expected_pub_states, verify_meta, verify_inspection, verify_build_complete,
    verify_fdinfo, verify_contender, parse_cuts_trace, qualify_cuts_trace,
)

D = "/tmp/chunkshift-sqlite-packcuts-example/mount/blake3-cut-before-publish-commit"
DB = D + "/resource.db"
J = DB + "-journal"
HEX = "a" * 64


def _mark(p):
    n = len("CS_MARK:" + p + "\n")
    return f'write(1<pipe:[1]>, "CS_MARK:{p}\\n", {n}) = {n}'


def _launch(mode):
    return f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_pack_publication_cuts.py", "--worker", "{DB}", "{mode}", "/out/src.pack", "/out/inspect.json"], 0x1 /* 1 var */) = 0'


def _trace(mode, *, partial=False):
    if mode == "cut-before-prepare-commit":
        lines = [
            _launch(mode), _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
            _mark("lease-acquired"), _mark("pack-verified"),
            _mark("prepare-entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
            _mark("before-begin"), _mark("locked"), _mark("before-commit"),
            "read(0<pipe:[2]>,  <unfinished ...>",
        ]
        if not partial:
            lines.append("+++ killed by SIGKILL +++")
        return lines
    if mode in ("cut-before-publish-commit", "takeover-fences-killed-owner-retry"):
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
    if mode == "cut-after-publish-before-ack":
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
            f'fdatasync(5<{J}>) = 0',
            f'pwrite64(4<{DB}>, "d", 4, 0) = 4',
            f'fdatasync(4<{DB}>) = 0',
            f'close(5<{J}>) = 0',
            f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0',
            _mark("after-commit"),
            "read(0<pipe:[2]>,  <unfinished ...>",
        ]
        if not partial:
            lines.append("+++ killed by SIGKILL +++")
        return lines
    if mode == "pinned-read":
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
    def test_helpers(self):
        states = expected_pub_states()
        self.assertEqual(states["after_publish"]["ref"], "gA")
        self.assertEqual(states["after_gap_setup"]["epoch"], 2)
        verify_meta(dict(candidate="gA", suite="blake3", pack_file=PACK_NAME,
                         pack_id=HEX, pack_digest=HEX, bytes=PACK_BYTES, frames=[{}, {}]),
                    "blake3", HEX, HEX)
        verify_inspection(dict(kind="inspection", accepted=True, bytes=PACK_BYTES,
                               sha256=HEX, expected_sha256=HEX), True, HEX, HEX)
        verify_build_complete(dict(kind="complete", state="ExperimentalPackPrepared",
                                   sha256=HEX, writer_closed=True, reader_closed=True,
                                   parent_closed=True), HEX)
        verify_fdinfo("pos:\t0\nflags:\t02304000\nlock:\t1: FLOCK  ADVISORY  WRITE 123 00:1a:2 0 EOF\n")
        verify_contender(dict(mode="ex", acquired=False, errno=11, opened_db=False,
                              directory=D, pid=42), "ex", False)

    def test_all_positive_modes(self):
        for mode in WORKER_MODES:
            if mode in CUT_MODES:
                parked = parse_cuts_trace("\n".join(_trace(mode, partial=True)), D, mode, partial=True)
                self.assertEqual([e[1] for e in parked if e[0] == "mark"], PARK_MARKS[mode])
                full = parse_cuts_trace("\n".join(_trace(mode, partial=False)), D, mode, killed=True)
                w = qualify_cuts_trace(full, mode, parked=parked)
                self.assertTrue(w["killed"] and w["lease_held_at_kill"])
            else:
                ev = parse_cuts_trace("\n".join(_trace(mode)), D, mode)
                w = qualify_cuts_trace(ev, mode)
                self.assertFalse(w["killed"])
                self.assertEqual(w["db_writes"], 0)

    def test_negative_mutations(self):
        # Missing SIGKILL terminator
        cut = _trace("cut-before-publish-commit", partial=True)
        with self.assertRaises(AssertionError):
            qualify_cuts_trace(parse_cuts_trace("\n".join(cut), D, "cut-before-publish-commit", killed=True),
                               "cut-before-publish-commit")
        # Lease closed before SIGKILL
        closed = _trace("cut-before-publish-commit")
        closed.insert(-1, f'close(3<{D}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_cuts_trace(parse_cuts_trace("\n".join(closed), D, "cut-before-publish-commit", killed=True),
                               "cut-before-publish-commit")
        # Missing commit I/O on post-commit cut
        nocommit = [l for l in _trace("cut-after-publish-before-ack") if "unlinkat(" not in l]
        with self.assertRaises(AssertionError):
            qualify_cuts_trace(parse_cuts_trace("\n".join(nocommit), D, "cut-after-publish-before-ack", killed=True),
                               "cut-after-publish-before-ack")
        # Unexpected journal unlink on pre-commit cut
        preunlink = _trace("cut-before-publish-commit")
        preunlink.insert(-2, f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0')
        with self.assertRaises(AssertionError):
            qualify_cuts_trace(parse_cuts_trace("\n".join(preunlink), D, "cut-before-publish-commit", killed=True),
                               "cut-before-publish-commit")
        # DB write on stale-retry
        stale = _trace("stale-retry")
        stale.insert(stale.index(f'close(4<{DB}>) = 0'), f'pwrite64(4<{DB}>, "x", 4, 0) = 4')
        with self.assertRaises(AssertionError):
            qualify_cuts_trace(parse_cuts_trace("\n".join(stale), D, "stale-retry"), "stale-retry")
        # O_RDWR on pinned-read
        pr = [l.replace("O_RDONLY|O_CLOEXEC", "O_RDWR|O_CLOEXEC") for l in _trace("pinned-read")]
        with self.assertRaises(AssertionError):
            qualify_cuts_trace(parse_cuts_trace("\n".join(pr), D, "pinned-read"), "pinned-read")
        # dup alias on tracked lease fd
        dup = list(_trace("cut-before-prepare-commit"))
        dup.insert(4, f'dup(3<{D}>) = 9<{D}>')
        with self.assertRaises(AssertionError):
            parse_cuts_trace("\n".join(dup), D, "cut-before-prepare-commit", killed=True)


if __name__ == "__main__":
    unittest.main()
