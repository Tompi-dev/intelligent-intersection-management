import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from src.damage_data import read_boxes, make_tasks, reviewed_export, labeling_config


@unittest.skipUnless(importlib.util.find_spec('PIL'), 'Optional image dependencies required')
class DamageDataTests(unittest.TestCase):
    def task(self, root):
        from PIL import Image
        image = root / 'photo.jpg'
        Image.new('RGB', (400, 300)).save(image)
        labels = root / 'labels'
        labels.mkdir()
        (labels / 'photo.txt').write_text('0 0.5 0.5 0.4 0.6\n')
        return make_tasks([image], ['Dent'], labels, root)[0]

    def test_source_predictions_require_explicit_human_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task = self.task(root)
            self.assertNotIn('annotations', task)
            self.assertEqual(task['predictions'][0]['result'][0]['value']['rectanglelabels'], ['Dent'])
            with self.assertRaises(ValueError):
                reviewed_export([task], ['Dent'], root / 'out')
            self.assertFalse((root / 'out').exists())

    def test_reviewed_rectangle_roundtrip_preserves_coordinates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task = self.task(root)
            task['annotations'] = [dict(result=copy.deepcopy(task['predictions'][0]['result']) + [
                dict(from_name='review', value=dict(choices=['reviewed']))])]
            self.assertEqual(reviewed_export([task], ['Dent'], root / 'out'), 1)
            boxes = read_boxes(root / 'out/photo.txt', ['Dent'])
            self.assertEqual(boxes, [(0, .5, .5, .4, .6)])

    def test_unassessable_cannot_become_empty_negative(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task = self.task(root)
            task['annotations'] = [dict(result=[dict(from_name='review', value=dict(choices=['unassessable']))])]
            with self.assertRaisesRegex(ValueError, 'Unassessable'):
                reviewed_export([task], ['Dent'], root / 'out')

    def test_invalid_polygon_or_unrelated_class_rejected(self):
        from prepare_damage_dataset import convert_annotation
        data = dict(size=dict(width=400, height=300), objects=[dict(classTitle='Dent', geometryType='polygon',
            points=dict(exterior=[[10,20], [110,20], [110,80]]))])
        line = convert_annotation(data)[0].split()
        self.assertEqual(line[0], '0')
        self.assertAlmostEqual(float(line[1]), .15)
        data['objects'][0]['classTitle'] = 'Windshield'
        with self.assertRaises(ValueError): convert_annotation(data)
        data['objects'][0]['classTitle'] = 'Dent'
        data['objects'][0]['points']['exterior'][0][0] = float('nan')
        with self.assertRaises(ValueError): convert_annotation(data)

    def test_local_path_and_box_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task = self.task(root)
            task['annotations'] = [dict(result=copy.deepcopy(task['predictions'][0]['result']) + [dict(from_name='review', value=dict(choices=['reviewed']))])]
            for image in ('https://example.com/photo.jpg', '/data/local-files/?d=../../photo.jpg'):
                task['data']['image'] = image
                with self.assertRaises(ValueError): reviewed_export([task], ['Dent'], root / 'out')
            path = root / 'bad.txt'
            for line in ('0 .5 .5 2 2', '0 nan .5 .1 .1', '0 0 0 1 1 1', '2 .5 .5 .1 .1'):
                path.write_text(line)
                with self.assertRaises(ValueError): read_boxes(path, ['Dent'])

    def test_xml_escapes_dataset_labels(self):
        import xml.etree.ElementTree as ET
        xml = ET.fromstring(labeling_config(['Dent & scratch', '"Cracked"']))
        self.assertEqual([n.attrib['value'] for n in xml.findall('.//Label')], ['Dent & scratch', '"Cracked"'])

    def test_expansion_preserves_locked_test_for_new_near_duplicates(self):
        from prepare_damage_dataset import assign_splits
        items=[dict(source_sha256='test',dhash=0,class_counts={'Dent':1}),
               dict(source_sha256='new-near-test',dhash=1,class_counts={'Dent':1}),
               dict(source_sha256='train',dhash=2**64-1,class_counts={'Scratch':1})]
        previous=dict(images=[dict(source_sha256='test',split='test'),dict(source_sha256='train',split='train')])
        counts=assign_splits(items,previous)
        self.assertEqual([i['split'] for i in items],['test','test','train'])
        self.assertEqual(counts,{'test':2,'train':1})

    def test_expansion_quarantines_conflicting_old_split_groups(self):
        from prepare_damage_dataset import assign_splits
        items=[dict(source_sha256='a',dhash=0,class_counts={'Dent':1}),
               dict(source_sha256='b',dhash=1,class_counts={'Dent':1})]
        previous=dict(images=[dict(source_sha256='a',split='train'),dict(source_sha256='b',split='test')])
        self.assertEqual(assign_splits(items,previous),{'quarantine':2})
        self.assertTrue(all(i['split']=='quarantine' for i in items))

    def test_invalid_annotation_group_cannot_become_a_negative_training_label(self):
        from prepare_damage_dataset import assign_splits
        items=[dict(source_sha256='a',dhash=0,class_counts={},invalid_annotation='Empty polygon'),
               dict(source_sha256='b',dhash=1,class_counts={'Dent':1})]
        self.assertEqual(assign_splits(items),{'quarantine':2})
        self.assertTrue(all(i['split']=='quarantine' for i in items))

    def test_group_stratification_is_reproducible(self):
        import random
        from prepare_damage_dataset import assign_splits
        rng=random.Random(40)
        data=[dict(source_sha256=str(i),dhash=rng.getrandbits(64),class_counts={['Dent','Cracked','Scratch'][i%3]:1}) for i in range(60)]
        first,second=copy.deepcopy(data),copy.deepcopy(data)
        assign_splits(first);assign_splits(second)
        self.assertEqual(first,second)
        self.assertEqual({i['split'] for i in first},{'train','val','test'})
        for split in ('train','val','test'):
            self.assertEqual({k for item in first if item['split']==split for k in item['class_counts']},{'Dent','Cracked','Scratch'})
