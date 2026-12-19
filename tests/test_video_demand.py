import copy
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from src.video_demand import export_demand


def fixture():
    return dict(duration_s=12.5,profile=dict(observed_arms=list('NSEW'),gates=[dict(name='N gate')],bin_s=10),
        manifest=dict(video_sha256='fixture',incomplete_coverage_arms=[]),events=[
        dict(time_s=.2,arm='N',track_id=1,gate='N gate',vehicle_class='bus'),
        dict(time_s=12.2,arm='E',track_id=2,gate='E gate',vehicle_class='car')])


class DemandTests(unittest.TestCase):
    def test_timestamp_class_and_partial_tail_survive_export(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);r=export_demand(fixture(),out)
            self.assertTrue(r['counts_match']);self.assertEqual(r['total_routes'],2)
            vehicles=ET.parse(out/'video-routes.rou.xml').getroot().findall('vehicle')
            self.assertEqual([float(v.get('depart')) for v in vehicles],[.2,12.2])
            self.assertNotEqual(vehicles[0].get('type'),vehicles[1].get('type'))
            intervals=ET.parse(out/'edge-counts.xml').getroot().findall('interval')
            self.assertEqual(float(intervals[-1].get('end')),12.5)
            self.assertIn('NOT CV accuracy',r['assumptions'][3])

    def test_partial_requires_explicit_zero_assumption(self):
        result=fixture();result['profile']['observed_arms']=['N','E']
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError,'Missing'):export_demand(result,Path(d))
            r=export_demand(result,Path(d),True)
            self.assertEqual(r['unknown_assumed_zero'],['S','W'])

    def test_duplicate_crossing_cannot_double_demand(self):
        result=fixture();result['events'].append(copy.deepcopy(result['events'][0]))
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError,'Duplicate'):export_demand(result,Path(d))

    def test_no_detection_count_is_substituted_for_crossings(self):
        result=fixture();result['events']=[]
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError,'No crossings'):export_demand(result,Path(d))

    def test_unknown_or_out_of_time_event_is_rejected(self):
        for arm,t in [('X',1),('N',12.5),('N',float('nan'))]:
            result=fixture();result['events'][0].update(arm=arm,time_s=t)
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(ValueError):export_demand(result,Path(d))

    def test_detection_only_not_a_valid_control_input(self):
        result=fixture();result['profile']['gates']=[]
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError,'Directional'):export_demand(result,Path(d))
