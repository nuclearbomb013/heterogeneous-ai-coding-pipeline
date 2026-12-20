import unittest
from dataclasses import replace
from decimal import Decimal
from graphlib import CycleError
import demo,routing as r,adapters as a,budget
A,B,C=demo.tasks

class Tests(unittest.TestCase):
    def test_wave(self):
        self.assertEqual(r.batch(demo.tasks,[]),[('B','astra-medium'),('A','go-1017')])
        self.assertEqual(r.batch(demo.tasks,['A','B']),[('C','astra-medium')])
    def test_active(self):
        self.assertEqual(r.batch(demo.tasks,[],active=['B']),[('A','go-1017')])
    def test_cycle(self):
        with self.assertRaises(CycleError): r.graph([replace(A,deps=('B',)),replace(B,deps=('A',))])
    def test_duplicate(self):
        with self.assertRaises(ValueError): r.graph([A,A])
    def test_missing_dep(self):
        with self.assertRaises(ValueError): r.graph([C])
    def test_path(self):
        for s in ['../x','/x','.GIT/config','src/*','C:\\x','./x']:
            with self.assertRaises(ValueError): replace(A,writes=(s,))
    def test_conflict(self):
        self.assertTrue(r.conflict(A,replace(B,reads=('ADAPTER.py',))))
        self.assertTrue(r.conflict(A,replace(B,writes=A.writes)))
        self.assertFalse(r.conflict(A,B))
    def test_writer_cap(self):
        self.assertEqual(len(r.batch([A,replace(B,risk='routine'),replace(C,deps=(),reads=(),risk='routine')],[])),2)
    def test_quota(self):
        self.assertFalse(r.can_reserve([(30,0,15,12),(7,0,5,3)]))
        self.assertTrue(r.can_reserve([(30,0,15,12),(8,0,5,3)]))
        self.assertFalse(r.can_reserve([]))
        self.assertFalse(r.can_reserve([(None,0,0,0)]))
    def test_no_downgrade(self):
        self.assertEqual(r.batch([replace(A,risk='critical')],[],disabled=['astra']),[])
    def test_causes(self):
        self.assertEqual(r.escalate('local',1),'STRONG_DIAGNOSIS')
        self.assertEqual(r.escalate('pool_empty'),'PAUSE_POOL')
        self.assertEqual(r.escalate('contract'),'REPLAN')
    def test_review_gate(self):
        e=dict(base='b',candidate='c',spec='s',checks='g',tests='t',local=True,scope=True,integration=True)
        roles=r.reviewers('critical','astra-high')
        votes=[dict(role=k,session=k,digest=r.digest(e),blockers=[],verdict='pass') for k in roles]
        self.assertTrue(r.eligible(e,votes,roles,'other'))
        self.assertFalse(r.eligible(e,votes[:-1],roles,'other'))
        self.assertFalse(r.eligible(e,votes,roles,roles[0]))
        self.assertFalse(r.eligible(dict(e,spec='v2'),votes,roles,'other'))
        self.assertFalse(r.eligible(dict(e,base='new'),votes,roles,'other'))
        self.assertFalse(r.eligible(dict(e,integration=False),votes,roles,'other'))
        votes[0]['blockers']=['missing invariant']
        self.assertFalse(r.eligible(e,votes,roles,'other'))
    def test_api(self):
        self.assertEqual(list(budget.estimate().values()),list(map(Decimal,['0.352','0.132','0.00564','0.01128'])))
    def test_argv(self):
        for p in a.PROFILES:
            self.assertIn('literal prompt',a.argv(p,'literal prompt'))
        self.assertIn('read-only',a.argv('astra-high','review'))
        with self.assertRaises(ValueError): a.argv('neon-xhigh','test',True)
    def test_parser(self):
        self.assertEqual(len(a.parse_events('neon-high','{"response":"ok"}')),1)
        self.assertEqual(len(a.parse_events('astra-medium','{"type":"turn.completed"}')),1)
        for t,v in [('astra-medium','{}'),('neon-high','{"status":"ERROR"}'),('go-1017','')]:
            with self.assertRaises(ValueError): a.parse_events(t,v)
    def test_git_pipeline(self):
        self.assertTrue(demo.run())

if __name__=='__main__': unittest.main()
