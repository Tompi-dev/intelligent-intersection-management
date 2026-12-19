"""Video event → interval/movement demand bridge.

Adapted from aggregate.py and to_routesampler.py, Alexander Ryzhanskiy (2026),
MIT; exact source and license in third_party/video_to_sumo_rl/. Replaced fixed
camera/FPS assumptions with result timestamps and explicit movement assumptions.
"""
import csv
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
import xml.etree.ElementTree as ET
from src.sumo_experiment import OPPOSITE, xml
from src.vision import ARMS, write_json


def export_demand(result, out, allow_partial=False):
    out=Path(out)
    observed=set(result['profile']['observed_arms'])
    missing=set(ARMS)-observed
    if not result['profile']['gates'] or not observed:
        raise ValueError('Directional counting lines are required; detection-only output is not traffic demand')
    missing.update(result['manifest'].get('incomplete_coverage_arms', []))
    if missing and not allow_partial:
        raise ValueError('Missing camera coverage: '+','.join(sorted(missing))+'. Explicit zero-demand assumption required')
    duration=float(result['duration_s'])
    if not math.isfinite(duration) or duration<=0:
        raise ValueError('Invalid observation duration')
    events=[];seen=set()
    for event in result['events']:
        t=float(event['time_s']);arm=event['arm']
        if arm not in observed or not math.isfinite(t) or not 0<=t<duration:
            raise ValueError('Event is outside calibrated coverage or video interval')
        key=(event.get('track_id'),event.get('gate'))
        if key in seen:raise ValueError('Duplicate track/gate passage in input')
        seen.add(key)
        events.append(dict(time_s=t,arm=arm,vehicle_class=event.get('vehicle_class','car'),track_id=event.get('track_id')))
    if not events:raise ValueError('No crossings measured. Check line direction/placement and process a longer clip.')
    events.sort(key=lambda e:(e['time_s'],e['arm'],str(e['track_id'])))
    out.mkdir(parents=True,exist_ok=True)
    interval=float(result['profile'].get('bin_s',10))
    if not math.isfinite(interval) or interval<=0:raise ValueError('Invalid aggregation interval')
    # Upstream grouping keys preserved: interval, entry, movement, exit, class.
    matrix=Counter((math.floor(e['time_s']/interval)*interval,e['arm'],'assumed_through',OPPOSITE[e['arm']],e['vehicle_class']) for e in events)
    with (out/'movement-matrix.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['interval_start','interval_end','entry','movement','exit','cls','count'])
        for (start,arm,movement,exit_arm,cls),n in sorted(matrix.items()):w.writerow([start,min(duration,start+interval),arm,movement,exit_arm,cls,n])
    relations=ET.Element('data')
    for start in sorted({key[0] for key in matrix}):
        iv=ET.SubElement(relations,'interval',id='i'+str(start),begin=str(start),end=str(min(duration,start+interval)))
        for arm in ARMS:
            n=sum(value for key,value in matrix.items() if key[0]==start and key[1]==arm)
            if n:ET.SubElement(iv,'edgeRelation',attrib={'from':'in'+arm,'to':'out'+OPPOSITE[arm],'count':str(n)})
    xml(out/'edge-counts.xml',relations)
    root=ET.Element('routes')
    types={'car':('5','2.5'),'motorcycle':('2.5','1'),'bus':('12','2.5'),'truck':('10','2.5'),
           'small vehicle':('5','2.5'),'large vehicle':('10','2.5')}
    for index,(cls,(length,gap)) in enumerate(types.items()):
        ET.SubElement(root,'vType',id='type'+str(index),length=length,minGap=gap,accel='2.6',decel='4.5',sigma='.5')
    type_ids={cls:'type'+str(i) for i,cls in enumerate(types)}
    for i,e in enumerate(events):
        v=ET.SubElement(root,'vehicle',id='cv'+str(i),type=type_ids.get(e['vehicle_class'],'type0'),
            depart=f"{e['time_s']:.6f}",departLane='0',departSpeed='max')
        ET.SubElement(v,'route',edges='in'+e['arm']+' out'+OPPOSITE[e['arm']])
    xml(out/'video-routes.rou.xml',root)
    with (out/'counts.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['start_s','end_s','arm','count','source'])
        start=0.
        while start<duration:
            end=min(duration,start+interval)
            for arm in ARMS:w.writerow([start,end,arm,sum(e['arm']==arm and start<=e['time_s']<end for e in events),'YOLO11 finite-line events; unvalidated video estimates'])
            start=end
    # GEH is export fidelity only; it is NOT agreement with independently counted field truth.
    departures=Counter(v.find('route').get('edges').split()[0][2:] for v in root.findall('vehicle'))
    observed_counts=Counter(e['arm'] for e in events)
    fidelity={a:dict(video_count=observed_counts[a],route_count=departures[a],
        geh=math.sqrt(2*(observed_counts[a]-departures[a])**2/(observed_counts[a]+departures[a])) if observed_counts[a]+departures[a] else 0) for a in ARMS}
    report=dict(total_video_events=len(events),total_routes=len(root.findall('vehicle')),duration_s=duration,
        counts_match=observed_counts==departures,by_arm=fidelity,unknown_assumed_zero=sorted(missing),
        assumptions=['Synthetic through-only geometry; NOT the filmed intersection',
        'Each crossing is an arrival; all vehicles continue straight (turns not measured)',
        'Original event departure timestamps retained; simulation starts empty',
        'GEH here checks serialization fidelity, NOT CV accuracy or field calibration',
        'Aerial small/large class lengths are assumed, not measured'],
        route_sha256=hashlib.sha256((out/'video-routes.rou.xml').read_bytes()).hexdigest(),
        source_video_sha256=result['manifest']['video_sha256'],
        upstream='video-to-sumo-rl MIT; see third_party/video_to_sumo_rl/PROVENANCE.json')
    write_json(out/'demand-validation.json',report)
    return report
