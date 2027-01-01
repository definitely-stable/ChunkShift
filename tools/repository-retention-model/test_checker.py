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
        state = machine.Repair(phase="stopped", public=True, ours=True, sibling="Q-")
        self.assertEqual("historical-adoption", oracle.repair(state, "repair.return",
                                                              state._replace(public=False)))

    def test_control_roster_and_bad_definition(self):
        self.assertEqual(35, sum(len(variants) for variants in checker.MUTATIONS.values()))
        stamp, sequence, commit = "2027-01-01T00:00:00+00:00", "012", "0" * 40
        row = dict(experimentId=run.ID, passed=True, dirty=False,
                   runId=run.identity(stamp, sequence, commit), startedUtc=stamp, sequence=sequence,
                   commit=commit, definition={"checker": "altered"})
        with self.assertRaisesRegex(ValueError, "source or protocol"):
            run.verify(row)


if __name__ == "__main__":
    unittest.main()
