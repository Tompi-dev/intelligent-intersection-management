"""Evidence-preserving, local inspection reports. Never issues a fine.

Model severity is a triage label. Statutory conditions are separate statements
entered by an operator with an inspection basis. No YOLO label becomes a legal
fact, and unreadable video pixels never become a licence plate offence.
"""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import zipfile
from zoneinfo import ZoneInfo
from src.vision import ROOT, write_json, sha

RULES=ROOT/'config/rk_vehicle_rules.json'


def rules():return json.loads(RULES.read_text())


def validate_review(review, rulebook=None):
    r=rulebook or rules()
    if not isinstance(review,dict):raise ValueError('Review must be an object')
    plate=review.get('plate','')
    if not isinstance(plate,str) or len(plate)>32 or (plate and not re.fullmatch(r'[A-Za-zА-Яа-яЁёІіҒғҚқҢңӨөҰұҮүҺһӘә0-9 -]+',plate)):
        raise ValueError('Use at most 32 letters, digits, spaces or hyphens for a plate')
    plate=' '.join(plate.upper().split())
    confirmed=review.get('plate_confirmed',False)
    inspected=review.get('inspection_confirmed',False)
    if not isinstance(confirmed,bool) or not isinstance(inspected,bool):raise ValueError('Confirmation fields must be boolean')
    if confirmed and not plate:raise ValueError('A blank plate cannot be confirmed')
    defects=review.get('defects',[])
    note=review.get('inspection_basis','')
    if not isinstance(defects,list) or len(defects)>len(r['defects']) or any(not isinstance(d,str) or d not in r['defects'] for d in defects):
        raise ValueError('Choose listed technical conditions')
    if len(set(defects))!=len(defects):raise ValueError('Repeated condition')
    if not isinstance(note,str) or len(note)>1500:raise ValueError('Inspection basis must be text up to 1500 characters')
    if defects and (not inspected or not note.strip()):
        raise ValueError('Для технических неисправностей подтвердите очный осмотр и укажите его основание. Если осмотра не было, сохраните обычный отчёт по анализу без технических утверждений.')
    return dict(plate=plate or None,plate_status='operator_confirmed' if confirmed else 'operator_entered_unverified' if plate else 'not_read',
        plate_method='manual_entry' if plate else 'not_available',inspection_confirmed=inspected,
        operator_reported_defects=defects,inspection_basis=note.strip())


def prepare_reviews(reviews, review_mode='visual', selected_ids=None):
    """Visual reports never turn unchecked inspection drafts into technical facts."""
    if review_mode not in {'visual','technical'}:raise ValueError('Choose visual or technical report mode')
    if not isinstance(reviews,dict):raise ValueError('Reviews must map track IDs to review fields')
    prepared={}
    for key,value in reviews.items():
        if selected_ids is not None and key not in selected_ids:continue
        if not isinstance(value,dict):raise ValueError('Review must be an object')
        value=dict(value)
        if review_mode=='visual':
            value.update(defects=[],inspection_confirmed=False,inspection_basis='')
        validate_review(value)
        prepared[key]=value
    return prepared


