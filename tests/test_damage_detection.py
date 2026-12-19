import importlib.util
from pathlib import Path
import tempfile
import unittest
from src.damage_detection import assess_damage, decode_photo, read_video_frame


@unittest.skipUnless(importlib.util.find_spec('cv2'), 'Optional vision dependencies required')
class DamageDetectionTests(unittest.TestCase):
    def test_missing_weights_abstain_without_claiming_intact(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as temp:
            result = assess_damage(np.zeros((300,400,3),dtype=np.uint8), Path(temp))
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['findings'], [])
        self.assertFalse(result['affects_signal_control'])
        self.assertIn('not proof', result['warning'])

    def test_wrong_checksum_blocks_model_loading(self):
        import json
        import numpy as np
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'best.pt').write_bytes(b'not a model')
            (root/'model.json').write_text(json.dumps(dict(task='damage_detection',sha256='wrong')))
            result = assess_damage(np.zeros((300,400,3),dtype=np.uint8), root)
        self.assertEqual(result['status'],'unknown')
        self.assertIn('checksum',result['reason'])

    def test_invalid_photo_and_time_are_rejected(self):
        with self.assertRaises(ValueError): decode_photo(b'not an image')
        for t in (float('nan'), float('inf'), -1, True):
            with self.assertRaises(ValueError): read_video_frame('absent.mp4',t)

    def test_large_photo_is_resized_preserving_aspect(self):
        from io import BytesIO
        from PIL import Image
        buffer=BytesIO()
        Image.new('RGB',(2000,1000)).save(buffer,format='JPEG')
        frame=decode_photo(buffer.getvalue())
        self.assertEqual(frame.shape,(800,1600,3))
