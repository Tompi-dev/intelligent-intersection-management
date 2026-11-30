"""Explain recorded camera measurements using the actual Python H2 state."""
from collections import Counter
from dataclasses import asdict
import math
from .controller import SmoothedController
from .vision import inside

ARMS=('N','S','E','W')


def build_traffic_analysis(result):
    frames=result['frames'];profile=result['profile'];duration=result['duration_s']
    total=Counter(e['arm'] for e in result['events'])
    observed=set(profile['observed_arms'])
    complete={a:a in observed and all(f['queues'][a] is not None for f in frames) for a in ARMS}
    summary={a:dict(passages=total[a] if a in observed else None,
        share_pct=100*total[a]/len(result['events']) if a in observed and result['events'] else None,
        rate_veh_min=total[a]*60/duration if complete[a] and duration>0 else None,
        coverage_complete=complete[a]) for a in ARMS}
    controller=SmoothedController();rows=[];counts=Counter();events=sorted(result['events'],key=lambda e:e['time_s']);event_index=0
    for frame in frames:
        now=frame['time_s'];queues=frame['queues']
        while event_index<len(events) and events[event_index]['time_s']<=now:
            counts[events[event_index]['arm']]+=1;event_index+=1
        detected={a:0 if queues[a] is not None else None for a in ARMS};outside=0
        for d in frame['detections']:
            anchor=d.get('reference_anchor')
            if anchor is None:
                box=d['box'];anchor=[(box[0]+box[2])/2,(box[1]+box[3])/2 if profile.get('anchor')=='centre' else box[3]]
            matches={z['arm'] for z in profile['zones'] if inside(anchor,z['polygon'])
                     and (not d.get('approach') or d['approach']==z['arm'])}
            if len(matches)==1 and detected[next(iter(matches))] is not None:
                detected[next(iter(matches))]+=1
            else:outside+=1
        before_stage=controller.stage;before_group=controller.group
        elapsed_before=now-controller.stage_since
        previous=controller.filtered;previous_time=controller.filtered_at
        known=all(queues[a] is not None for a in ARMS)
        decision=controller.tick(now,dict(timestamp_s=now,queues=queues) if known else None)
        if decision!=frame['decision']:
            raise ValueError('Recorded decision differs from current Python controller; calculations cannot be verified')
        raw_ns=queues['N']+queues['S'] if queues['N'] is not None and queues['S'] is not None else None
        raw_ew=queues['E']+queues['W'] if queues['E'] is not None and queues['W'] is not None else None
        dt=now-previous_time if previous_time is not None and known else None
        reset=known and (dt is None or dt>controller.timing.stale_after)
        alpha=(1 if reset else -math.expm1(-dt/controller.tau)) if known else None
        filtered=list(controller.filtered) if known else None
        current=(filtered[0] if before_group=='NS' else filtered[1]) if filtered else None
        opposing=(filtered[1] if before_group=='NS' else filtered[0]) if filtered else None
        queue_test=opposing>current+controller.timing.hysteresis if known else None
        rows.append(dict(time_s=now,detected_in_roi=detected,outside_rois=outside,queues=queues,
            passages_so_far={a:counts[a] if a in observed else None for a in ARMS},
            raw_ns=raw_ns,raw_ew=raw_ew,previous_filtered=list(previous) if previous is not None and known else None,
            dt_s=dt,alpha=alpha,reset=reset,filtered=filtered,tau_s=controller.tau,
            stage_before=before_stage,group_before=before_group,elapsed_before_s=elapsed_before,
            minimum_green_met=elapsed_before>=controller.timing.min_green if before_stage=='GREEN' else None,
            current_filtered=current,opposing_filtered=opposing,queue_threshold_exceeded=queue_test,
            decision=decision))
    return dict(duration_s=duration,summary=summary,frames=rows,timing=asdict(controller.timing),
        tau_s=controller.tau,verified_against_recorded_decisions=True,
        semantics=result['manifest'].get('count_semantics','Count-line passage estimates'),
        orientation_note=profile['orientation_note'])
