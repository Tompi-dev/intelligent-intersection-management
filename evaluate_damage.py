"""Compare old/new YOLO weights on the same locked split and fixed corruptions."""
import argparse
import hashlib
import json
from pathlib import Path
from src.damage_evaluation import collect_predictions, select_threshold, summarize
from src.vision import write_json
from train_damage import validate_dataset


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,required=True)
    p.add_argument('--experiment',type=Path,required=True)
    p.add_argument('--baseline',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--device',default='cpu')
    p.add_argument('--baseline-only',action='store_true')
    p.add_argument('--resume',action='store_true')
    a=p.parse_args()
    if a.out.exists() and not a.resume:p.error('Use a fresh evaluation directory or --resume')
    if not a.baseline_only and not (a.experiment/'model.json').is_file():p.error('Wait until candidate training is complete')
    names,provenance,counts=validate_dataset(a.data)
    import torch
    torch.set_num_threads(4)
    from ultralytics import YOLO
    a.out.mkdir(parents=True,exist_ok=a.resume)
    config=dict(data_sha256=hashlib.sha256((a.data/'provenance.json').read_bytes()).hexdigest(),
        evaluator_sha256=hashlib.sha256(Path(__file__).read_bytes()+(Path(__file__).parent/'src/damage_evaluation.py').read_bytes()).hexdigest())
    config_path=a.out/'evaluation-config.json'
    if config_path.exists() and json.loads(config_path.read_text())!=config:raise ValueError('Evaluation configuration changed; use a new directory')
    write_json(config_path,config)
    reports=json.loads((a.out/'comparison.json').read_text()) if (a.out/'comparison.json').is_file() else {}
    pairs=[('baseline',a.baseline)] if a.baseline_only else [('baseline',a.baseline),('candidate',a.experiment/'weights/best.pt')]
    for label,weights in pairs:
        digest=hashlib.sha256(weights.read_bytes()).hexdigest()
        if label in reports:
            if reports[label]['weights_sha256']!=digest:raise ValueError('Cached evaluation uses different model weights')
            continue
        model=YOLO(str(weights))
        if model.task!='detect' or list(model.names.values())!=names:raise ValueError('Class schema mismatch')
        val=collect_predictions(model,a.data,names,'val',a.device)
        calibration=select_threshold(val)
        write_json(a.out/(label+'-validation-predictions.json'),val)
        write_json(a.out/(label+'-calibration.json'),calibration)
        # The operating threshold is fixed before any test inference.
        result=model.val(data=str((a.data/'data.yaml').resolve()),split='test',device=a.device,
            imgsz=640,batch=8,workers=0,plots=False,project=str(a.out.resolve()),name=label+'-test-ap')
        ap=dict(map50=float(result.box.map50),map50_95=float(result.box.map),precision=float(result.box.mp),
            recall=float(result.box.mr),test_images=counts['test'],
            scope='Image-grouped HITL test; no verified independent vehicle/camera cohort',
            per_class={names[int(cls)]:dict(map50=float(result.box.all_ap[i,0]),map50_95=float(result.box.all_ap[i].mean()))
                for i,cls in enumerate(result.box.ap_class_index)})
        robustness={}
        for condition in ('clear','blur','dark'):
            rows=collect_predictions(model,a.data,names,'test',a.device,condition)
            write_json(a.out/(label+'-test-'+condition+'-predictions.json'),rows)
            robustness[condition]={str(gate):summarize(rows,calibration['threshold'],gate) for gate in (False,True)}
        reports[label]=dict(weights_sha256=hashlib.sha256(weights.read_bytes()).hexdigest(),ap=ap,
            calibration=calibration,robustness=robustness)
        write_json(a.out/'comparison.json',reports)
    if a.baseline_only:
        print('Baseline evaluated; candidate test remains untouched',flush=True)
        return
    metadata=json.loads((a.experiment/'model.json').read_text())
    metadata.update(held_out_evaluation=reports['candidate']['ap'],calibration=reports['candidate']['calibration'],
        confidence_threshold=reports['candidate']['calibration']['threshold'],
        operating_point_test=reports['candidate']['robustness']['clear']['True'],
        evaluation_path=str(a.out.resolve()),inference_imgsz=640,
        quality_policy=dict(minimum_side=256,minimum_blur_score=20,minimum_mean_luma=15,minimum_box_side=24))
    # Preserve training evidence; emit an evaluated manifest separately.
    write_json(a.out/'candidate-model.json',metadata)
    print(json.dumps({k:dict(map50=v['ap']['map50'],threshold=v['calibration']['threshold'],
        operating_f1=v['robustness']['clear']['True']['f1']) for k,v in reports.items()},indent=2),flush=True)


if __name__=='__main__':main()
