"""Single-photo inspection with an explicit close-up versus scene scope."""
from collections import Counter
import hashlib
from pathlib import Path
import time
from src.vision import ROOT,sha,write_json


def process_damage_photo(raw,out,filename='vehicle-photo.jpg',scope='closeup'):
    import cv2
    from src.damage_detection import decode_photo,active_model_folder
    from src.damage_video import inspect_vehicle,vehicle_observations,vehicle_tracker,inspection_diagnostics,paint
    from src.damage_severity import severity_manifest
    from src.number_plates import read_plates,match_plate,consensus
    from src.inference_backend import yolo_class,configure_threads,runtime_info
    if scope not in {'closeup','scene'}:raise ValueError('Choose closeup or scene photo scope')
    out=Path(out)
    if not out.resolve().is_relative_to((ROOT/'artifacts').resolve()):raise ValueError('Save photo analyses inside project artifacts')
    out.mkdir(parents=True,exist_ok=True)
    if (out/'damage-video.json').exists():raise ValueError('Use a fresh photo analysis directory')
    started=time.monotonic();configure_threads()
    write_json(out/'status.json',dict(state='processing',progress=.05,message='Decoding and orienting photograph…'))
    frame=decode_photo(raw);h,w=frame.shape[:2]
    for name in ('frame.jpg','poster.jpg'):
        if not cv2.imwrite(str(out/name),frame):raise OSError('Cannot save photograph')
    if scope=='closeup':
        subjects=[dict(xy=[0,0,w,h],id=1,vehicle_class='photo subject',confidence=None)]
    else:
        model=yolo_class()(str(ROOT/'models/yolo11n.pt'))
        rows=vehicle_observations(model,frame,vehicle_tracker(1),0)
        subjects=[dict(row,id=n+1,vehicle_class=model.names[row['cls']],confidence=round(row['score'],4)) for n,row in enumerate(rows[:12])]
    write_json(out/'status.json',dict(state='processing',progress=.2,message='Inspecting photo subjects, damage, severity and number plates…'))
    plates=read_plates(frame);vehicles=[];tracks=[]
    for n,subject in enumerate(subjects):
        car=inspect_vehicle(frame,subject['xy'],subject['id'],subject['vehicle_class'],subject['confidence'],False)
        if car is None:continue
        plate=match_plate(plates,car['box'])
        car['plate']=dict(consensus([dict(plate,time_s=0)] if plate else []),
            observed_in_current_frame=plate is not None,box=plate['box'] if plate else None)
        car['repeat_rule']='Single photograph; no repeated or temporal evidence'
        car['photo_subject']=True
        vehicles.append(car)
        label=car['severity']['label']
        tracks.append(dict(id=car['id'],tracked=False,observations=1,proposal_frames=int(bool(car['findings'])),
            repeated_frames=0,first_s=0,last_s=0,severity=label,
            severity_votes={label:1} if label!='unknown' else {},candidate_damage=bool(car['findings']),
            severity_aggregation='Single-photo model estimate; no temporal verification',plate=consensus([dict(plate,time_s=0)] if plate else [])))
        write_json(out/'status.json',dict(state='processing',progress=.2+.7*(n+1)/max(1,len(subjects)),message=f'Inspected photo subject {n+1}/{len(subjects)}'))
    if not cv2.imwrite(str(out/'annotated.jpg'),paint(frame,vehicles)):raise OSError('Cannot save annotated photo')
    frames=[dict(t=0,vehicles=vehicles,omitted_vehicles=max(0,len(rows)-12) if scope=='scene' else 0)]
    localizer=active_model_folder()/'model.json';severity=severity_manifest()
    result=dict(kind='vehicle_damage_photo',version=3,media_kind='photo',photo_scope=scope,
        source=dict(id='uploaded-photo',title=filename,author='User-provided photograph',page='Photo upload',
            license='User-provided; rights not verified',license_url='',scene='One supplied vehicle close-up; vehicle identity not verified by a detector' if scope=='closeup' else 'Vehicles detected in a photograph; small or hidden damage may be unassessable'),
        width=w,height=h,duration_s=0,processed_fps=1,frames=frames,tracks=tracks,
        diagnostics=inspection_diagnostics(frames),
        summary=dict(unique_tracks=0,subject_records=len(tracks),photo_subjects=len(tracks),candidate_damage_tracks=sum(t['candidate_damage'] for t in tracks),
            severity_counts=dict(Counter(t['severity'] for t in tracks)),elapsed_s=round(time.monotonic()-started,2),frames=1,
            frames_with_proposals=int(any(c['findings'] for c in vehicles))),
        manifest=dict(input_sha256=hashlib.sha256(raw).hexdigest(),image_sha256=sha(out/'frame.jpg'),
            localizer_manifest_sha256=sha(localizer),severity_sha256=severity['sha256'] if severity else None,
            inference_backend=runtime_info(),accuracy_validated_on_video=False,temporal_evidence=False,
            source_hashes={p:sha(ROOT/p) for p in ('src/damage_photo.py','src/damage_video.py','src/damage_detection.py','src/damage_severity.py')}),
        limitations=['Single image: no tracking or temporal consensus','Close-up scope assumes an operator-supplied vehicle image; it does not verify that the image contains a vehicle',
            'Model estimates require review; no findings does not mean intact','Existing damage/severity photo metrics do not validate this full inspection pipeline'],
        affects_signal_control=False,reviewed_by_human=False,labelstudio_review_frames=0)
    write_json(out/'damage-video.json',result)
    write_json(out/'status.json',dict(state='complete',progress=1,message='Photo analysis ready; you can save a visual report without an in-person inspection'))
    return result
