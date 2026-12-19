"""Measurement invariants independent of detector accuracy or installed torch."""
import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest
from src.vision import Measurements, inside, crosses_segment, line_side, load_profile, export_counts, project, ROOT
from src.vision_sumo import prepare


def detection(x, y=.6, track=1):
    return {'id':track,'box':[x-.01,y-.05,x+.01,y], 'class':'car', 'confidence':.9}


class VisionTests(unittest.TestCase):
    def setUp(self):
        self.p=load_profile(ROOT/'vision/montreal.json')
        self.g=self.p['gates'][0]

    def test_count_once_per_track_and_gate(self):
        m=Measurements(self.p)
        for t,x in enumerate([.6,.5,.6,.5]):m.step(t*.1,[detection(x)])
        self.assertEqual(len(m.events),1)
        self.assertEqual(m.events[0]['arm'],'E')

    def test_one_way_gate_ignores_departures(self):
        self.p['gates'][0]['negative_arm']=None
        m=Measurements(self.p);m.step(0,[detection(.5)]);m.step(.1,[detection(.6)])
        self.assertEqual(m.events,[])

    def test_camera_registration_projects_normalized_coordinates(self):
        h=[[1.2,0,-.1],[0,1.2,-.1],[0,0,1]]
        self.assertEqual(project([.5,.5],h),[.5,.5])
        self.assertAlmostEqual(project([.75,.75],h)[0],.8)

    def test_aerial_profile_covers_four_approaches(self):
        p=load_profile(ROOT/'vision/aerial.json')
        self.assertEqual(set(p['observed_arms']),{'N','S','E','W'})
        self.assertEqual(len(p['gates']),4)

    def test_reverse_crossing_direction(self):
        m=Measurements(self.p);m.step(0,[detection(.5)]);m.step(.1,[detection(.6)])
        self.assertEqual(m.events[0]['arm'],'W')

    def test_finite_segment_rejects_extension(self):
        self.assertFalse(crosses_segment((.6,.2),(.5,.2),self.g))
        m=Measurements(self.p);m.step(0,[detection(.6,.2)]);m.step(.1,[detection(.5,.2)])
        self.assertEqual(m.events,[])

    def test_deadband_does_not_trigger_jitter_count(self):
        m=Measurements(self.p)
        for t,x in enumerate([.57,.552,.548,.553,.57]):m.step(t*.1,[detection(x)])
        self.assertEqual(m.events,[])

    def test_unknown_approaches_stay_unknown(self):
        q=Measurements(self.p).step(0,[])
        self.assertIsNone(q['N']);self.assertIsNone(q['S']);self.assertEqual(q['E'],0)

    def test_detection_only_tracks_without_inventing_directional_counts(self):
        self.p.update(observed_arms=[], zones=[], gates=[], measurement_mode='detection_only')
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'profile.json';path.write_text(json.dumps(self.p))
            p=load_profile(path)
        m=Measurements(p)
        self.assertEqual(m.step(0,[detection(.6)]),dict.fromkeys('NSEW'))
        m.step(.2,[detection(.5)])
        self.assertEqual(len(m.unique),1)
        self.assertEqual(m.events,[])

    def test_initial_detection_not_counted_as_arrival(self):
        m=Measurements(self.p);m.step(0,[detection(.6)])
        self.assertEqual(m.events,[])

    def test_untracked_box_not_used_for_counts(self):
        m=Measurements(self.p);m.step(0,[detection(.6,track=None)]);m.step(.1,[detection(.5,track=None)])
        self.assertEqual(m.events,[]);self.assertEqual(len(m.unique),0)

    def test_track_gap_cannot_become_crossing(self):
        m=Measurements(self.p);m.step(0,[detection(.6)]);m.step(3,[detection(.5)])
        self.assertEqual(m.events,[])

    def test_stopped_proxy_requires_dwell_and_zone(self):
        m=Measurements(self.p)
        q=None
        for i in range(17):q=m.step(i/10,[detection(.9,.55)])
        self.assertEqual(q['E'],1)
        q=m.step(1.7,[detection(.7,.55)])
        self.assertEqual(q['E'],0)

    def test_csv_partial_bin_and_unknown_omission(self):
        with tempfile.TemporaryDirectory() as d:
            export_counts(Path(d),[{'time_s':10,'arm':'E'}],11.5,self.p,{'page':'https://example.com'})
            with open(Path(d)/'counts.csv') as f:rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),4)
            self.assertEqual(sum(int(r['count']) for r in rows),1)
            self.assertEqual(float(rows[-1]['end_s']),11.5)
            self.assertEqual({r['arm'] for r in rows},{'E','W'})

    def test_partial_sumo_requires_explicit_assumption(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run=root/'run';run.mkdir()
            (run/'result.json').write_text(json.dumps({'manifest':{'unknown_arms':['N','S']}}))
            with self.assertRaisesRegex(ValueError,'Explicit'):prepare(run,root/'out')

    def test_profile_rejects_out_of_bounds_line(self):
        with tempfile.TemporaryDirectory() as d:
            self.p['gates'][0]['a']=[2,.1];path=Path(d)/'profile.json';path.write_text(json.dumps(self.p))
            with self.assertRaises(ValueError):load_profile(path)


if __name__=='__main__':unittest.main()
