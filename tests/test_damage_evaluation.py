import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from src.damage_evaluation import iou, match, summarize, select_threshold
from src.damage_detection import active_model_folder
from install_damage import install


def pred(score=.9,cls=0):
    return dict(class_id=cls,confidence=score,box=[.1,.1,.8,.8])


class DamageEvaluationTests(unittest.TestCase):
    def test_iou_and_one_to_one_matching(self):
        self.assertEqual(iou([0,0,1,1],[0,0,1,1]),1)
        self.assertEqual(iou([0,0,.1,.1],[.9,.9,1,1]),0)
        counts,_=match([pred(),pred(.8)],[dict(class_id=0,box=[.1,.1,.8,.8])],.5)
        self.assertEqual(counts['tp'],1);self.assertEqual(counts['fp'],1);self.assertEqual(counts['fn'],0)

    def test_wrong_class_and_below_threshold_do_not_match(self):
        counts,_=match([pred(.9,1),pred(.2)],[dict(class_id=0,box=[.1,.1,.8,.8])],.5)
        self.assertEqual(counts['tp'],0);self.assertEqual(counts['fp'],1);self.assertEqual(counts['fn'],1)

    def test_abstention_is_not_counted_as_an_intact_negative(self):
        rows=[dict(width=640,height=480,quality=dict(assessable=False),predictions=[pred()],
            truth=[dict(class_id=0,box=[.1,.1,.8,.8])])]
        result=summarize(rows,.5)
        self.assertEqual(result['coverage'],0);self.assertEqual(result['fn'],1)
        self.assertEqual(summarize(rows,.5,False)['tp'],1)

    def test_calibration_uses_validation_f1_and_deterministic_tie_rule(self):
        rows=[dict(width=640,height=480,quality=dict(assessable=True),predictions=[pred(.72),pred(.2,1)],
            truth=[dict(class_id=0,box=[.1,.1,.8,.8])])]
        result=select_threshold(rows)
        self.assertEqual(result['threshold'],.7)
        self.assertEqual(result['selected_metrics']['f1'],1)

    def test_version_install_preserves_legacy_and_refuses_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);weights=root/'candidate.pt';weights.write_bytes(b'fixture only, never executed')
            legacy=root/'models';legacy.mkdir();(legacy/'best.pt').write_bytes(b'legacy')
            metadata=dict(task='damage_detection',sha256=hashlib.sha256(weights.read_bytes()).hexdigest(),
                held_out_evaluation=dict(map50=.2,map50_95=.1,precision=.3,recall=.2),calibration=dict(threshold=.4))
            manifest=root/'model.json';manifest.write_text(json.dumps(metadata))
            folder=install(weights,manifest,'full-v2',legacy,True)
            self.assertEqual(active_model_folder(legacy),folder)
            self.assertEqual((legacy/'best.pt').read_bytes(),b'legacy')
            with self.assertRaises(ValueError):install(weights,manifest,'full-v2',legacy,True)
            with self.assertRaises(ValueError):install(weights,manifest,'../escape',legacy)

    def test_version_pointer_cannot_escape_models(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'active.json').write_text(json.dumps(dict(version='../../outside')))
            with self.assertRaises(ValueError):active_model_folder(root)

    def test_paired_bootstrap_uses_identical_images_and_grouped_resampling(self):
        import importlib.util
        if not importlib.util.find_spec('numpy'):self.skipTest('Optional numpy required')
        from bootstrap_damage import paired_interval
        rows=[dict(image='a.jpg',width=640,height=480,quality=dict(assessable=True),predictions=[],
            truth=[dict(class_id=0,box=[.1,.1,.8,.8])])]
        candidate=[dict(**{k:v for k,v in rows[0].items() if k!='predictions'},predictions=[pred()])]
        result=paired_interval(rows,candidate,[.5,.5],{'a.jpg':'one-vehicle-image-group'},100)
        self.assertEqual(result['f1_difference'],1)
        self.assertEqual(result['ci95'],[1,1])
        with self.assertRaises(ValueError):paired_interval(rows,[],[.5,.5],{})
