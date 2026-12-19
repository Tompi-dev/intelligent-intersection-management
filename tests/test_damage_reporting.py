import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from src.damage_reporting import recommendation,validate_review,vehicle_record,prepare_reviews
from src.number_plates import consensus,match_plate,normalize_plate


class ReportingTests(unittest.TestCase):
    def test_severe_never_issues_a_fine_or_replacement_order(self):
        d=recommendation('severe',validate_review({}),True)
        self.assertEqual(d['code'],'urgent_inspection')
        self.assertFalse(d['fine_issued']);self.assertFalse(d['replacement_ordered'])
        self.assertFalse(d['legal_violation_established'])

    def test_light_means_log_only_not_a_safety_certificate(self):
        d=recommendation('light',validate_review({}),True)
        self.assertEqual(d['code'],'record_only');self.assertIn('не подтверждение исправности',d['action'])

    def test_declared_brake_failure_overrides_light_without_imposing_a_fine(self):
        review=validate_review(dict(defects=['brakes_inoperative'],inspection_confirmed=True,inspection_basis='Unit-test operator statement, not real evidence'))
        d=recommendation('light',review,True)
        self.assertEqual(d['code'],'reported_critical_condition')
        self.assertEqual(d['legal_matches'][0]['reference_mrp'],15)
        self.assertFalse(d['fine_issued']);self.assertFalse(d['operator_statements_independently_verified'])

    def test_roadside_repair_exception_is_not_applied_to_critical_failure(self):
        review=validate_review(dict(defects=['brakes_inoperative','tyre_cord_or_separation'],inspection_confirmed=True,inspection_basis='Test only'))
        d=recommendation('medium',review,True)
        self.assertNotIn('pdd_other',{s['id'] for s in d['sources']})

    def test_operator_defects_require_inspection_basis_and_confirmation(self):
        for r in ({'defects':['driver_wiper_zone_crack']},{'defects':['brakes_inoperative'],'inspection_confirmed':True},{'defects':['invented']}):
            with self.assertRaises(ValueError):validate_review(r)

    def test_blank_or_injected_registration_is_not_saved_as_confirmed(self):
        for r in ({'plate_confirmed':True},{'plate':'<script>'},{'plate':'A\nB'},{'plate':'A'*33}):
            with self.assertRaises(ValueError):validate_review(r)
        self.assertEqual(validate_review({})['plate_status'],'not_read')

    def test_visual_report_saves_without_turning_incomplete_inspection_into_facts(self):
        drafts={'1':dict(plate='TEST123',defects=['brakes_inoperative'],inspection_confirmed=False,inspection_basis='')}
        result=prepare_reviews(drafts,'visual')
        self.assertEqual(result['1']['defects'],[])
        self.assertFalse(result['1']['inspection_confirmed'])
        self.assertEqual(result['1']['plate'],'TEST123')
        self.assertEqual(drafts['1']['defects'],['brakes_inoperative'])
        with self.assertRaises(ValueError):prepare_reviews(drafts,'technical')

    def test_unfinished_other_vehicle_does_not_block_single_vehicle_export(self):
        drafts={'1':{},'2':dict(defects=['brakes_inoperative'])}
        self.assertEqual(prepare_reviews(drafts,'technical',{'1'}),{'1':{}})
        with self.assertRaises(ValueError):prepare_reviews(drafts,'technical',{'1','2'})

    def test_visual_mode_does_not_relax_plate_validation(self):
        with self.assertRaises(ValueError):prepare_reviews({'1':{'plate_confirmed':True}},'visual')
        with self.assertRaises(ValueError):prepare_reviews({},'invented')

    def test_foreign_demo_cannot_become_an_rk_violation_by_a_checkbox(self):
        d=recommendation('severe',validate_review({}),True,True)
        self.assertEqual(d['jurisdiction'],'demo_reference_only');self.assertFalse(d['legal_violation_established'])


class PlateEvidenceTests(unittest.TestCase):
    def test_unseen_and_single_read_plates_are_not_invented(self):
        self.assertIsNone(consensus([])['text'])
        result=consensus([dict(text='TEST123',confidence=.99,box=[0,0,1,1])])
        self.assertIsNone(result['text']);self.assertEqual(result['candidate_text'],'TEST123')

    def test_repeated_ocr_is_still_not_human_verified(self):
        p=dict(text='TEST123',confidence=.99,box=[0,0,1,1])
        r=consensus([p,p]);self.assertEqual(r['text'],'TEST123');self.assertFalse(r['verified_by_human'])

    def test_conflicting_reads_abstain(self):
        values=[dict(text=t,confidence=.99) for t in ('TEST12','TEST13','TEST12','TEST13')]
        self.assertIsNone(consensus(values)['text'])

    def test_plate_cannot_be_attached_to_a_different_vehicle(self):
        p=dict(text='TEST123',confidence=.99,detector_confidence=.9,box=[.7,.7,.9,.8])
        self.assertIsNone(match_plate([p],[0,0,.5,.5]))
        self.assertEqual(match_plate([p],[.6,.6,1,1])['text'],'TEST123')


if __name__=='__main__':unittest.main()
