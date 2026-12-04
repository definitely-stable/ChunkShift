import unittest
from dataclasses import replace
from observation_transition_graph import (OPS,State,build,explore,verify_graph,replay,
                                           transition,project,shortest,provenance)
from observation_state_space import expected


class TransitionGraphTests(unittest.TestCase):
    def test_graph_complete_and_replayable(self):
        nodes,edges,parents=explore()
        s=verify_graph(nodes,edges,parents)
        self.assertEqual(len(OPS),56)
        self.assertEqual(s["live"],56)
        self.assertEqual(s["completed"],1)
        self.assertEqual(s["effects"],{"ok":56,"stop-before":56,"stop-after":55,"short-write":6})
        self.assertEqual(s["edges"],173)
        rows,_,cuts,summary=build()
        self.assertEqual(summary["physical_witnesses"],4)
        self.assertEqual(summary["projections"],2*(s["stopped"]+1))
        self.assertEqual(rows[-1]["state"]["terminal"] in ("stopped","completed"),True)
        for i,state in enumerate(nodes):
            self.assertEqual(replay(shortest(parents,i)),state)
        for bad in (edges[:-1],edges+[edges[-1]], [dict(edges[0],target=0),*edges[1:]]):
            with self.assertRaises(ValueError):verify_graph(nodes,bad,parents)
        bad=list(parents);bad[1]=(0,"stop-before")
        with self.assertRaises(ValueError):verify_graph(nodes,edges,bad)

    def test_faults_and_no_resume(self):
        for op,field,value in (
            ("ledger.1.APPEND","ledger","incomplete"),
            ("ledger.2.APPEND","ledger","incomplete"),
            ("anchor.1.WRITE_TEMP","temporary","partial"),
            ("pack.WRITE_REST","pack","prefix"),
        ):
            state=replay(["ok"]*OPS.index(op)+["short-write"])
            self.assertEqual(getattr(state,field),value)
            self.assertEqual(state.terminal,"stopped")
            with self.assertRaises(ValueError):transition(state,"ok")
        for path in (["short-write"],["stop-before","ok"],["bogus"]):
            with self.assertRaises(ValueError):replay(path)
        with self.assertRaises(ValueError):project(State(),"sha256")

    def test_lost_ack_and_same_observation(self):
        nodes,_,parents=explore();cuts=provenance(nodes,parents)
        self.assertEqual([x["ack_count"] for x in cuts],[1,1,1,2])
        self.assertEqual(cuts[2]["observations"],cuts[3]["observations"])
        self.assertEqual(cuts[1]["observations"][0]["result"],
                         ["UNANCHORED_EXTENSION","PAIR_NOT_EXACT","NONE"])
        # stop-after the ACK boundary must not fabricate a returned ACK.
        s=replay(["ok"]*OPS.index("anchor.2.RETURN_ACK")+["stop-after"])
        self.assertEqual(s.ack_count,1)
        self.assertEqual(expected(project(s,"sha256"))[1],"PREPARED_PACK_EXACT_REVIEW")
        s=replay(["ok"]*OPS.index("pack.RETURN_PREPARED")+["stop-after"])
        self.assertFalse(s.preparation_returned)
        self.assertEqual(s.pack,"full")
        self.assertEqual(expected(project(s,"sha256"))[1],"INTENT_PACK_EXACT")
