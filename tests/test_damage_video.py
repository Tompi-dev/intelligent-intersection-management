import tempfile
import unittest
from pathlib import Path
from src.damage_severity import assess_severity, interpret_scores
from src.damage_video import DamageHistory, aggregate_severity, global_damage_box, source_video
from train_severity import classification_metrics


class SeverityTests(unittest.TestCase):
    def test_no_localized_proposal_never_becomes_a_severity_or_healthy_class(self):
        result=assess_severity(None,[])
        self.assertEqual(result['label'],'unknown')
        self.assertFalse(result['accepted'])
        self.assertIn('no healthy class',result['reason'])

    def test_severity_is_a_trained_class_not_a_confidence_bin(self):
        for label in ('light','medium','severe'):
            scores={c:.05 for c in ('light','medium','severe')};scores[label]=.9
            result=interpret_scores(scores,.5,.15)
            self.assertEqual(result['label'],label)

    def test_ambiguous_predictions_abstain_with_scores_preserved(self):
        scores={'light':.48,'medium':.47,'severe':.05}
        result=interpret_scores(scores,.5,.15)
        self.assertEqual(result['label'],'unknown');self.assertEqual(result['scores'],scores)

    def test_invalid_scores_are_rejected(self):
        for scores in ({'light':float('nan'),'medium':.4,'severe':.6},{'low':1}):
            with self.assertRaises(ValueError):interpret_scores(scores,.5,.15)

    def test_test_confusion_matrix_includes_all_errors(self):
        rows=[dict(truth='light',scores=dict(light=.9,medium=.05,severe=.05)),
              dict(truth='medium',scores=dict(light=.9,medium=.05,severe=.05)),
              dict(truth='severe',scores=dict(light=.4,medium=.3,severe=.3))]
        result=classification_metrics(rows,['light','medium','severe'])
        self.assertEqual(result['confusion_matrix'],[[1,0,0],[1,0,0],[1,0,0]])
        selective=classification_metrics(rows,['light','medium','severe'],.5,.15)
        self.assertEqual(selective['accepted'],2);self.assertAlmostEqual(selective['coverage'],2/3)


class DamageVideoTests(unittest.TestCase):
    def test_clip_severity_ties_and_single_observations_are_unknown(self):
        self.assertEqual(aggregate_severity({'severe':9,'medium':9}),'unknown')
        self.assertEqual(aggregate_severity({'severe':1}),'unknown')
        self.assertEqual(aggregate_severity({'light':6,'medium':4}),'light')

    def test_repeated_proposals_require_same_track_and_current_evidence(self):
        h=DamageHistory()
        self.assertFalse(h.update(1,0,True));self.assertFalse(h.update(2,.5,True))
        self.assertTrue(h.update(1,.5,True));self.assertFalse(h.update(1,1,False))
        self.assertFalse(h.update(1,4,True))

    def test_crop_box_is_projected_into_original_video_coordinates(self):
        result=global_damage_box([.25,.1,.75,.8],[.2,.1,.6,.9])
        for a,b in zip(result,[.3,.18,.5,.74]):self.assertAlmostEqual(a,b)

    def test_catalog_cannot_open_arbitrary_paths_or_urls(self):
        for key in ('../../secret','https://example.com/video.mp4',None,[] ):
            with self.assertRaises(ValueError):source_video(key)


if __name__=='__main__':unittest.main()