def recommendation(severity,review,rk_confirmed=False,is_demo=False,rulebook=None):
    r=rulebook or rules()
    if severity not in {'light','medium','severe','unknown'}:raise ValueError('Unknown severity class')
    base={
        'light':('record_only','Записано; автоматическое уведомление о нарушении не сформировано',
            'Визуальная оценка Light: зафиксировать наблюдение. Это не подтверждение исправности и не освобождение от требований ПДД.'),
        'medium':('inspection','Рекомендуется технический осмотр',
            'Визуальная оценка Medium: проверить затронутые детали и определить необходимость ремонта после диагностики.'),
        'severe':('urgent_inspection','Срочный осмотр; оценить безопасную транспортировку',
            'Визуальная оценка Severe: до проверки безопасности рекомендуется воздержаться от дальнейшей поездки и оценить необходимость эвакуации. Решение о ремонте или замене конкретной детали принимает специалист.'),
        'unknown':('manual_review','Недостаточно данных; требуется ручная проверка',
            'У модели нет устойчивой оценки. Нельзя считать автомобиль исправным, повреждённым определённой тяжести или нарушающим ПДД.')}
    code,title,action=base[severity]
    declared=review['operator_reported_defects']
    matches=[dict(code=d,**r['defects'][d]) for d in declared]
    sources=[]
    for item in matches:
        for key in item['sources']:
            if key not in sources:sources.append(key)
    if matches:
        if any(m['motion_prohibited'] for m in matches):
            code='reported_critical_condition'
            title='Оператор заявил условие, при котором ПДД запрещают управление'
            action='Если указанное состояние и условия действительно подтверждены, продолжать управление нельзя; организуйте устранение неисправности и безопасную транспортировку. Низкий визуальный класс не отменяет этот запрет.'
        else:
            code='reported_operation_restriction'
            title='Оператор заявил неисправность из перечня запрета эксплуатации'
            action='Нужна проверка и устранение указанной неисправности. Пункт 11 ПДД касается прочих неисправностей, возникших в пути: если устранение невозможно, допускает следование к стоянке или ремонту с мерами предосторожности. Это не относится к запретам пункта 12(9) и не означает разрешение любой поездки.'
            if 'pdd_other' not in sources:sources.append('pdd_other')
    jurisdiction='demo_reference_only' if is_demo else 'rk_confirmed_by_operator' if rk_confirmed else 'not_confirmed'
    legal_note='Автоматическое взыскание не назначено. Состав правонарушения, применимость нормы и доказательства устанавливает уполномоченное лицо; модель и ввод оператора этого не заменяют.'
    if is_demo:legal_note='Зарубежный публичный демонстрационный ролик: нормы РК приведены справочно, их фактическая применимость к автомобилю не установлена. '+legal_note
    elif not rk_confirmed:legal_note='Место записи в РК не подтверждено: нормы РК приведены условно. '+legal_note
    return dict(code=code,title=title,action=action,jurisdiction=jurisdiction,
        legal_matches=matches,sources=[dict(id=k,**r['sources'][k]) for k in sources],
        legal_note=legal_note,fine_issued=False,legal_violation_established=False,
        replacement_ordered=False,operator_statements_independently_verified=False)


def vehicle_record(result,track,review,rk_confirmed,report_id):
    book=rules();review=validate_review(review,book)
    automatic=track.get('plate',{})
    if automatic.get('text') and (not review['plate'] or review['plate']==automatic['text']):
        review['plate']=automatic['text']
        review['plate_method']='fast_alpr'
        review['plate_status']='operator_confirmed' if review['plate_status']=='operator_confirmed' else 'automatic_unverified'
        review['plate_confidence']=automatic.get('confidence')
    observations=[];types={}
    for frame in result['frames']:
        for car in frame['vehicles']:
            if car['id']!=track['id']:continue
            observations.append((frame['t'],car))
            seen=set()
            for finding in car['findings']:
                row=types.setdefault(finding['label'],dict(label=finding['label'],max_score=0.,frames=0))
                row['max_score']=max(row['max_score'],finding['confidence']);seen.add(finding['label'])
            for label in seen:types[label]['frames']+=1
    if not observations:raise ValueError('Track has no recorded observations')
    midpoint=(observations[0][0]+observations[-1][0])/2
    t,car=min(observations,key=lambda observation:abs(observation[0]-midpoint))
    demo=result['source'].get('id') in book['demo_source_ids']
    decision=recommendation(track['severity'],review,rk_confirmed,demo,book)
    return dict(report_id=report_id,track_id=track['id'],track_confirmed=track.get('tracked',True),severity=track['severity'],media_kind=result.get('media_kind','video'),
        temporal_evidence=result.get('media_kind')!='photo' and track.get('tracked',True),
        severity_votes=track['severity_votes'],candidate_damage=track['candidate_damage'],
        observed_from_s=track['first_s'],observed_to_s=track['last_s'],observations=track['observations'],
        proposal_frames=track['proposal_frames'],types=list(types.values()),representative_time_s=t,
        representative_vehicle=car,representative_frame_rule='Nearest recorded observation to the temporal midpoint of this track',
        review=review,plate_ocr=automatic,decision=decision,source=result['source'],
        model_manifest=result['manifest'],law_reviewed_at=book['reviewed_at'],law_rules_sha256=sha(RULES),
        law_sources=book['sources'],generated_at=datetime.now(ZoneInfo('Asia/Almaty')).isoformat(timespec='seconds'),
        is_demo=demo,affects_signal_control=False,
        scope='Предварительный визуальный отчёт для проверки человеком; не постановление, не экспертиза и не страховая оценка')


def evidence_frame(run_folder,result,time_s):
    if result.get('media_kind')=='photo':
        import cv2
        frame=cv2.imread(str(Path(run_folder)/'frame.jpg'))
        if frame is None:raise ValueError('The original photo is missing')
        return frame
    from src.damage_detection import read_video_frame
    return read_video_frame(Path(run_folder)/'video.mp4',time_s)


