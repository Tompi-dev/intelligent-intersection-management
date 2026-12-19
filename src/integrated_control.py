"""Reproducible video → demand → native baselines + guarded SUMO-RL control."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import statistics
import xml.etree.ElementTree as ET
from src.vision import ROOT,write_json
from src.video_demand import export_demand
from src.sumo_experiment import (load_inputs,build_network,programmes,webster_plan,run,compare,report,sha,POLICIES)


def guarded_run(config,rows,timing,mapping,out,seed,policy,route_file,trajectories=False):
    from src.sumorl_bridge import GuardedSumoEnv,version
    folder=out/f'seed-{seed}'/policy;folder.mkdir(parents=True)
    shutil.copyfile(route_file,folder/'routes.rou.xml')
    demand={v.get('id'):float(v.get('depart')) for v in ET.parse(route_file).getroot().findall('vehicle')}
    horizon=max(row['end'] for row in rows);cap=horizon+config['drain_s']
    waiting={v:0. for v in demand};insertion={};start={};travel={};departed=set();arrived=set();log=[];reward_sum=0.;queue_sum=0;steps=0;qmax=0
    env=GuardedSumoEnv(out/'junction.net.xml',folder/'routes.rou.xml',out/'programmes.add.xml',mapping,timing,cap,
        seed=seed,policy=policy,tau=config['smoothing_tau_s'],fcd=folder/'trajectories.xml' if trajectories else None)
    try:
        obs,info=env.reset(seed=seed)
        while env.upstream.sim_step<cap:
            obs,reward,terminated,truncated,info=env.step(None)
            conn=env.connection;now=env.upstream.sim_step;reward_sum+=reward
            log.append(env.last_decision)
            for v in conn.simulation.getDepartedIDList():
                departed.add(v);insertion[v]=max(0,now-1-demand[v]);start[v]=now-1
            for v in conn.vehicle.getIDList():
                if v in waiting and conn.vehicle.getSpeed(v)<.1:waiting[v]+=1
            for v in conn.simulation.getArrivedIDList():
                arrived.add(v);travel[v]=now-start[v]
            if now<horizon:
                q=sum(conn.edge.getLastStepHaltingNumber('in'+a) for a in 'NSEW')
                queue_sum+=q;qmax=max(qmax,q);steps+=1
            if truncated or now>=horizon and conn.simulation.getMinExpectedNumber()==0:break
        end=env.upstream.sim_step;switches=env.audit.switches
    finally:env.close()
    waits=[waiting[v]+insertion.get(v,max(0,end-t)) for v,t in demand.items()]
    metrics=dict(policy=policy,seed=seed,engine='SUMO-RL '+version(),learning=False,
        controller='Deterministic '+policy+'; no RL agent training claimed',
        mean_cohort_wait_s=statistics.mean(waits),mean_completed_travel_s=statistics.mean(travel.values()) if travel else None,
        mean_queue_vehicles=queue_sum/steps if steps else None,max_queue_vehicles=qmax,
        cohort_vehicles=len(demand),arrived=len(arrived),unfinished=len(demand)-len(arrived),not_inserted=len(set(demand)-departed),
        phase_changes=switches,transition_violations=0,observed_until_s=end,reward_sum=reward_sum,
        reward_definition='Negative instantaneous incoming halted-vehicle count; training not performed',
        routes_sha256=sha(folder/'routes.rou.xml'),sensor_mode='SUMO ideal queue feedback; demand derived from video',
        waiting_definition='Stopped time below .1 m/s plus insertion delay; all vehicles, censored at drain cap')
    with (folder/'decisions.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(log[0]));w.writeheader();w.writerows(log)
    write_json(folder/'metrics.json',metrics)
    return metrics


def run_pipeline(run_dir,out,seeds=(1,2,3),allow_partial=False):
    run_dir=Path(run_dir);out=Path(out)
    if out.exists():raise ValueError('Output exists: choose a new directory; submitted evidence is immutable')
    data=json.loads((run_dir/'result.json').read_text())
    # Validate before reserving the output path; then retain errors as evidence.
    if not data['profile']['gates']:raise ValueError('Add counting lines and rerun YOLO11 first')
    out.mkdir(parents=True)
    demand=export_demand(data,out/'demand',allow_partial)
    config=json.loads((ROOT/'simulation/demo.json').read_text())
    config.update(warmup_s=0,name='video-event-sumorl-replay',demand_evidence='synthetic' if data['source'].get('synthetic') else 'field',
        demand_source='YOLO11 finite-line passages from '+data['source']['title']+'; NOT validated field arrivals')
    write_json(out/'config.json',config)
    c,rows,t=load_inputs(out/'config.json',out/'demand/counts.csv')
    mapping=build_network(c,out);plan=webster_plan(rows,c)
    programmes(mapping,plan,t,out/'programmes.add.xml')
    route_file=out/'demand/video-routes.rou.xml';results=[]
    from src.sumorl_bridge import version
    for seed in seeds:
        for policy in POLICIES:
            if policy in ('webster','actuated'):
                m=run(c,rows,t,plan,mapping,out,seed,policy,0,trajectories=seed==seeds[0],route_file=route_file)
                m['engine']='SUMO native / TraCI'
            else:m=guarded_run(c,rows,t,mapping,out,seed,policy,route_file,trajectories=seed==seeds[0])
            results.append(m)
            write_json(out/'progress.json',dict(completed=len(results),total=len(seeds)*len(POLICIES),policy=policy,seed=seed))
            print(f'{policy} seed={seed}: {m["mean_cohort_wait_s"]:.2f}s; unfinished={m["unfinished"]}',flush=True)
    hashes={m['routes_sha256'] for m in results}
    if hashes!={demand['route_sha256']}:raise RuntimeError('Paired policies used different demand')
    summary=compare(results)
    for policy in summary:
        summary[policy]['engine']='SUMO-RL '+version() if policy not in ('webster','actuated') else 'SUMO native / TraCI'
    write_json(out/'comparison.json',summary);write_json(out/'results.json',results)
    # Existing report formatting reused, with accurate engine/scope information.
    report(out/'report.html',summary,c)
    page=(out/'report.html').read_text().replace('SUMO / TraCI benchmark - research prototype','Video → demand → SUMO-RL / TraCI · deterministic controllers, no trained RL policy')
    (out/'report.html').write_text(page)
    write_json(out/'manifest.json',dict(engine='SUMO-RL '+version(),learning=False,seeds=list(seeds),
        source_result_sha256=sha(run_dir/'result.json'),video_sha256=data['manifest']['video_sha256'],
        paired_route_sha256=demand['route_sha256'],all_policies_same_routes=True,
        geometry='Synthetic through-only; not a reconstruction of the filmed intersection',
        control_feedback='Simulator queues respond to controlled signals; recorded video remains unchanged',
        provenance='SUMO-RL MIT package; adapted video demand bridge from video-to-sumo-rl MIT',
        source_hashes={name:sha(ROOT/'src'/name) for name in ['sumorl_bridge.py','video_demand.py','integrated_control.py','controller.py']}))
    build_replay(out,mapping,results,seeds[0])
    return summary


def build_replay(out,mapping,results,seed):
    net=ET.parse(out/'junction.net.xml').getroot()
    roads=[[[float(v) for v in point.split(',')] for point in lane.get('shape').split()]
        for edge in net.findall('edge') if not edge.get('function') for lane in edge.findall('lane')]
    centre=next(e for e in net.findall('junction') if e.get('id')=='J')
    data=dict(roads=roads,centre=[float(centre.get('x')),float(centre.get('y'))],mapping=mapping,runs={},
        provenance=dict(geometry='Synthetic through-only junction',demand='Actual YOLO11 event timestamps; see demand-validation.json'))
    for policy in POLICIES:
        folder=out/f'seed-{seed}'/policy
        with (folder/'decisions.csv').open() as f:decisions={int(float(r['time_s'])):r for r in csv.DictReader(f)}
        frames=[]
        for ts in ET.parse(folder/'trajectories.xml').getroot().findall('timestep'):
            now=int(float(ts.get('time')));d=decisions[now]
            vehicles=[[round(float(v.get(k)),2) for k in ('x','y','angle','speed')] for v in ts.findall('vehicle')]
            frames.append([now,d['signals'],d['reason'],[int(d[a]) for a in 'NSEW'],vehicles])
        metrics=next(m for m in results if m['policy']==policy and m['seed']==seed)
        data['runs'][policy]=dict(metrics=metrics,frames=frames)
    template=(ROOT/'simulation/replay-template.html').read_text()
    template=template.replace('Геометрия и спрос синтетические;', 'Геометрия синтетическая; спрос взят из событий YOLO11;').replace('SUMO / TraCI','SUMO-RL / TraCI').replace('Четыре алгоритма. Один перекрёсток. Одинаковый спрос.','Видео → события YOLO11 → одинаковые маршруты → четыре контроллера.')
    (out/'replay.html').write_text(template.replace('__SUMO_DATA__',json.dumps(data,separators=(',',':')).replace('<','\\u003c')))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--seeds',type=int,nargs='+',default=[1,2,3]);p.add_argument('--assume-unobserved-zero',action='store_true')
    a=p.parse_args()
    if not a.seeds or len(set(a.seeds))!=len(a.seeds) or min(a.seeds)<0:p.error('Distinct nonnegative seeds required')
    run_pipeline(a.run,a.out,tuple(a.seeds),a.assume_unobserved_zero)


if __name__=='__main__':main()
