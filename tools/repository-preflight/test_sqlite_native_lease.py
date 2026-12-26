import unittest

from sqlite_native_lease_oracle import (
    expected_states, verify_fdinfo, verify_contender,
    parse_lease_trace, qualify_lease_trace,
)

D = "/tmp/chunkshift-sqlite-lease-example/mount/private-1"
DB = D + "/resource.db"
J = DB + "-journal"


def _mark(p):
    n = len("CS_MARK:" + p + "\n")
    return f'write(1<pipe:[1]>, "CS_MARK:{p}\\n", {n}) = {n}'


def _launch(mode):
    return f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_native_lease.py", "--worker", "{DB}", "{mode}"], 0x1 /* 1 var */) = 0'


def _trace(mode):
    if mode == "leased-publish":
        return [
            _launch(mode),
            _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
            _mark("lease-acquired"),
            _mark("entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
            _mark("before-begin"),
            _mark("locked"),
            f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 5<{J}>',
            f'pwrite64(5<{J}>, "j", 4, 0) = 4',
            _mark("after-ref"),
            _mark("after-record"),
            _mark("before-commit"),
            _mark("released"),
            f'fdatasync(5<{J}>) = 0',
            f'pwrite64(4<{DB}>, "d", 4, 0) = 4',
            f'fdatasync(4<{DB}>) = 0',
            f'close(5<{J}>) = 0',
            f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0',
            _mark("after-commit"),
            f'close(4<{DB}>) = 0',
            _mark("returned"),
            f'close(3<{D}>) = 0',
            _mark("lease-released"),
        ]
    if mode in ("reconcile-exact", "reconcile-changed"):
        return [
            _launch(mode),
            _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_SH|LOCK_NB) = 0',
            _mark("lease-acquired"),
            _mark("entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDONLY|O_CLOEXEC) = 4<{DB}>',
            f'close(4<{DB}>) = 0',
            _mark("returned"),
            f'close(3<{D}>) = 0',
            _mark("lease-released"),
        ]
    if mode == "lease-busy":
        return [
            _launch(mode),
            _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = -1 EAGAIN (Resource temporarily unavailable)',
            f'close(3<{D}>) = 0',
            _mark("lease-refused"),
        ]
    if mode == "unleased-stale-fenced":
        return [
            _launch(mode),
            _mark("entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 3<{DB}>',
            _mark("before-begin"),
            _mark("locked"),
            f'close(3<{DB}>) = 0',
            _mark("returned"),
        ]
    if mode == "lease-gap-fenced":
        return [
            _launch(mode),
            _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
            _mark("lease-acquired"),
            _mark("entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
            _mark("before-begin"),
            _mark("locked"),
            f'close(4<{DB}>) = 0',
            _mark("returned"),
            f'close(3<{D}>) = 0',
            _mark("lease-released"),
        ]
    return [
        _launch(mode),
        _mark("lease-open"),
        f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
        f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
        _mark("lease-acquired"),
        _mark("entry"),
        f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
        _mark("before-begin"),
        _mark("locked"),
        f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 5<{J}>',
        f'pwrite64(5<{J}>, "j", 4, 0) = 4',
        _mark("after-ref"),
        _mark("after-record"),
        _mark("before-commit"),
        f'read(0<pipe:[2]>, <unfinished ...>',
        "+++ killed by SIGKILL +++",
    ]


class Tests(unittest.TestCase):
    def test_expected_states_and_helpers(self):
        states = expected_states()
        self.assertEqual(states["after_publish"]["revision"], 1)
        self.assertEqual(states["after_gap_setup"]["epoch"], 2)
        self.assertEqual(states["after_gap_setup"]["owner"], "B")
        verify_fdinfo("pos:\t0\nflags:\t02004000\nlock:\t1: FLOCK  ADVISORY  WRITE 1234 00:01:2 0 EOF\n")
        for bad in ("pos:\t0\n", "lock:\t1: FLOCK  ADVISORY  READ 1234 00:01:2 0 EOF\n"):
            with self.assertRaises(AssertionError):
                verify_fdinfo(bad)
        ok = dict(mode="ex", acquired=False, errno=11, opened_db=False, directory=D, pid=42)
        verify_contender(ok, "ex", False)
        for bad in (dict(ok, opened_db=True), dict(ok, errno=0), dict(ok, pid=0)):
            with self.assertRaises(AssertionError):
                verify_contender(bad, "ex", False)

    def test_all_positive_modes(self):
        for mode in (
            "leased-publish", "reconcile-exact", "reconcile-changed",
            "lease-busy", "unleased-stale-fenced", "lease-gap-fenced",
            "leased-kill-before-commit",
        ):
            killed = mode == "leased-kill-before-commit"
            ev = parse_lease_trace("\n".join(_trace(mode)), D, mode, killed=killed)
            w = qualify_lease_trace(ev, mode)
            self.assertEqual(w["killed"], killed)

    def test_negative_mutations(self):
        # 1. Early close of lease fd before db close
        pub = _trace("leased-publish")
        early = [l for l in pub if l != f'close(3<{D}>) = 0']
        early.insert(early.index(f'close(4<{DB}>) = 0'), f'close(3<{D}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_lease_trace(parse_lease_trace("\n".join(early), D, "leased-publish"), "leased-publish")
        # 2. Extra flock call
        extra = list(pub)
        extra.insert(4, f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0')
        with self.assertRaises(AssertionError):
            qualify_lease_trace(parse_lease_trace("\n".join(extra), D, "leased-publish"), "leased-publish")
        # 3. dup alias on lease fd
        dup = list(pub)
        dup.insert(4, f'dup(3<{D}>) = 9<{D}>')
        with self.assertRaises(AssertionError):
            parse_lease_trace("\n".join(dup), D, "leased-publish")
        # 4. lease-busy opens DB
        busy = _trace("lease-busy")
        busy.insert(-1, f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>')
        busy.insert(-1, f'close(4<{DB}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_lease_trace(parse_lease_trace("\n".join(busy), D, "lease-busy"), "lease-busy")
        # 5. unleased-stale-fenced acquires flock
        stale = _trace("unleased-stale-fenced")
        stale.insert(2, f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 4<{D}>')
        stale.insert(3, f'flock(4<{D}>, LOCK_EX|LOCK_NB) = 0')
        stale.insert(-1, f'close(4<{D}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_lease_trace(parse_lease_trace("\n".join(stale), D, "unleased-stale-fenced"), "unleased-stale-fenced")
        # 6. lease-gap-fenced mutates DB
        gap = _trace("lease-gap-fenced")
        gap.insert(gap.index(f'close(4<{DB}>) = 0'), f'pwrite64(4<{DB}>, "x", 4, 0) = 4')
        with self.assertRaises(AssertionError):
            qualify_lease_trace(parse_lease_trace("\n".join(gap), D, "lease-gap-fenced"), "lease-gap-fenced")
        # 7. reconcile-exact opens O_RDWR
        rec = _trace("reconcile-exact")
        rec = [l.replace("O_RDONLY|O_CLOEXEC", "O_RDWR|O_CLOEXEC") for l in rec]
        with self.assertRaises(AssertionError):
            qualify_lease_trace(parse_lease_trace("\n".join(rec), D, "reconcile-exact"), "reconcile-exact")
        # 8. kill mode writes DB before SIGKILL
        kill = _trace("leased-kill-before-commit")
        kill.insert(-2, f'pwrite64(4<{DB}>, "x", 4, 0) = 4')
        with self.assertRaises(AssertionError):
            qualify_lease_trace(parse_lease_trace("\n".join(kill), D, "leased-kill-before-commit", killed=True),
                                "leased-kill-before-commit")
        # 9. kill mode missing SIGKILL
        with self.assertRaises(AssertionError):
            parse_lease_trace("\n".join(kill[:-1]), D, "leased-kill-before-commit", killed=True)


if __name__ == "__main__":
    unittest.main()
