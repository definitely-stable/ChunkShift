import unittest

from sqlite_pack_publication_oracle import (
    PACK_NAME, PACK_BYTES, WORKER_MODES, expected_pub_states,
    verify_meta, verify_inspection, verify_build_complete,
    parse_pub_trace, qualify_pub_trace,
)

D = "/tmp/chunkshift-sqlite-packpub-example/mount/blake3-publish-verified"
DB = D + "/resource.db"
J = DB + "-journal"
HEX = "a" * 64


def _mark(p):
    n = len("CS_MARK:" + p + "\n")
    return f'write(1<pipe:[1]>, "CS_MARK:{p}\\n", {n}) = {n}'


def _launch(mode):
    return f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_pack_publication.py", "--worker", "{DB}", "{mode}", "/out/src.pack", "/out/inspect.json"], 0x1 /* 1 var */) = 0'


def _trace(mode):
    if mode == "publish-verified":
        return [
            _launch(mode), _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
            _mark("lease-acquired"), _mark("pack-verified"),
            _mark("prepare-entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
            _mark("before-begin"), _mark("locked"), _mark("before-commit"), _mark("after-commit"),
            f'close(4<{DB}>) = 0', _mark("prepare-returned"),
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
            f'close(4<{DB}>) = 0', _mark("publish-returned"),
            f'close(3<{D}>) = 0', _mark("lease-released"),
        ]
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
    if mode in ("reject-missing-pack", "reject-corrupt-pack", "reject-digest-mismatch"):
        return [
            _launch(mode), _mark("lease-open"),
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
            f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
            _mark("lease-acquired"), _mark("rejected"),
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
        meta = dict(candidate="gA", suite="blake3", pack_file=PACK_NAME,
                    pack_id=HEX, pack_digest=HEX, bytes=PACK_BYTES, frames=[{}, {}])
        verify_meta(meta, "blake3", HEX, HEX)
        with self.assertRaises(AssertionError):
            verify_meta(dict(meta, pack_digest="xyz"), "blake3")
        insp = dict(kind="inspection", accepted=True, bytes=PACK_BYTES, sha256=HEX, expected_sha256=HEX)
        verify_inspection(insp, True, HEX, HEX)
        with self.assertRaises(AssertionError):
            verify_inspection(insp, False, HEX)
        verify_build_complete(dict(kind="complete", state="ExperimentalPackPrepared",
                                   sha256=HEX, writer_closed=True, reader_closed=True, parent_closed=True), HEX)

    def test_all_positive_modes(self):
        for mode in WORKER_MODES:
            ev = parse_pub_trace("\n".join(_trace(mode)), D, mode)
            qualify_pub_trace(ev, mode)

    def test_negative_mutations(self):
        pub = _trace("publish-verified")
        # Early lease close
        early = [l for l in pub if l != f'close(3<{D}>) = 0']
        early.insert(early.index(_mark("publish-returned")), f'close(3<{D}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_pub_trace(parse_pub_trace("\n".join(early), D, "publish-verified"), "publish-verified")
        # Missing pack-verified
        nopv = [l for l in pub if l != _mark("pack-verified")]
        with self.assertRaises(AssertionError):
            qualify_pub_trace(parse_pub_trace("\n".join(nopv), D, "publish-verified"), "publish-verified")
        # dup alias
        dup = list(pub)
        dup.insert(4, f'dup(3<{D}>) = 9<{D}>')
        with self.assertRaises(AssertionError):
            parse_pub_trace("\n".join(dup), D, "publish-verified")
        # reject opens DB
        rej = _trace("reject-corrupt-pack")
        rej.insert(-2, f'openat(AT_FDCWD, "{DB}", O_RDONLY|O_CLOEXEC) = 4<{DB}>')
        rej.insert(-2, f'close(4<{DB}>) = 0')
        with self.assertRaises(AssertionError):
            qualify_pub_trace(parse_pub_trace("\n".join(rej), D, "reject-corrupt-pack"), "reject-corrupt-pack")
        # stale writes DB
        stale = _trace("stale-owner-after-pack-verified")
        stale.insert(stale.index(f'close(4<{DB}>) = 0'), f'pwrite64(4<{DB}>, "x", 4, 0) = 4')
        with self.assertRaises(AssertionError):
            qualify_pub_trace(parse_pub_trace("\n".join(stale), D, "stale-owner-after-pack-verified"),
                              "stale-owner-after-pack-verified")
        # pinned-read opens O_RDWR
        pr = [l.replace("O_RDONLY|O_CLOEXEC", "O_RDWR|O_CLOEXEC") for l in _trace("pinned-read")]
        with self.assertRaises(AssertionError):
            qualify_pub_trace(parse_pub_trace("\n".join(pr), D, "pinned-read"), "pinned-read")


if __name__ == "__main__":
    unittest.main()
