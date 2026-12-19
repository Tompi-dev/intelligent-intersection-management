import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.vision import ROOT
from src.damage_photo import process_damage_photo
from src.damage_reporting import make_report_bundle


class PhotoInspectionTests(unittest.TestCase):
    def test_photo_result_can_generate_real_documents_without_an_inspection(self):
        import cv2
        import numpy as np
        frame=np.random.default_rng(42).integers(0,255,(320,480,3),dtype=np.uint8)
        ok,jpg=cv2.imencode('.jpg',frame);self.assertTrue(ok)
        subject=dict(id=1,tracked=False,vehicle_class='photo subject',vehicle_confidence=None,box=[0,0,1,1],
            findings=[dict(label='Dent',confidence=.8,box=[.2,.2,.6,.6])],damage_status='candidate_damage_detected',
            quality={'assessable':True},reason='Test-only model stub',repeat_evidence=False,
            severity=dict(label='medium',confidence=.8,scores={'light':.1,'medium':.8,'severe':.1},accepted=True))
        (ROOT/'artifacts').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as temp:
            run=Path(temp)/'photo'
            with patch('src.damage_video.inspect_vehicle',return_value=subject),patch('src.number_plates.read_plates',return_value=[]):
                result=process_damage_photo(jpg.tobytes(),run,'unit-test.jpg','closeup')
            self.assertEqual(result['media_kind'],'photo')
            self.assertEqual(result['summary']['photo_subjects'],1)
            self.assertFalse(result['manifest']['temporal_evidence'])
            self.assertFalse((run/'video.mp4').exists())
            out=run/'reports'/'visual'
            export=make_report_bundle(run,out,mode='all',review_mode='visual',reviews={'1':{'defects':['brakes_inoperative']}})
            self.assertEqual(export['vehicles'],1)
            for name in ('summary.pdf','summary.docx','summary.csv','vehicle-reports.zip'):
                self.assertGreater((out/name).stat().st_size,20)
            record=json.loads((out/'vehicle-0001/record.json').read_text())
            self.assertEqual(record['media_kind'],'photo')
            self.assertEqual(record['review']['operator_reported_defects'],[])
            self.assertFalse(record['decision']['legal_violation_established'])

    def test_bad_scope_is_rejected_before_creating_an_output(self):
        with self.assertRaises(ValueError):process_damage_photo(b'',ROOT/'artifacts/never-created-photo-test',scope='invented')

    def test_invalid_photo_has_a_clear_decode_error(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as temp:
            with self.assertRaisesRegex(ValueError,'decode|JPEG|PNG|WebP'):
                process_damage_photo(b'not an image',Path(temp)/'bad')
