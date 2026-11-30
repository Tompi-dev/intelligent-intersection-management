import copy
import json
from pathlib import Path
import unittest
from src.controller import SmoothedController
from src.traffic_analysis import build_traffic_analysis

ROOT=Path(__file__).resolve().parents[1]


def recording(samples,events=None,duration=10):
    c=SmoothedController();frames=[]
    for now,queues,detections in samples:
        known=all(v is not None for v in queues.values())
        frames.append(dict(time_s=now,queues=queues,detections=detections,
            decision=c.tick(now,dict(timestamp_s=now,queues=queues) if known else None)))
    return dict(frames=frames,profile=json.loads((ROOT/'vision/aerial.json').read_text()),
        events=events or [],duration_s=duration,manifest={'count_semantics':'test fixture'})


class TrafficAnalysisTests(unittest.TestCase):
    def test_roi_detection_does_not_assign_junction_objects_to_a_direction(self):
        q=dict(N=0,S=0,E=0,W=0)
        detections=[dict(reference_anchor=[.45,.22],box=[0,0,0,0]),dict(reference_anchor=[.1,.1],box=[0,0,0,0])]
        a=build_traffic_analysis(recording([(0,q,detections)]))
        self.assertEqual(a['frames'][0]['detected_in_roi']['N'],1)
        self.assertEqual(a['frames'][0]['outside_rois'],1)

    def test_full_clip_flow_and_share(self):
        q=dict(N=0,S=0,E=0,W=0)
        a=build_traffic_analysis(recording([(0,q,[]),(5,q,[])],[{'time_s':1,'arm':'N'},{'time_s':2,'arm':'S'}]))
        self.assertEqual(a['summary']['N']['rate_veh_min'],6)
        self.assertEqual(a['summary']['N']['share_pct'],50)
        self.assertEqual(a['frames'][0]['passages_so_far']['N'],0)
        self.assertEqual(a['frames'][1]['passages_so_far']['N'],1)

    def test_unobserved_approach_has_no_invented_count_or_rate(self):
        q=dict(N=None,S=None,E=2,W=3)
        data=recording([(0,q,[])]);data['profile']['observed_arms']=['E','W']
        a=build_traffic_analysis(data)
        self.assertIsNone(a['summary']['N']['passages'])
        self.assertIsNone(a['summary']['N']['rate_veh_min'])
        self.assertIsNone(a['frames'][0]['filtered'])
        self.assertEqual(a['frames'][0]['decision']['mode'],'FIXED_FALLBACK')

    def test_smoothing_calculation_exposes_actual_python_filter_state(self):
        a=build_traffic_analysis(recording([(0,dict(N=0,S=0,E=0,W=0),[]),(1,dict(N=0,S=0,E=10,W=0),[])]))
        row=a['frames'][1]
        self.assertAlmostEqual(row['alpha'],0.1812692469)
        self.assertAlmostEqual(row['filtered'][1],1.812692469)
        self.assertEqual(row['previous_filtered'],[0,0])

    def test_changed_recorded_decision_is_rejected(self):
        data=recording([(0,dict(N=0,S=0,E=0,W=0),[])])
        data['frames'][0]['decision']['group']='EW'
        with self.assertRaisesRegex(ValueError,'differs'):build_traffic_analysis(data)

    def test_zero_count_has_undefined_share_and_no_nan(self):
        a=build_traffic_analysis(recording([(0,dict(N=0,S=0,E=0,W=0),[])]))
        self.assertIsNone(a['summary']['N']['share_pct'])
        self.assertEqual(a['summary']['N']['rate_veh_min'],0)
        json.dumps(a,allow_nan=False)
