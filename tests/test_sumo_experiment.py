import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest
from src.controller import Controller, SmoothedController, Timing
from src.sumo_experiment import load_inputs, webster_plan, routes, SignalAudit, compare, POLICIES

def obs(t,n=10,e=12):
    return {'timestamp_s':t,'queues':{'N':n,'S':0,'E':e,'W':0}}

class H2Checks(unittest.TestCase):
    def test_step_response_and_no_repeat_weight(self):
        c=SmoothedController(tau=5)
        c.tick(0,obs(0,0,0));c.tick(1,obs(1,10,0))
        self.assertGreater(c.filtered[0],0);self.assertLess(c.filtered[0],10)
        before=c.filtered;c.tick(2,obs(1,10,0));self.assertEqual(c.filtered,before)

    def test_invalid_sample_is_atomic_including_filter(self):
        c=SmoothedController();c.tick(0,obs(0));before=copy.deepcopy(vars(c))
        with self.assertRaises(ValueError):c.tick(1,obs(1,-1))
        self.assertEqual(vars(c),before)

    def test_outage_resets_smoothing(self):
        c=SmoothedController();c.tick(0,obs(0,100,0));c.tick(20,None)
        c.tick(21,obs(21,0,50));self.assertEqual(c.filtered,(0,50))

    def test_clearances_and_maximum_green_under_changing_demand(self):
        c=SmoothedController();audit=SignalAudit(dict(N=0,S=1,E=2,W=3),c.timing)
        for t in range(800):
            d=c.tick(t,obs(t,20 if t%2 else 0,0 if t%2 else 20))
            s=['r']*4
            if d['group']:
                for a in d['group']:s[dict(N=0,S=1,E=2,W=3)[a]]='G' if d['stage']=='GREEN' else 'y'
            audit.step(t,''.join(s))
        self.assertGreater(audit.switches,10)

    def test_missing_and_stale_feed_use_fixed_fallback(self):
        c=SmoothedController();c.tick(0,obs(0))
        self.assertEqual(c.tick(20,obs(0))['mode'],'FIXED_FALLBACK')
        self.assertEqual(c.stage,'YELLOW')
        self.assertEqual(c.tick(23,None)['stage'],'ALL_RED')
        self.assertEqual(c.tick(25,None)['group'],'EW')

    def test_tau_validation(self):
        for tau in (0,-1,True,float('nan')):
            with self.assertRaises(ValueError):SmoothedController(tau=tau)

class ExperimentChecks(unittest.TestCase):
    def setUp(self):
        self.c,self.rows,self.t=load_inputs('simulation/demo.json','simulation/demo_counts.csv')

    def test_webster_uses_critical_lane_not_opposing_sum(self):
        plan=webster_plan(self.rows,self.c)
        horizon=max(r['end'] for r in self.rows)
        rates={a:sum(r['count'] for r in self.rows if r['arm']==a)*3600/horizon for a in 'NSEW'}
        self.assertAlmostEqual(plan['critical_ratios'][0],max(rates['N'],rates['S'])/1800)
        self.assertTrue(all(10<=g<=45 for g in plan['greens_s']))

    def test_webster_oversaturation_has_bounded_flagged_plan(self):
        rows=[dict(r,count=r['count']*100) for r in self.rows]
        plan=webster_plan(rows,self.c)
        self.assertTrue(plan['oversaturated']);self.assertIsNone(plan['raw_cycle_s'])
        self.assertLessEqual(plan['cycle_s'],100)

    def test_demand_generation_is_identical_across_policies(self):
        with tempfile.TemporaryDirectory() as tmp:
            a=Path(tmp)/'a.xml';b=Path(tmp)/'b.xml'
            self.assertEqual(routes(self.rows,7,a),routes(self.rows,7,b))
            self.assertEqual(a.read_bytes(),b.read_bytes())
            self.assertEqual(len(routes(self.rows,8,b)),sum(r['count'] for r in self.rows))
            self.assertNotEqual(a.read_bytes(),b.read_bytes())

    def test_reject_duplicate_missing_and_overlapping_bins(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'counts.csv'
            source=Path('simulation/demo_counts.csv').read_text().splitlines()
            for bad in (source+[source[1]],source[:-1],[source[0]]+[s.replace('180,360','170,360') for s in source[1:]]):
                path.write_text('\n'.join(bad)+'\n')
                with self.assertRaises(ValueError):load_inputs('simulation/demo.json',path)

    def test_audit_rejects_conflict_and_skipped_clearance(self):
        audit=SignalAudit(dict(N=0,S=1,E=2,W=3),self.t)
        with self.assertRaises(RuntimeError):audit.step(0,'GGGG')
        audit=SignalAudit(dict(N=0,S=1,E=2,W=3),self.t);audit.step(0,'GGrr')
        with self.assertRaises(RuntimeError):audit.step(10,'rrGG')

    def test_audit_rejects_overlong_green_and_mixed_colours(self):
        mapping=dict(N=0,S=1,E=2,W=3)
        audit=SignalAudit(mapping,self.t);audit.step(0,'GGrr')
        with self.assertRaises(RuntimeError):audit.step(46,'GGrr')
        with self.assertRaises(RuntimeError):SignalAudit(mapping,self.t).step(0,'Gyrr')

    def test_target_not_established_by_a_good_fixture_result(self):
        results=[dict(policy=p,seed=1,mean_cohort_wait_s=100 if p=='webster' else 80,unfinished=0,arrived=100,transition_violations=0) for p in POLICIES]
        summary=compare(results)
        self.assertTrue(summary['smoothed_hysteresis']['target_observed'])
        self.assertFalse(summary['smoothed_hysteresis']['target_established'])
        results[-1]['unfinished']=1
        self.assertFalse(compare(results)['smoothed_hysteresis']['target_observed'])

if __name__=='__main__':unittest.main()
