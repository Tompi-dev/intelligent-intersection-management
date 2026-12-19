"""IIM-18 / IIM-19: reproducible two-phase SUMO/TraCI benchmark.

Only through movements and one incoming lane per approach are supported.
The default fixture is synthetic. Input provenance is carried into every result.
"""
from __future__ import annotations
import argparse
import csv
from dataclasses import replace
import hashlib
import html
import json
import math
from pathlib import Path
import random
import shutil
import socket
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET
from src.controller import ARMS, Controller, SmoothedController, Timing, finite

POLICIES = ('webster', 'actuated', 'longest_queue', 'smoothed_hysteresis')
OPPOSITE = {'N':'S','S':'N','E':'W','W':'E'}

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)+'\n')

def xml(path, root):
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)

def load_inputs(config_path, counts_path):
    c=json.loads(Path(config_path).read_text())
    if set(c['approaches']) != ARMS:
        raise ValueError('geometry needs exactly N, S, E, W')
    for arm, xy in c['approaches'].items():
        if len(xy)!=2 or math.hypot(*(finite(v, 'coordinate') for v in xy)) < 30:
            raise ValueError('approach endpoints need finite coordinates >=30 m from centre')
        x,y=xy
        if not {'N':y>0,'S':y<0,'E':x>0,'W':x<0}[arm]:
            raise ValueError('endpoint does not match its cardinal arm')
    for key in ('speed_m_s','saturation_veh_h_lane','drain_s','smoothing_tau_s'):
        if finite(c[key],key)<=0:raise ValueError(key+' must be positive')
    if finite(c['warmup_s'],'warmup_s')<0:raise ValueError('warmup must be nonnegative')
    timing=Timing(min_green=c['min_green_s'],max_green=c['max_green_s'],
        yellow=c['yellow_s'],all_red=c['all_red_s'],
        fixed_green=c['min_green_s'],hysteresis=c['hysteresis_vehicles'])
    for kind in ('geometry','demand'):
        if c[kind+'_evidence'] not in ('synthetic','field') or not c[kind+'_source'].strip():
            raise ValueError('explicit synthetic/field provenance and source are required')
    with Path(counts_path).open(newline='') as f: raw=list(csv.DictReader(f))
    rows=[];bins={}
    for row in raw:
        start,end=float(row['start_s']),float(row['end_s']);arm=row['arm']
        count=int(row['count'])
        if not all(math.isfinite(x) for x in (start,end)) or start<0 or end<=start or arm not in ARMS or count<0 or str(count)!=row['count'].strip() or not row['source'].strip():
            raise ValueError('invalid demand row')
        key=(start,end);arms=bins.setdefault(key,set())
        if arm in arms:raise ValueError('duplicate interval/arm')
        arms.add(arm);rows.append(dict(start=start,end=end,arm=arm,count=count,source=row['source']))
    previous=0
    for (start,end),arms in sorted(bins.items()):
        if start!=previous or arms!=ARMS:raise ValueError('bins must cover all arms and be contiguous from zero')
        previous=end
    if not rows or previous<=c['warmup_s'] or not sum(r['count'] for r in rows):
        raise ValueError('nonempty demand beyond warmup required')
    if any(c[k]!=int(c[k]) for k in ('warmup_s','drain_s','min_green_s','max_green_s','yellow_s','all_red_s')):
        raise ValueError('this benchmark requires integer second timings')
    return c,rows,timing

def webster_plan(rows, c):
    """Two independent opposing through lanes: critical flow is max, not sum.

    Lost time is explicitly approximated as yellow+all-red for this fixture.
    Greens are bounded to the same limits as adaptive policies. This is a
    bounded Webster reference, not a calibrated field signal programme.
    """
    horizon=max(r['end'] for r in rows)
    rates={a:sum(r['count'] for r in rows if r['arm']==a)*3600/horizon for a in ARMS}
    sat=c['saturation_veh_h_lane']
    critical=[max(rates[a] for a in group)/sat for group in ('NS','EW')]
    y=sum(critical);lost=2*(c['yellow_s']+c['all_red_s'])
    lower=lost+2*c['min_green_s'];upper=lost+2*c['max_green_s']
    raw_cycle=(1.5*lost+5)/(1-y) if y<1 else None
    cycle=min(upper,max(lower,raw_cycle if raw_cycle is not None else upper))
    green=cycle-lost
    splits=[max(c['min_green_s'],min(c['max_green_s'],round(green*v/y if y else green/2))) for v in critical]
    return dict(greens_s=splits,cycle_s=sum(splits)+lost,raw_cycle_s=raw_cycle,
        critical_ratios=critical,saturation_ratio=y,oversaturated=y>=1,
        lost_time_assumption_s=lost,calibration_source='entire supplied demand; descriptive replay, not held-out effectiveness')

