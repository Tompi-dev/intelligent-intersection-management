"""SUMO-RL 1.4.5 environment with IIM's explicit yellow/all-red supervisor.

Upstream fixed_ts=True prevents phase rewriting. This does NOT mean IIM is
fixed-time: IIM sets actual signals before each upstream one-second step.
No monkeypatch of third-party classes; upstream owns TraCI, stepping and reward.
"""
import os
from pathlib import Path
import importlib.metadata
import numpy as np
import gymnasium as gym
from gymnasium import spaces
import sumo  # Official wheel supplies SUMO_HOME.
os.environ.setdefault('SUMO_HOME',sumo.SUMO_HOME)
os.environ['PATH']=str(Path(sumo.SUMO_HOME)/'bin')+os.pathsep+os.environ.get('PATH','')
from sumo_rl import SumoEnvironment
from sumo_rl.environment.observations import ObservationFunction
from src.controller import Controller, SmoothedController
from src.sumo_experiment import SignalAudit, states


class PathSafeSumoEnvironment(SumoEnvironment):
    """Headless launch adapter: SUMO-RL 1.4.5 splits quoted paths on spaces.

    Only process launch is overridden; upstream reset, stepping, observations
    and rewards remain in use. Pass argv directly to TraCI, never a shell.
    """
    def __init__(self,*args,extra_args=(),**kwargs):
        self.iim_extra_args=list(extra_args)
        super().__init__(*args,**kwargs)

    def _start_simulation(self):
        import traci
        if self.use_gui or self.render_mode is not None:
            raise ValueError('This adapter supports headless SUMO and FCD replay only')
        argv=[self._sumo_binary,'-n',self._net,'-r',self._route]
        options={'--max-depart-delay':self.max_depart_delay,'--waiting-time-memory':self.waiting_time_memory,
                 '--time-to-teleport':self.time_to_teleport,'--seed':self.sumo_seed}
        if self.begin_time:options['--begin']=self.begin_time
        for key,value in options.items():argv.extend([key,str(value)])
        if not self.sumo_warnings:argv.append('--no-warnings')
        argv.extend(self.iim_extra_args)
        traci.start(argv,label=self.label,numRetries=3)
        self.sumo=traci.getConnection(self.label)


class AppliedObservation(ObservationFunction):
    """Observed applied lamps and incoming stopped queues, not stale phase IDs."""
    def observation_space(self):
        return spaces.Box(0,np.inf,shape=(8,),dtype=np.float32)

    def __call__(self):
        conn=self.ts.sumo
        mapping=self.ts.env.iim_mapping
        lamps=conn.trafficlight.getRedYellowGreenState(self.ts.id)
        queues=[conn.edge.getLastStepHaltingNumber('in'+a) for a in 'NSEW']
        ns=all(lamps[mapping[a]] in 'Gg' for a in 'NS')
        ew=all(lamps[mapping[a]] in 'Gg' for a in 'EW')
        return np.array([ns,ew,any(c in 'yY' for c in lamps),all(c=='r' for c in lamps),*queues],dtype=np.float32)


class GuardedSumoEnv(gym.Env):
    """RL-ready API; existing H2/raw policies are deterministic, not trained RL.

    External action 0 requests NS, 1 requests EW. Clearance/min/max green always
    override requests. Observations contain applied lamps and SUMO queues.
    """
    metadata={'render_modes':[]}

    def __init__(self,net,routes,additional,mapping,timing,horizon,seed=1,policy='external',tau=5,fcd=None):
        super().__init__()
        if policy not in ('external','longest_queue','smoothed_hysteresis'):
            raise ValueError('Unknown guarded policy')
        self.mapping=mapping;self.timing=timing;self.policy=policy;self.tau=tau;self.seed_value=seed
        self.action_space=spaces.Discrete(2);self.observation_space=spaces.Box(0,np.inf,shape=(8,),dtype=np.float32)
        # delta=1/yellow=0 refer ONLY to upstream scheduling. Actual yellow and
        # all-red durations are enforced below by Controller and SignalAudit.
        argv=['--additional-files',str(additional),'--step-length','1','--no-step-log','true','--duration-log.disable','true']
        if fcd:argv+=['--fcd-output',str(fcd)]
        self.upstream=PathSafeSumoEnvironment(net_file=str(net),route_file=str(routes),single_agent=True,
            fixed_ts=True,delta_time=1,yellow_time=0,min_green=int(timing.min_green),max_green=int(timing.max_green),
            num_seconds=int(horizon),sumo_seed=seed,time_to_teleport=-1,
            observation_class=AppliedObservation,reward_fn=lambda ts:-float(ts.get_total_queued()),
            add_system_info=True,add_per_agent_info=False,sumo_warnings=False,extra_args=argv)

    @property
    def connection(self):return self.upstream.sumo

    def reset(self,seed=None,options=None):
        super().reset(seed=seed)
        self.upstream.iim_mapping=self.mapping
        # Constructor already built observation functions but calls them at reset only.
        observation,info=self.upstream.reset(seed=self.seed_value if seed is None else seed)
        self.controller=SmoothedController(self.timing,self.tau) if self.policy=='smoothed_hysteresis' else Controller(self.timing)
        if self.policy=='longest_queue':
            from dataclasses import replace
            self.controller=Controller(replace(self.timing,hysteresis=0))
        self.audit=SignalAudit(self.mapping,self.timing)
        self.connection.trafficlight.setRedYellowGreenState('J',states(self.mapping)[0])
        self.last_decision=None
        return self.upstream.traffic_signals['J'].compute_observation(),info

    def step(self,action):
        if action is not None and not self.action_space.contains(action):raise ValueError('Action must be 0 (NS), 1 (EW), or None for configured policy')
        now=self.upstream.sim_step
        queues={a:self.connection.edge.getLastStepHaltingNumber('in'+a) for a in 'NSEW'}
        if self.policy=='external':
            if action is None:raise ValueError('External policy needs an action')
            # Translate request into demand without bypassing controller guards.
            desired='NS' if int(action)==0 else 'EW'
            observed={a:100 if a in desired else 0 for a in 'NSEW'}
        else:observed=queues
        decision=self.controller.tick(now,dict(timestamp_s=now,queues=observed))
        phase=(0 if self.controller.group=='NS' else 3)+{'GREEN':0,'YELLOW':1,'ALL_RED':2}[decision['stage']]
        self.connection.trafficlight.setRedYellowGreenState('J',states(self.mapping)[phase])
        observation,reward,terminated,truncated,info=self.upstream.step(None)
        applied=self.connection.trafficlight.getRedYellowGreenState('J')
        self.audit.step(now,applied)
        self.last_decision=dict(time_s=now,signals=applied,reason=decision['reason'],**queues)
        info.update(applied_signals=applied,controller=decision,engine='sumo-rl',queues=queues)
        return observation,reward,terminated,truncated,info

    def close(self):
        self.upstream.close()
        self.upstream.sumo=None


def version():return importlib.metadata.version('sumo-rl')
