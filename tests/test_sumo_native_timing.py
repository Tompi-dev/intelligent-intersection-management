"""Real SUMO regression: audit the applied native signal, including step zero."""
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from src.sumo_experiment import load_inputs, build_network, programmes, run
from src.controller import Timing
ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(importlib.util.find_spec('traci'), 'SUMO optional dependency not installed')
class NativeTimingRegression(unittest.TestCase):
    def test_initial_maximum_native_green_has_no_extra_second(self):
        c=json.loads((ROOT/'simulation/demo.json').read_text())
        c.update(warmup_s=0,drain_s=180)
        rows=[dict(start=0,end=18,arm=a,count=n,source='explicit integration fixture')
              for a,n in [('N',10),('S',8),('E',1),('W',1)]]
        timing=Timing();plan={'greens_s':[45,10]}
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);mapping=build_network(c,out)
            programmes(mapping,plan,timing,out/'programmes.add.xml')
            metrics=run(c,rows,timing,plan,mapping,out,1,'webster',0)
            with (out/'seed-1/webster/decisions.csv').open() as f:log=list(csv.DictReader(f))
            first=log[0]['signals']
            transition=next(float(row['time_s']) for row in log if row['signals']!=first)
            self.assertEqual(transition,45)
            self.assertEqual(metrics['transition_violations'],0)
            self.assertEqual(metrics['unfinished'],0)

