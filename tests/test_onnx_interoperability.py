"""Real export/ByteTrack interoperability checks; optional heavy dependencies."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
EXPORTED=(ROOT/'models/onnx-v1/manifest.json').is_file()
HAS_TORCH=importlib.util.find_spec('ultralytics') is not None


@unittest.skipUnless(EXPORTED and HAS_TORCH,'Local ONNX exports and reference Ultralytics runtime required')
class ExportInteroperability(unittest.TestCase):
    def test_reference_and_exported_models_agree_on_public_frames(self):
        import cv2
        import numpy as np
        from ultralytics import YOLO
        from src.onnx_yolo import OnnxYOLO
        from src.inference_backend import release_runtime
        cases=[('models/yolo11n.pt',False),('models/yolo11n-obb.pt',True),
               ('models/damage/versions/full-v2/best.pt',False),('models/damage-severity/best.pt',False)]
        for relative,aerial in cases:
            with self.subTest(model=relative):
                image=cv2.imread(str(ROOT/'artifacts/vision'/('analysis-20261218-141808-397037' if aerial else 'damage-ready-street-anpr-v1')/'poster.jpg'))
                self.assertIsNotNone(image)
                model=OnnxYOLO(ROOT/relative);size=224 if model.task=='classify' else 640
                expected=YOLO(str(ROOT/relative)).predict(image,imgsz=size,rect=False,conf=.2,iou=.5,verbose=False)[0]
                actual=model.predict(image,conf=.2,iou=.5)[0]
                if model.task=='classify':
                    np.testing.assert_allclose(actual.probs.data,expected.probs.data.cpu().numpy(),atol=2e-5,rtol=1e-4)
                else:
                    a=actual.obb if aerial else actual.boxes;b=expected.obb if aerial else expected.boxes
                    self.assertGreater(len(a),0);self.assertEqual(len(a),len(b))
                    np.testing.assert_array_equal(a.cls,b.cls.cpu().numpy())
                    np.testing.assert_allclose(a.conf,b.conf.cpu().numpy(),atol=2e-5,rtol=1e-4)
                    np.testing.assert_allclose(a.xyxy,b.xyxy.cpu().numpy(),atol=.05,rtol=1e-3)

    def test_numpy_oriented_geometry_agrees_with_upstream_tracker(self):
        import numpy as np
        from third_party.bytetrack.numpy_ops import batch_probiou
        from ultralytics.utils.metrics import batch_probiou as reference
        rng=np.random.default_rng(42)
        boxes=np.concatenate([rng.uniform(0,100,(12,2)),rng.uniform(5,30,(12,2)),rng.uniform(0,3.14,(12,1))],axis=1).astype(np.float32)
        np.testing.assert_allclose(batch_probiou(boxes[:6],boxes[6:]),reference(boxes[:6],boxes[6:]).numpy(),atol=1e-5)


@unittest.skipUnless(EXPORTED and importlib.util.find_spec('onnxruntime'),'Installed ONNX runtime and exports required')
class LeanRuntimeIsolation(unittest.TestCase):
    def test_real_vehicle_inference_and_bytetrack_never_import_torch(self):
        code="""
import cv2,sys
from src.onnx_yolo import OnnxYOLO
from src.vision import ROOT
image=cv2.imread(str(ROOT/'artifacts/vision/damage-ready-street-anpr-v1/poster.jpg'))
model=OnnxYOLO(ROOT/'models/yolo11n.pt')
a=model.track(image,conf=.25)[0].boxes
b=model.track(image,conf=.25)[0].boxes
assert len(a)>0 and a.id is not None and b.id is not None
assert a.id[0]==b.id[0]
assert 'torch' not in sys.modules and 'ultralytics' not in sys.modules
"""
        subprocess.run([sys.executable,'-c',code],cwd=ROOT,check=True,timeout=60,
            env={**os.environ,'IIM_INFERENCE_BACKEND':'onnx'},capture_output=True)


if __name__=='__main__':unittest.main()