def binary(name):
    local=Path(sys.executable).parent/name
    found=str(local) if local.exists() else shutil.which(name)
    if not found:raise RuntimeError('Missing '+name+'; install requirements-sumo.txt in this Python environment')
    return found

def build_network(c, out):
    nodes=ET.Element('nodes');ET.SubElement(nodes,'node',id='J',x='0',y='0',type='traffic_light')
    edges=ET.Element('edges');cons=ET.Element('connections')
    for a,(x,y) in sorted(c['approaches'].items()):
        ET.SubElement(nodes,'node',id=a,x=str(x),y=str(y),type='priority')
        ET.SubElement(edges,'edge',id='in'+a,attrib={'from':a,'to':'J','numLanes':'1','speed':str(c['speed_m_s'])})
        ET.SubElement(edges,'edge',id='out'+a,attrib={'from':'J','to':a,'numLanes':'1','speed':str(c['speed_m_s'])})
        ET.SubElement(cons,'connection',attrib={'from':'in'+a,'to':'out'+OPPOSITE[a],'fromLane':'0','toLane':'0'})
    for name,root in [('nodes.nod.xml',nodes),('edges.edg.xml',edges),('connections.con.xml',cons)]:xml(out/name,root)
    cmd=[binary('netconvert'),'--node-files',str(out/'nodes.nod.xml'),'--edge-files',str(out/'edges.edg.xml'),
         '--connection-files',str(out/'connections.con.xml'),'--output-file',str(out/'junction.net.xml'),'--no-turnarounds','true']
    proc=subprocess.run(cmd,capture_output=True,text=True)
    (out/'netconvert.log').write_text(proc.stdout+proc.stderr)
    if proc.returncode:raise RuntimeError('netconvert failed; see '+str(out/'netconvert.log'))
    net=ET.parse(out/'junction.net.xml').getroot()
    mapping={e.attrib['from'][2:]:int(e.attrib['linkIndex']) for e in net.findall('connection') if e.get('tl')=='J'}
    if set(mapping)!=ARMS or set(mapping.values())!=set(range(4)):
        raise ValueError('network must have exactly four independently indexed straight signals')
    return mapping

def states(mapping):
    result=[]
    for group in ('NS','EW'):
        for colour in ('G','y','r'):
            s=['r']*4
            if colour!='r':
                for a in group:s[mapping[a]]=colour
            result.append(''.join(s))
    return result

