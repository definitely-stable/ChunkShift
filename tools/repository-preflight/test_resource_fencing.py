from dataclasses import replace
import unittest

from resource_fencing import (State,Request,Record,SCOPE,activate,prepare,
                              publish,reconcile,not_dispatched)


class ResourceFencingTests(unittest.TestCase):
    def setUp(self):
        self.old=prepare(activate(State(),"A")[0],"gA")[0]
        self.a=Request(SCOPE,"A",1,"opA","g0",0,"gA")
        self.b=Request(SCOPE,"B",2,"opB","g0",0,"gA")

    def test_activation_fences_before_mutation_even_same_owner(self):
        for owner in ("A","B"):
            new,status=activate(self.old,owner)
            self.assertEqual(status,"ACTIVATED")
            self.assertEqual((new.ref,new.revision),("g0",0))
            self.assertEqual(publish(new,self.a),(new,"STALE"))
            self.assertEqual(activate(new,"A"),(new,"DENIED"))
        new=activate(self.old,"B")[0]
        self.assertEqual(publish(new,replace(self.b,owner="A")),(new,"STALE"))
        self.assertEqual(publish(new,self.b)[1],"MODEL_COMMITTED")

    def test_independent_ref_revision_and_preparation(self):
        committed,_=publish(self.old,self.a)
        fresh=prepare(committed,"gB")[0]
        b=replace(self.a,op="opB",expected_ref="gA",expected_revision=1,candidate="gB")
        self.assertEqual(publish(fresh,replace(b,expected_ref="g0")),(fresh,"CONFLICT"))
        self.assertEqual(publish(fresh,replace(b,expected_revision=0)),(fresh,"CONFLICT"))
        self.assertEqual(publish(committed,b),(committed,"INCOMPLETE_OR_REUSED"))
        prebuilt=prepare(self.old,"gB")[0]
        advanced=publish(prebuilt,self.a)[0]
        self.assertEqual(publish(advanced,b),(advanced,"INCOMPLETE_OR_REUSED"))
        second=publish(fresh,b)[0]
        self.assertEqual((second.ref,second.revision,second.epoch),("gB",2,1))
        self.assertEqual(reconcile(second,self.a),"HISTORICAL_COMMIT")

    def test_unknown_outcome_and_exact_reconciliation(self):
        before,status=not_dispatched(self.old,self.a)
        self.assertEqual((before,status),(self.old,"UNKNOWN"))
        self.assertEqual(reconcile(before,self.a),"UNKNOWN")
        after,status=publish(self.old,self.a,True)
        self.assertEqual(status,"UNKNOWN")
        self.assertEqual(reconcile(after,self.a),"HISTORICAL_COMMIT")
        self.assertEqual(publish(after,self.a),(after,"RECONCILE_REQUIRED"))
        for r in (replace(self.a,owner="B"),replace(self.a,candidate="gB"),
                  replace(self.a,epoch=2),replace(self.a,expected_revision=1),
                  replace(self.a,expected_ref="gB")):
            self.assertEqual(reconcile(after,r),"BINDING_CONFLICT")
            self.assertEqual(publish(after,r),(after,"RECONCILE_REQUIRED"))

    def test_strict_request_and_no_evidence_as_authority(self):
        class TextAlias(str):
            pass
        for r in (replace(self.a,epoch=True),replace(self.a,epoch=1.0),
                  replace(self.a,epoch=0),replace(self.a,epoch=3),
                  replace(self.a,expected_revision=False),replace(self.a,expected_revision=0.0),
                  replace(self.a,expected_revision=-1),replace(self.a,expected_revision=3),
                  replace(self.a,scope="repo/ref/foreign"),replace(self.a,op=[]),
                  replace(self.a,owner=TextAlias("A")),Record(self.a,1),None):
            self.assertEqual(publish(self.old,r),(self.old,"DENIED"))
            self.assertEqual(reconcile(self.old,r),"DENIED")
            self.assertEqual(not_dispatched(self.old,r),(self.old,"DENIED"))
        self.assertEqual(publish(self.old,self.a,1),(self.old,"DENIED"))

    def test_explicit_joint_rollback_nonclaim(self):
        advanced=activate(self.old,"B")[0]
        self.assertEqual(publish(advanced,self.a),(advanced,"STALE"))
        self.assertEqual(publish(self.old,self.a)[1],"MODEL_COMMITTED")


if __name__=="__main__":
    unittest.main()
