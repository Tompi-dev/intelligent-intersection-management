"""Paired, image-group bootstrap for the fixed operating-point F1 difference."""
import argparse
from collections import Counter
import json
from pathlib import Path
from src.damage_evaluation import match, summarize, rates
from src.vision import write_json


def paired_interval(baseline, candidate, thresholds, groups, repetitions=2000, seed=42):
    import numpy as np
    left={r['image']:r for r in baseline};right={r['image']:r for r in candidate}
    if not left or set(left)!=set(right):raise ValueError('Same nonempty image cohort required')
    if not 100<=repetitions<=10000:raise ValueError('Use 100..10000 bootstrap repetitions')
    grouped={}
    totals=[Counter(),Counter()]
    for name in sorted(left):
        if left[name]['truth']!=right[name]['truth']:raise ValueError('Ground truth differs between models')
        pair=[]
        for index,row in enumerate((left[name],right[name])):
            eligible=[p for p in row['predictions'] if min((p['box'][2]-p['box'][0])*row['width'],
                (p['box'][3]-p['box'][1])*row['height'])>=24] if row['quality']['assessable'] else []
            counts,_=match(eligible,row['truth'],thresholds[index])
            totals[index].update(counts)
            pair.append([counts[k] for k in ('tp','fp','fn')])
        grouped.setdefault(groups[name],np.zeros((2,3),dtype=int))[:] += np.asarray(pair)
    for index,rows in enumerate((baseline,candidate)):
        expected=summarize(rows,thresholds[index])
        if any(expected[k]!=totals[index][k] for k in ('tp','fp','fn')):raise ValueError('Operating point mismatch')
    values=np.asarray(list(grouped.values()))
    rng=np.random.default_rng(seed)
    samples=values[rng.integers(0,len(values),(repetitions,len(values)))].sum(axis=1)
    tp,fp,fn=samples[:,:,0],samples[:,:,1],samples[:,:,2]
    score=np.divide(2*tp,2*tp+fp+fn,out=np.zeros_like(tp,dtype=float),where=(2*tp+fp+fn)>0)
    differences=score[:,1]-score[:,0]
    lower,upper=np.percentile(differences,[2.5,97.5])
    return dict(baseline=rates(totals[0]),candidate=rates(totals[1]),
        f1_difference=rates(totals[1])['f1']-rates(totals[0])['f1'],ci95=[float(lower),float(upper)],
        images=len(left),image_groups=len(values),repetitions=repetitions,seed=seed,
        unit='Image dHash groups, not verified vehicle identities',
        limitation='Descriptive paired bootstrap within this dataset; no new-camera or population guarantee')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--evaluation',type=Path,required=True);p.add_argument('--data',type=Path,required=True);a=p.parse_args()
    reports=json.loads((a.evaluation/'comparison.json').read_text())
    provenance=json.loads((a.data/'provenance.json').read_text())
    groups={i['id']+'.jpg':i['near_duplicate_group'] for i in provenance['images'] if i['split']=='test'}
    baseline=json.loads((a.evaluation/'baseline-test-clear-predictions.json').read_text())
    candidate=json.loads((a.evaluation/'candidate-test-clear-predictions.json').read_text())
    output=a.evaluation/'paired-f1-ci.json'
    if output.exists():p.error('Bootstrap output already exists; preserve the experiment')
    result=paired_interval(baseline,candidate,[reports[k]['calibration']['threshold'] for k in ('baseline','candidate')],groups)
    write_json(output,result);print(json.dumps(result,indent=2))