def make_report_bundle(run_folder,out,mode='candidates',track_id=None,reviews=None,rk_confirmed=False,review_mode='visual'):
    from src.damage_detection import read_video_frame
    from src.damage_video import paint
    from src.vehicle_report_documents import write_vehicle_documents,write_summary_documents
    import cv2
    run_folder,out=Path(run_folder),Path(out)
    result=json.loads((run_folder/'damage-video.json').read_text())
    if mode not in {'single','candidates','all'}:raise ValueError('Unknown report mode')
    if not isinstance(rk_confirmed,bool):raise ValueError('Jurisdiction confirmation must be boolean')
    reviews=reviews or {}
    if not isinstance(reviews,dict):raise ValueError('Reviews must map track IDs to review fields')
    known={str(t['id']) for t in result['tracks']}
    if set(reviews)-known:raise ValueError('Review refers to a track outside this run')
    if mode=='single':
        if isinstance(track_id,bool) or not isinstance(track_id,int) or str(track_id) not in known:
            raise ValueError('Choose a track from this analysis')
        selected=[t for t in result['tracks'] if t['id']==track_id]
    elif mode=='all':selected=result['tracks']
    else:selected=[t for t in result['tracks'] if t['candidate_damage']]
    reviews=prepare_reviews(reviews,review_mode,{str(t['id']) for t in selected})
    if len(selected)>100:raise ValueError('Export at most 100 tracks at a time; use single-track reports')
    if not selected:raise ValueError('No tracks match this export; choose a specific track or all tracks')
    out.mkdir(parents=True,exist_ok=False)
    status=lambda **kw:write_json(out/'status.json',kw)
    status(state='processing',progress=0,message='Creating independent per-vehicle documents…')
    records=[]
    for i,track in enumerate(selected):
        record=vehicle_record(result,track,reviews.get(str(track['id']),{}),rk_confirmed,out.name)
        record['report_mode']=review_mode
        folder=out/f'vehicle-{track["id"]:04d}';folder.mkdir()
        frame=evidence_frame(run_folder,result,record['representative_time_s'])
        image=folder/'evidence.jpg'
        if not cv2.imwrite(str(image),paint(frame,[record['representative_vehicle']])):raise OSError('Cannot save report evidence')
        record['evidence_sha256']=sha(image)
        plate=record.get('plate_ocr',{})
        if plate.get('text') and plate.get('box') is not None and plate.get('time_s') is not None:
            plate_frame=evidence_frame(run_folder,result,plate['time_s'])
            h,w=plate_frame.shape[:2]
            x,y,r,b=[int(v*(w if j%2==0 else h)) for j,v in enumerate(plate['box'])]
            crop=plate_frame[max(0,y):min(h,b),max(0,x):min(w,r)]
            if crop.size and cv2.imwrite(str(folder/'plate.jpg'),crop):
                record['plate_crop_sha256']=sha(folder/'plate.jpg');record['plate_crop_file']='plate.jpg'
        write_json(folder/'record.json',record)
        write_vehicle_documents(record,image,folder)
        records.append(record)
        status(state='processing',progress=(i+1)/(len(selected)+1),message=f'Documents for {i+1}/{len(selected)} tracks complete')
    write_summary_documents(records,out)
    export=dict(report_id=out.name,run=run_folder.name,mode=mode,review_mode=review_mode,vehicles=len(records),
        counts=dict(Counter(r['severity'] for r in records)),
        source_analysis_sha256=sha(run_folder/'damage-video.json'),law_rules_sha256=sha(RULES),
        fine_issued=False,operator_statements_independently_verified=False,
        records=[dict(track_id=r['track_id'],severity=r['severity'],plate_status=r['review']['plate_status'],
            folder=f'vehicle-{r["track_id"]:04d}',decision=r['decision']['code']) for r in records],
        summary_files=['summary.docx','summary.pdf','summary.csv'],archive='vehicle-reports.zip')
    write_json(out/'export.json',export)
    with zipfile.ZipFile(out/'vehicle-reports.zip','x',zipfile.ZIP_DEFLATED) as z:
        for path in sorted(out.rglob('*')):
            if path.is_file() and path.suffix in {'.json','.docx','.pdf','.jpg','.csv'} and path.name!='status.json':
                z.write(path,path.relative_to(out).as_posix())
    status(state='complete',progress=1,message=f'{len(records)} per-vehicle reports and summary ready',export=export)
    return export
