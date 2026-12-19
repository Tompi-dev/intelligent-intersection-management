"""Create an offline animated replay using actual SUMO FCD vehicle positions."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
from src.sumo_experiment import (POLICIES, load_inputs, build_network, programmes,
                                 webster_plan, run, write_json, sha)

ROOT=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=Path('artifacts/meeting-ready'))
    parser.add_argument('--config',type=Path,default=ROOT/'simulation/demo.json')
    parser.add_argument('--counts',type=Path,default=ROOT/'simulation/demo_counts.csv')
    args=parser.parse_args()
    if args.out.exists():parser.error('Output exists. Open its replay.html or choose a new --out directory.')
    args.out.mkdir(parents=True)
    c,rows,t=load_inputs(args.config,args.counts)
    mapping=build_network(c,args.out);plan=webster_plan(rows,c)
    programmes(mapping,plan,t,args.out/'programmes.add.xml')
    net=ET.parse(args.out/'junction.net.xml').getroot()
    roads=[[[float(v) for v in point.split(',')] for point in lane.get('shape').split()]
           for edge in net.findall('edge') if not edge.get('function') for lane in edge.findall('lane')]
    centre=next(e for e in net.findall('junction') if e.get('id')=='J')
    data=dict(roads=roads,centre=[float(centre.get('x')),float(centre.get('y'))],mapping=mapping,runs={},
        provenance=dict(geometry=c['geometry_source'],demand=c['demand_source']))
    for policy in POLICIES:
        metrics=run(c,rows,t,plan,mapping,args.out,1,policy,0,trajectories=True)
        folder=args.out/'seed-1'/policy
        with (folder/'decisions.csv').open() as f:
            decisions={int(float(row['time_s'])):row for row in csv.DictReader(f)}
        frames=[]
        for ts in ET.parse(folder/'trajectories.xml').getroot().findall('timestep'):
            time=int(float(ts.get('time')))
            d=decisions[time]
            vehicles=[[round(float(v.get(k)),2) for k in ('x','y','angle','speed')] for v in ts.findall('vehicle')]
            frames.append([time,d['signals'],d['reason'],[int(d[a]) for a in 'NSEW'],vehicles])
        if not frames or not any(frame[4] for frame in frames):raise RuntimeError('No SUMO trajectories recorded')
        data['runs'][policy]=dict(metrics=metrics,frames=frames)
        print(f'{policy}: {len(frames)} recorded frames; wait {metrics["mean_cohort_wait_s"]:.2f}s')
    template=(ROOT/'simulation/replay-template.html').read_text()
    payload=json.dumps(data,separators=(',',':')).replace('<','\\u003c')
    (args.out/'replay.html').write_text(template.replace('__SUMO_DATA__',payload))
    commit=subprocess.run(['git','rev-parse','HEAD'],capture_output=True,text=True).stdout.strip()
    dirty=subprocess.run(['git','status','--porcelain'],capture_output=True,text=True).stdout.strip()
    write_json(args.out/'replay-manifest.json',dict(source_commit=commit,
        working_tree_dirty=bool(dirty),
        simulation_source_sha256=sha(ROOT/'src/sumo_experiment.py'),controller_source_sha256=sha(ROOT/'src/controller.py'),
        replay_sha256=sha(args.out/'replay.html'),
        template_sha256=sha(ROOT/'simulation/replay-template.html'),generator_sha256=sha(__file__),
        config_sha256=sha(args.config),counts_sha256=sha(args.counts),
        seed=1,position_source='SUMO FCD trajectories.xml',signal_source='TraCI applied-signal decisions.csv',
        geometry=c['geometry_evidence'],demand=c['demand_evidence'],note='recorded replay, not live camera or roadside actuation'))
    print('OPEN:',(args.out/'replay.html').resolve())

if __name__=='__main__':main()
