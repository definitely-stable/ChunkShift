"""CSP v1 rules 19 and 21 bind the length of every target occurrence."""
import hashlib
import unittest

import decode
import forward_apply
import generate


def replay_cases():
    """Yield named inputs and normative verdicts for both independent appliers."""
    for suite, base in ((generate.csmgen.HASH_SUITE_ID, "base-a"),
                        (generate.BLAKE3, "base-a-blake3")):
        layout = generate.csmgen.Layout(hash_suite_id=suite)
        base_files = generate.BASES[base].files()
        a, b = generate.BASE_A[:2]
        target = [a, b, a, b]
        digest = hashlib.sha256(b"".join(target)).hexdigest()

        # The changed lengths cancel. Checking only the total, ManifestId,
        # first occurrences or payload digests would still accept this patch.
        records = [(generate.digest(chunk, suite), length)
                   for chunk, length in zip(target, (700, 900, 701, 899), strict=True)]
        changed, _ = generate.csmgen.build(records, False, layout)

        for source in ("payload", "base", "both"):
            inputs = (None, None) if source == "payload" else base_files
            # An explicit PAYL entry wins even if the base also contains its ID.
            options = dict(target=target, target_layout=layout,
                           base=None if source == "payload" else base,
                           entries=[] if source == "base" else [generate.Entry(a), generate.Entry(b)])
            key = f"{base}-{source}"
            yield key + "-valid", (generate.Patch(**options).build(), *inputs), "valid:" + digest
            bad = generate.Patch(**options, tcsm_bytes=changed)
            failure = "BaseChunk" if source == "base" else "PayloadChunk"
            yield key + "-length", (bad.build(), *inputs), "verification:" + failure

            # Resolve the repeated ID before the final payload in the forward
            # decoder. An earlier verdict stage still takes precedence.
            tail = generate.NEW[0]
            late, _ = generate.csmgen.build(records + [(generate.digest(tail, suite), len(tail))],
                                            False, layout)
            bad.target = [*target, tail]
            bad.entries = [*bad.entries, generate.Entry(tail)]
            bad.tcsm_bytes = late
            yield key + "-before-tail", (bad.build(), *inputs), "verification:" + failure
            if source == "base":
                yield key + "-missing-base", (bad.build(), None, None), "verification:BaseMismatch"
            bad.trailer_digest_xor = True
            yield key + "-digest", (bad.build(), *inputs), "verification:FileDigest"
            bad.pidx_crc_xor = 1
            yield key + "-crc", (bad.build(), *inputs), "malformed"


class RepeatedLengthTests(unittest.TestCase):
    def test_replay_preserves_per_record_length_and_verdict_order(self):
        for name, inputs, expected in replay_cases():
            with self.subTest(case=name, decoder="random-access"):
                self.assertEqual(expected, decode.verdict_text(decode.decode(*inputs)))
            for seed in range(3):
                with self.subTest(case=name, decoder="forward", seed=seed):
                    self.assertEqual(expected, decode.verdict_text(forward_apply.apply(*inputs, seed=seed)))


if __name__ == "__main__":
    unittest.main()