def programmes(mapping, plan, t, path):
    root=ET.Element('additional')
    for policy in ('webster','actuated','external'):
        logic=ET.SubElement(root,'tlLogic',id='J',type='actuated' if policy=='actuated' else 'static',programID=policy,offset='0')
        for i,state in enumerate(states(mapping)):
            green=i in (0,3)
            duration=(plan['greens_s'][i//3] if policy=='webster' else 100000) if green else (t.yellow if i%3==1 else t.all_red)
            attrs=dict(duration=str(duration),state=state)
            if green and policy=='actuated':attrs.update(minDur=str(t.min_green),maxDur=str(t.max_green))
            ET.SubElement(logic,'phase',**attrs)
    xml(path,root)

def routes(rows, seed, path):
    rng=random.Random(seed);vehicles=[]
    for row in sorted(rows,key=lambda r:(r['start'],r['arm'])):
        for j in range(row['count']):
            depart=row['start']+(j+rng.random())*(row['end']-row['start'])/row['count']
            vehicles.append((depart,row['arm']))
    root=ET.Element('routes');ET.SubElement(root,'vType',id='car',accel='2.6',decel='4.5',sigma='0.5',length='5',minGap='2.5')
    demand={}
    for i,(depart,a) in enumerate(sorted(vehicles)):
        key='v'+str(i);demand[key]=round(depart,3)
        v=ET.SubElement(root,'vehicle',id=key,type='car',depart=str(demand[key]),departLane='0',departSpeed='max')
        ET.SubElement(v,'route',edges='in'+a+' out'+OPPOSITE[a])
    xml(path,root);return demand

class SignalAudit:
    def __init__(self,mapping,timing):
        self.mapping=mapping;self.t=timing;self.last=None;self.since=0;self.switches=0
    def step(self, now, signal):
        if len(signal)!=4:raise RuntimeError('unexpected TLS signal count')
        active=[a for a,i in self.mapping.items() if signal[i] in 'GgYy']
        group='NS' if set(active)==set('NS') else 'EW' if set(active)==set('EW') else None
        if active and group is None:raise RuntimeError('conflicting or partial green/yellow')
        colours={signal[self.mapping[a]] for a in active}
        if colours and not (colours <= set('Gg') or colours <= set('Yy')):
            raise RuntimeError('mixed green and yellow in one movement group')
        stage='ALL_RED' if not active else 'GREEN' if all(signal[self.mapping[a]] in 'Gg' for a in active) else 'YELLOW'
        state=(stage,group)
        if self.last and state!=self.last:
            elapsed=now-self.since
            if self.last[0]=='GREEN':
                if state!=('YELLOW',self.last[1]) or not self.t.min_green<=elapsed<=self.t.max_green:
                    raise RuntimeError('green timing/transition invariant violated')
                self.switches+=1
            elif self.last[0]=='YELLOW':
                if state!=('ALL_RED',None) or elapsed<self.t.yellow:raise RuntimeError('yellow clearance skipped')
            elif stage!='GREEN' or elapsed<self.t.all_red:raise RuntimeError('all-red clearance skipped')
            self.since=now
        if state[0]=='GREEN' and now-self.since>self.t.max_green:
            raise RuntimeError('maximum green exceeded')
        self.last=state

def run(c,rows,t,plan,mapping,out,seed,policy,noise,trajectories=False,route_file=None):
    import traci
    folder=out/f'seed-{seed}'/policy;folder.mkdir(parents=True,exist_ok=True)
    if route_file is None:
        demand=routes(rows,seed,folder/'routes.rou.xml')
    else:
        shutil.copyfile(route_file,folder/'routes.rou.xml')
        demand={v.get('id'):float(v.get('depart')) for v in ET.parse(route_file).getroot().findall('vehicle')}
    horizon=max(r['end'] for r in rows);cap=horizon+c['drain_s']
    cohort={k:v for k,v in demand.items() if v>=c['warmup_s']}
    if not cohort:raise ValueError('no vehicles in measurement cohort')
    waiting={k:0.0 for k in cohort};departed=set();arrived=set();insertion={};travel={};start={}
    timing=replace(t,hysteresis=0) if policy=='longest_queue' else t
    controller=SmoothedController(timing,tau=c['smoothing_tau_s']) if policy=='smoothed_hysteresis' else Controller(timing)
    audit=SignalAudit(mapping,t);rng=random.Random(seed+100000);queue_sum=0;queue_max=0;steps=0
    cmd=[binary('sumo'),'--net-file',str(out/'junction.net.xml'),'--route-files',str(folder/'routes.rou.xml'),
         '--additional-files',str(out/'programmes.add.xml'),'--seed',str(seed),'--step-length','1',
         '--time-to-teleport','-1','--no-step-log','true','--duration-log.disable','true',
         '--tripinfo-output',str(folder/'tripinfo.xml'),'--tripinfo-output.write-unfinished','true',
         '--error-log',str(folder/'sumo.log')]
    if trajectories:
        cmd += ['--fcd-output',str(folder/'trajectories.xml')]
    traci.start(cmd,label='experiment',stdout=subprocess.DEVNULL,numRetries=10)
    conn=traci.getConnection('experiment');version=conn.getVersion();log=[]
    try:
        conn.trafficlight.setProgram('J',policy if policy in ('webster','actuated') else 'external')
        conn.trafficlight.setPhase('J',0)
        while conn.simulation.getTime()<cap:
            now=conn.simulation.getTime()
            queues={a:conn.edge.getLastStepHaltingNumber('in'+a) for a in sorted(ARMS)}
            reason='native_'+policy
            if policy not in ('webster','actuated'):
                observed={a:max(0,n+rng.randint(-noise,noise)) for a,n in queues.items()}
                decision=controller.tick(now,dict(timestamp_s=now,queues=observed))
                group=controller.group
                phase=(0 if group=='NS' else 3)+{'GREEN':0,'YELLOW':1,'ALL_RED':2}[decision['stage']]
                if conn.trafficlight.getPhase('J')!=phase:conn.trafficlight.setPhase('J',phase)
                # Extend native phase hold; controller owns each clearance deadline.
                conn.trafficlight.setPhaseDuration('J',100000)
                reason=decision['reason']
            # Native TLS events for time t execute inside simulationStep(t+1).
            # Read the applied signal after the step and label it with t, which
            # also matches the FCD timestep. Reading before the first step adds
            # a spurious second to the first native green in the audit/replay.
            conn.simulationStep()
            signal=conn.trafficlight.getRedYellowGreenState('J');audit.step(now,signal)
            log.append(dict(time_s=now,signals=signal,reason=reason,**queues))
            now=conn.simulation.getTime()
            for vid in conn.simulation.getDepartedIDList():
                departed.add(vid)
                if vid in cohort:insertion[vid]=max(0,now-1-demand[vid]);start[vid]=now-1
            for vid in conn.vehicle.getIDList():
                if vid in cohort and conn.vehicle.getSpeed(vid)<.1:waiting[vid]+=1
            for vid in conn.simulation.getArrivedIDList():
                if vid in cohort:arrived.add(vid);travel[vid]=now-start[vid]
            if c['warmup_s']<=now<horizon:
                q=sum(conn.edge.getLastStepHaltingNumber('in'+a) for a in ARMS)
                queue_sum+=q;queue_max=max(queue_max,q);steps+=1
            if now>=horizon and conn.simulation.getMinExpectedNumber()==0:break
        end=conn.simulation.getTime()
    finally:
        conn.close()
    waits=[waiting[k]+insertion.get(k,max(0,end-v)) for k,v in cohort.items()]
    result=dict(policy=policy,seed=seed,cohort_vehicles=len(cohort),arrived=len(arrived),
        unfinished=len(cohort)-len(arrived),not_inserted=len(set(cohort)-departed),
        mean_cohort_wait_s=statistics.mean(waits),mean_completed_travel_s=statistics.mean(travel.values()) if travel else None,
        mean_queue_vehicles=queue_sum/steps if steps else None,max_queue_vehicles=queue_max,
        phase_changes=audit.switches,transition_violations=0,observed_until_s=end,
        waiting_definition='speed < 0.1 m/s counted per 1 s step + origin insertion delay; all cohort vehicles, censored at drain cap',
        sensor_mode='SUMO ideal queues' if not noise else f'SUMO queues with uniform integer error +/-{noise}; not camera CV',
        geometry_evidence=c['geometry_evidence'],demand_evidence=c['demand_evidence'],sumo_version=list(version),
        routes_sha256=sha(folder/'routes.rou.xml'),webster=plan)
    with (folder/'decisions.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(log[0]));w.writeheader();w.writerows(log)
    write_json(folder/'metrics.json',result);return result

def compare(results):
    base={r['seed']:r for r in results if r['policy']=='webster'};summary={}
    for policy in POLICIES:
        runs=[r for r in results if r['policy']==policy]
        differences=[base[r['seed']]['mean_cohort_wait_s']-r['mean_cohort_wait_s'] for r in runs]
        baseline=statistics.mean(base[r['seed']]['mean_cohort_wait_s'] for r in runs)
        percent=100*statistics.mean(differences)/baseline if baseline>0 else None
        rng=random.Random(42);bs=sorted(statistics.mean(rng.choices(differences,k=len(differences))) for _ in range(1000))
        guard=all(r['unfinished']==0 and r['arrived']>=.95*base[r['seed']]['arrived'] and not r['transition_violations'] for r in runs)
        summary[policy]=dict(mean_wait_s=statistics.mean(r['mean_cohort_wait_s'] for r in runs),
            waiting_reduction_pct_vs_webster=percent,paired_wait_s_difference_ci95=[bs[25],bs[974]] if len(runs)>1 else None,
            target_observed=bool(percent is not None and percent>=10 and guard),
            target_established=False,reason='Fixture-level observation only; real geometry, video calibration, held-out demands and larger paired-seed experiment required')
    return summary

def report(path, summary, c):
    cards=''
    maximum=max(r['mean_wait_s'] for r in summary.values()) or 1
    for policy,r in summary.items():
        pct=r['waiting_reduction_pct_vs_webster']
        cards+=f'<tr><td>{html.escape(policy)}</td><td>{r["mean_wait_s"]:.2f} s<div class="bar" style="width:{100*r["mean_wait_s"]/maximum:.2f}%"></div></td><td>{pct:.2f}%</td><td>{"Observed on fixture" if r["target_observed"] else "Not observed"}</td></tr>' if pct is not None else ''
    page='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IIM | SUMO benchmark</title><style>
body{font:16px system-ui;background:#f5f2fa;color:#282033;margin:0}main{max-width:1000px;margin:60px auto;padding:32px}h1{font-size:42px;letter-spacing:-1.5px}small{color:#715494}section{background:white;padding:28px;border:1px solid #e4dcec;border-radius:20px;margin:24px 0}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:18px 12px;border-bottom:1px solid #eee}td:nth-child(2){width:32%}.bar{background:#9b7bc0;height:8px;border-radius:8px;margin-top:10px}.label{color:#624592;font-weight:600}p{line-height:1.7}a{color:#624592}</style><main><small>INTELLIGENT INTERSECTION MANAGEMENT / IIM-18 + IIM-19</small><h1>From queues to measured decisions.</h1><p class="label">SUMO / TraCI benchmark - research prototype</p><section><h2>Four policies, identical demand</h2><table><thead><tr><th>Policy</th><th>Mean cohort waiting</th><th>Reduction vs Webster</th><th>10% target</th></tr></thead><tbody>'''+cards+'''</tbody></table></section><section><h2>What these results establish</h2><p>'''+html.escape('Geometry: '+c['geometry_evidence']+'. Demand: '+c['demand_evidence']+'. '+c['geometry_source']+'. '+c['demand_source'])+'''</p><p>Waiting includes origin insertion delay and stopped time for every measurement-cohort vehicle, including unfinished vehicles at the drain cap. Paired differences and uncertainty are in comparison.json; unfinished counts and phase-change counts are in each metrics.json.</p><p>The 10% diploma target is not established by this fixture. These runs use simulator queues, not computer vision. The Webster plan uses the supplied demand for descriptive replay; it has not been tuned on separate development data.</p><a href="comparison.json">Comparison and confidence intervals</a> · <a href="manifest.json">Run manifest and input hashes</a></section></main></html>'''
    path.write_text(page)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=Path('simulation/demo.json'))
    p.add_argument('--counts',type=Path,default=Path('simulation/demo_counts.csv'))
    p.add_argument('--out',type=Path,default=Path('artifacts/sumo-demo'))
    p.add_argument('--seeds',nargs='+',type=int,default=[1,2,3]);p.add_argument('--queue-noise',type=int,default=0)
    a=p.parse_args()
    try:
        if a.queue_noise<0 or len(set(a.seeds))!=len(a.seeds) or any(s<0 for s in a.seeds):raise ValueError('nonnegative noise and distinct nonnegative seeds required')
        c,rows,t=load_inputs(a.config,a.counts)
        try:
            with socket.socket() as probe:probe.bind(('127.0.0.1',0))
        except OSError as exc:
            raise RuntimeError('TraCI needs a local TCP port; allow local networking for this command') from exc
        if a.out.exists():raise ValueError('output exists; choose a new directory to preserve evidence')
        a.out.mkdir(parents=True)
        mapping=build_network(c,a.out);plan=webster_plan(rows,c)
        programmes(mapping,plan,t,a.out/'programmes.add.xml')
        write_json(a.out/'input-config.json',c);shutil.copyfile(a.counts,a.out/'input-counts.csv')
        revision=subprocess.run(['git','rev-parse','HEAD'],text=True,capture_output=True).stdout.strip()
        dirty=subprocess.run(['git','status','--porcelain'],text=True,capture_output=True).stdout.strip()
        write_json(a.out/'manifest.json',dict(config_sha256=sha(a.config),counts_sha256=sha(a.counts),
            network_sha256=sha(a.out/'junction.net.xml'),source_commit=revision,working_tree_dirty=bool(dirty),
            source_hashes={f:sha(Path(__file__).parent/f) for f in ('controller.py','sumo_experiment.py')},
            seeds=a.seeds,queue_noise=a.queue_noise,config=c,webster=plan,movement_scope='one lane per arm, through only; no turns or pedestrians'))
        result=[]
        for seed in a.seeds:
            for policy in POLICIES:
                r=run(c,rows,t,plan,mapping,a.out,seed,policy,a.queue_noise);result.append(r)
                print(f"{policy} seed={seed}: waiting={r['mean_cohort_wait_s']:.2f}s unfinished={r['unfinished']}")
        summary=compare(result)
        write_json(a.out/'comparison.json',summary)
        report(a.out/'report.html',summary,c)
        print('Evidence:',a.out.resolve())
    except (ValueError,OSError,RuntimeError,ImportError) as exc:p.error(str(exc))

if __name__=='__main__':main()
