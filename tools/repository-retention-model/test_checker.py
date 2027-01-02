"""Small independent controls for the checker, independent of captured results."""

import unittest

import checker
import machine
import oracle
import run


def graph(rows, **limits):
    return checker.explore(0, lambda node: rows.get(node, []),
                           lambda _, event, __: "bad" if event.endswith("!") else None,
                           lambda *_: (), **limits)


def baseline(lane, schedule):
    state, steps = machine.LANES[lane]
    for event in schedule.split():
        state = dict(steps(state, ""))[event]
    return state


class CheckerTests(unittest.TestCase):
    def test_prefers_shorter_witness_over_lexically_smaller(self):
        rows = {0: [("a", 1), ("b", 2)], 1: [("a", 3)], 3: [("c!", 4)], 2: [("z!", 0)]}
        self.assertEqual(["b", "z!"], graph(rows)["witness"]["actions"])

    def test_canonical_after_join_and_cycle(self):
        rows = {0: [("b", 2), ("a", 1)], 2: [("c", 3)], 1: [("z", 3), ("a", 0)],
                3: [("b!", 3), ("a!", 0)]}
        result = graph(rows)
        self.assertEqual(["a", "z", "a!"], result["witness"]["actions"])
        self.assertEqual(result, graph({i: pairs[::-1] for i, pairs in rows.items()}))

    def test_self_loop_violation_is_observable(self):
        self.assertEqual(["x!"], graph({0: [("x!", 0)]})["witness"]["actions"])

    def test_full_fixed_point(self):
        result = graph({0: [("a", 1), ("b", 1)], 1: [("c", 0), ("d", 1)]}, cap=2, depth=1)
        self.assertEqual((2, 2, 4), (result["states"], result["fullyExpanded"], result["edgesChecked"]))
        self.assertEqual(dict.fromkeys("abcd", 1), result["coverage"])

    def test_limits_fail_without_truncating_the_graph(self):
        for limit in ({"cap": 1}, {"depth": 0}):
            with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, "budget exceeded"):
                graph({0: [("a", 1)]}, **limit)

    def test_duplicate_label_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            graph({0: [("x", 1), ("x", 2)]})

    def test_missing_observations_and_survivors_fail(self):
        with self.assertRaisesRegex(ValueError, "missing observations"):
            checker.qualify("retire", "", {"coverage": {}})
        with self.assertRaisesRegex(ValueError, "surviving"):
            checker.qualify("retire", "stale-owner", {})

    def test_replay_checks_prefix_effect_and_failure_class(self):
        initial, steps = machine.LANES["repair"]
        target = dict(steps(initial, "stop-confirms"))["worker.stop"]
        witness = {"violation": "pre-swap-stop", "actions": ["worker.stop"],
                   "before": repr(initial), "after": repr(target)}
        checker.replay("repair", "stop-confirms", witness)
        for override in ({"actions": ["worker.stop", "repair.finish"]}, {"after": repr(initial)},
                         {"violation": "positive-ownership"}, {"actions": ["repair.again"]}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                checker.replay("repair", "stop-confirms", witness | override)

    def test_oracle_uses_history_even_after_adoption_has_left_tip(self):
        state = machine.Repair(phase="stopped", intent=True, public=True, ours=True, sibling="Q-")
        self.assertEqual("historical-adoption", oracle.repair(state, "repair.return",
                                                              state._replace(public=False)))

    def test_restart_requires_new_grace_even_with_a_new_plan(self):
        old = baseline("retire", "main.append gc.observe gc.grace store.restart")
        fresh = dict(machine.retirement(old, ""))["gc.observe"]
        self.assertFalse(fresh.mature)
        self.assertEqual("fresh-grace", oracle.retirement(old, "gc.observe", fresh._replace(mature=True)))
        preview = dict(machine.retirement(fresh, ""))["gc.plan"]
        self.assertNotIn("gc.unlink", dict(machine.retirement(preview, "")))
        waited = dict(machine.retirement(preview, ""))["gc.grace"]
        self.assertIn("gc.unlink", dict(machine.retirement(waited, "")))

    def test_fresh_receipt_cannot_inherit_authority_even_without_a_ref_change(self):
        old = baseline("retire", "main.append gc.observe gc.grace gc.plan")
        fresh = dict(machine.retirement(old, ""))["gc.observe"]
        self.assertEqual(old.ticket, fresh.ticket)
        self.assertFalse(fresh.mature or fresh.planned)
        for change, violation in ((dict(planned=True), "fresh-plan"), (dict(mature=True), "fresh-grace"),
                                  (dict(ticket=None), "ticket-binding")):
            with self.subTest(change=change):
                self.assertEqual(violation, oracle.retirement(old, "gc.observe", fresh._replace(**change)))

    def test_stale_repack_cannot_publish(self):
        for suffix, violation in (("other.append", "publication-parent"),
                                  ("side.adopt", "publication-sibling"),
                                  ("side.adopt side.retire", "publication-sibling")):
            with self.subTest(suffix=suffix):
                old = baseline("repair", "worker.intent worker.install " + suffix)
                choices = dict(machine.repair(old, ""))
                self.assertNotIn("worker.publish", choices)
                self.assertIn("worker.lose", choices)
                bad = old._replace(phase="swapped", head="R")
                self.assertEqual(violation, oracle.repair(old, "worker.publish", bad))

    def test_changed_admitted_frame_fails_the_whole_read(self):
        for field in ("frame", "stored"):
            with self.subTest(field=field):
                old = baseline("lease", "lease.open read.enter")
                label = "proof." + field + ".deny"
                failed = dict(machine.session(old, ""))[label]
                self.assertEqual("failed-witness", oracle.session(old, label, old))
                choices = dict(machine.session(failed, ""))
                self.assertNotIn("read.finish", choices)
                self.assertEqual("closed", choices["read.deny"].phase)
                self.assertEqual("revoked-read", oracle.session(failed, "read.deny", old))

    def test_transitions_must_revoke_even_with_an_unchanged_pin(self):
        busy = baseline("lease", "lease.open read.enter")
        for event, phase, violation in (("read.cancel", "cancelled", "cancel-revocation"),
                                        ("lease.close", "closing", "busy-close")):
            with self.subTest(event=event):
                self.assertEqual(violation, oracle.session(busy, event, busy))
                revoked = dict(machine.session(busy, ""))[event]
                self.assertEqual((phase, busy.pinned), (revoked.phase, revoked.pinned))
                self.assertNotIn("read.finish", dict(machine.session(revoked, "")))
                closed = dict(machine.session(revoked, ""))["read.deny"]
                self.assertEqual({phase + "-owner-exit"},
                                 set(oracle.observations("lease", revoked, "read.deny", closed)))

    def test_ownership_depends_on_actual_installation(self):
        prior = baseline("repair", "worker.intent")
        cases = dict(machine.repair(prior, ""))
        lost = cases["worker.collision"]
        self.assertTrue(lost.staged and lost.public and not lost.ours)
        self.assertEqual("positive-ownership",
                         oracle.repair(prior, "worker.collision", lost._replace(ours=True)))
        for name in ("worker.collision", "worker.install-error"):
            self.assertNotIn("repair.return", dict(machine.repair(cases[name], "")))
        moved = cases["worker.install-stop"]
        self.assertTrue(moved.public and not moved.staged and moved.ours)
        actions = dict(machine.repair(moved, ""))
        self.assertEqual(moved, actions["repair.return-error"])
        self.assertTrue(actions["repair.return"].staged and not actions["repair.return"].public)

    def test_checker_detects_incomplete_field_guards(self):
        old = machine.Fence()
        changed = old._replace(epoch=1, owner="B")
        rows = [old, changed, changed._replace(head="N")]

        def events(state):
            if state == old:
                yield "grant.transfer", changed
            else:
                yield "reader.read", state

        for expected, check in (
                ("noEffect", lambda a, event, b: None),
                ("lostWrite", lambda a, event, b: "bad" if a == b else None),
                ("spuriousWrite", lambda a, event, b: "bad" if b.owner != "B" or b.epoch != 1 else None)):
            with self.subTest(kind=expected), self.assertRaisesRegex(ValueError, expected):
                checker.challenge(rows, events, check)

    def test_read_only_probe_cannot_mutate_an_unrelated_field(self):
        busy = baseline("lease", "lease.open read.enter")
        self.assertEqual("unrelated-write", oracle.session(busy, "proof.exact.hit", busy._replace(epoch=2)))
        prior = baseline("repair", "worker.intent worker.install worker.stop")
        self.assertEqual("unrelated-write", oracle.repair(prior, "reconcile.unknown",
                                                          prior._replace(outcome="confirmed")))

    def test_control_roster_and_bad_definition(self):
        self.assertEqual(64, sum(len(variants) for variants in checker.MUTATIONS.values()))
        stamp, sequence, commit = "2027-01-01T00:00:00+00:00", "012", "0" * 40
        row = dict(experimentId=run.ID, passed=True, dirty=False,
                   runId=run.identity(stamp, sequence, commit), startedUtc=stamp, sequence=sequence,
                   commit=commit, definition={"checker": "altered"})
        with self.assertRaisesRegex(ValueError, "source or protocol"):
            run.verify(row)


if __name__ == "__main__":
    unittest.main()
