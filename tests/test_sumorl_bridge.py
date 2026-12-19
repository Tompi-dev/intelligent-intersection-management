"""Real SUMO-RL contract: requested actions cannot skip lamp clearances."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from src.sumo_experiment import build_network,programmes
from src.controller import Timing
ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(importlib.util.find_spec('sumo_rl'),'SUMO-RL dependency optional')
class SumoRLTests(unittest.TestCase):
    def test_action_requests_obey_yellow_allred_and_maximum_green(self):
        from src.sumorl_bridge import GuardedSumoEnv
        c=json.loads((ROOT/'simulation/demo.json').read_text());t=Timing()
        with tempfile.TemporaryDirectory(prefix="iim space path ") as d:
            out=Path(d);mapping=build_network(c,out);programmes(mapping,{'greens_s':[10,10]},t,out/'programmes.add.xml')
            (out/'routes.xml').write_text('<routes/>')
            env=GuardedSumoEnv(out/'junction.net.xml',out/'routes.xml',out/'programmes.add.xml',mapping,t,100)
            try:
                obs,info=env.reset(seed=4)
                self.assertTrue(env.observation_space.contains(obs))
                stages=[]
                for now in range(70):
                    obs,reward,terminated,truncated,info=env.step(1)
                    self.assertTrue(env.observation_space.contains(obs));stages.append(info['controller']['stage'])
                    signal=info['applied_signals']
                    self.assertFalse(all(signal[mapping[a]] in 'Gg' for a in 'NE'))
                self.assertEqual(stages[:10],['GREEN']*10)
                self.assertEqual(stages[10:13],['YELLOW']*3)
                self.assertEqual(stages[13:15],['ALL_RED']*2)
                self.assertEqual(stages[15:60],['GREEN']*45)
                self.assertEqual(stages[60:63],['YELLOW']*3)
                self.assertGreater(env.audit.switches,1)
                with self.assertRaises(ValueError):env.step(9)
            finally:env.close()
