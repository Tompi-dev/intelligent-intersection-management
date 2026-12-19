import importlib.util
from pathlib import Path
import tempfile
import unittest
from src.vehicle_inspection import inspect_frame, classify_crop
from train_inspection import validate_data

@unittest.skipUnless(importlib.util.find_spec('cv2'),'Vision dependency required')
class InspectionTests(unittest.TestCase):
    def test_missing_specialist_model_never_invents_condition(self):
        import numpy as np
        crop=np.random.default_rng(42).integers(0,256,(160,160,3),dtype=np.uint8)
        with tempfile.TemporaryDirectory() as d:
            for task in ('tires','windshield','fog_lights'):
                r=classify_crop(crop,task,Path(d))
                self.assertEqual(r['label'],'unknown');self.assertIsNone(r['confidence'])
                self.assertIn('No trained',r['reason'])

    def test_insufficient_crop_abstains_even_with_model_directory(self):
        import numpy as np
        r=classify_crop(np.zeros((32,32,3),dtype=np.uint8),'windshield')
        self.assertEqual(r['label'],'unknown');self.assertIn('96',r['reason'])

    def test_invalid_region_and_time_rejected_before_reading_video(self):
        for t,regions in [(float('nan'),{}),(0,{'tires':[0,0,2,1]}),(0,{'typo':[0,0,1,1]})]:
            with self.assertRaises(ValueError):inspect_frame('no-file.mp4',t,regions,Path('must-not-be-created'))

    def test_training_cannot_proceed_without_reviewed_dataset(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):validate_data(Path(d),'tires')
