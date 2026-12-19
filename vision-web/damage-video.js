'use strict';
(()=>{
 const el=id=>document.getElementById(id), escape=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const player=el('dv-video'),photo=el('dv-photo-preview'),canvas=el('dv-overlay'),context=canvas.getContext('2d');
 let data,library,upload,busy=false,pollTimer,frameNumber=-1;
 const colours={light:'#7eaa54',medium:'#cc913b',severe:'#b55276',unknown:'#8b8594'};
 async function api(url,options){const r=await fetch(url,options);const d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');return d;}
 function message(text){el('dv-message').textContent=text;}
 function lock(value){busy=value;for(const id of ['dv-run','dv-attach','dv-source','dv-seconds','dv-photo-attach','dv-photo-scope'])el(id).disabled=value;}
 function sourceNote(){const source=library?.sources[el('dv-source').value];el('dv-source-note').textContent=source?source.scene+' '+source.ground_truth:upload?upload.title+' · in your workspace · '+(upload.duration_s??'?')+' s':'';}
 function modelCard(m,training){
  if(!m){const last=training.history.at(-1);el('dv-model').textContent=`Severity model training: ${last?.epoch||0}/${training.epochs} epochs. Video analysis becomes available after evaluation.`;return;}
  const t=m.held_out_evaluation.test,s=m.held_out_evaluation.selective_test;
  el('dv-model').innerHTML=`<div class="damage-summary"><div><span>HELD-OUT PHOTOS</span><strong>${t.images}</strong></div><div><span>ACCURACY / ALL PHOTOS</span><strong>${(100*t.accuracy).toFixed(1)}%</strong></div><div><span>MACRO-F1 / ALL PHOTOS</span><strong>${t.macro_f1.toFixed(3)}</strong></div><div><span>ACCEPTED / COVERAGE</span><strong>${(100*s.accuracy).toFixed(1)}% / ${(100*s.coverage).toFixed(1)}%</strong></div></div><p class="fine">${escape(m.version)} · confidence ≥ ${m.confidence_threshold} and top-score margin ≥ ${m.minimum_margin}. Thresholds selected on validation only. Accepted accuracy is conditional on non-abstained photos, before the separate localization gate. Scores are uncalibrated.</p><p class="fine"><a class="text-link" target="_blank" rel="noopener" href="${escape(m.provenance.source)}">Training photographs · ${escape(m.provenance.licence)} ↗</a></p>`;
  el('dv-matrix').innerHTML='<table><thead><tr><th>True ↓ / Predicted →</th>'+t.matrix_order.map(c=>`<th>${escape(c)}</th>`).join('')+'</tr></thead><tbody>'+t.confusion_matrix.map((row,i)=>`<tr><th>${escape(t.matrix_order[i])}</th>${row.map(n=>`<td>${n}</td>`).join('')}</tr>`).join('')+'</tbody></table>';
 }
 async function libraryLoad(prefer){
  library=await api('/api/damage-videos');if(library.hosting?.free_compute&&!Array.from(el('dv-seconds').options).some(o=>o.value==='5')){el('dv-seconds').add(new Option('First 5 seconds · quick analysis','5'),0);el('dv-seconds').value='5';}if(library.hosting?.enabled){for(const o of [...el('dv-seconds').options])if(Number(o.value)>library.hosting.max_clip_seconds)o.remove();}
  const selected=el('dv-source').value;
  el('dv-source').innerHTML=Object.entries(library.sources).map(([id,s])=>`<option value="${escape(id)}">${escape(s.title)}${s.installed?'':' · download required'}</option>`).join('')+(upload?`<option value="${escape(upload.id)}">Attached: ${escape(upload.title)}</option>`:'');
  if([...el('dv-source').options].some(o=>o.value===selected))el('dv-source').value=selected;
  el('dv-history').innerHTML=library.runs.map(r=>`<option value="${escape(r.id)}">${escape(r.title)} · ${r.media_kind==='photo'?'photo':(r.summary.subject_records??r.summary.unique_tracks)+' records'}</option>`).join('');
  modelCard(library.severity_model,library.severity_training);sourceNote();
  const requested=prefer||new URL(location.href).searchParams.get('damage_run');
  const run=library.runs.find(r=>r.id===requested)||library.runs.find(r=>r.source_id==='wrecked-street')||library.runs[0];
  if(run)await load(run.id);else message(library.severity_model?'Choose a public clip or attach your video, then press Analyse damage.':'Training severity model; progress is shown below.');
 }
 async function load(id){
  player.pause();data=await api(`/runs/${encodeURIComponent(id)}/damage-video.json`);frameNumber=-1;
  const base=`/runs/${encodeURIComponent(id)}/`;
  const isPhoto=data.media_kind==='photo';player.hidden=isPhoto;photo.hidden=!isPhoto;if(isPhoto){player.removeAttribute('src');player.load();photo.src=base+'frame.jpg';}else{photo.removeAttribute('src');player.src=base+'video.mp4';player.poster=base+'poster.jpg';}el('dv-media-note').textContent=isPhoto?'Single photo · no temporal verification':`${data.processed_fps} sampled frames / second · pause to inspect`;
  el('dv-output').hidden=false;el('dv-title').textContent=data.source.title;el('dv-history').value=id;
  el('dv-downloads').innerHTML=`<a class="text-link" download href="${base}${isPhoto?'annotated.jpg':'annotated.mp4'}">${isPhoto?'Photo':'Video'} with model labels ↓</a><a class="text-link" download href="${base}damage-video.json">Every prediction · JSON ↓</a>`+(data.labelstudio_review_frames?`<a class="text-link" download href="${base}labelstudio.json">Label Studio predictions ↓</a><a class="text-link" download href="${base}label_config.xml">Review config ↓</a>`:'');
  el('dv-attribution').innerHTML=`${escape(data.source.author)} · ${data.source.license_url?`<a target="_blank" rel="noopener" href="${escape(data.source.page)}">${escape(data.source.license)} ↗</a>`:escape(data.source.license)}. ${escape(data.source.scene||'')}`;
  const s=data.summary;
  el('dv-summary').innerHTML=[[isPhoto?'PHOTO SUBJECTS':'CONFIRMED TRACK IDS',s.subject_records??s.unique_tracks],[isPhoto?'PHOTO DAMAGE CANDIDATES':'REPEATED DAMAGE CANDIDATES',s.candidate_damage_tracks],['LIGHT / MEDIUM / SEVERE',`${s.severity_counts.light||0} / ${s.severity_counts.medium||0} / ${s.severity_counts.severe||0}`],[isPhoto?'UNKNOWN SUBJECTS':'UNKNOWN TRACKS',s.severity_counts.unknown||0]].map(([title,value])=>`<div><span>${title}</span><strong>${value}</strong></div>`).join('');
  document.querySelectorAll('.damage-ambiguity').forEach(p=>p.remove());
  const ambiguous=isPhoto?[]:data.tracks.filter(t=>t.candidate_damage&&t.severity==='unknown');
  if(ambiguous.length)el('dv-summary').insertAdjacentHTML('afterend','<p class="fine damage-ambiguity">'+ambiguous.map(t=>`Track #${t.id}: ${Object.entries(t.severity_votes).map(([k,n])=>`${escape(k)} ${n} observations`).join(' / ')} → no stable clip-level severity. Frame-level estimates remain visible in the player.`).join('<br>')+'</p>');
  const url=new URL(location.href);url.searchParams.set('damage_run',id);history.replaceState(null,'',url);
  message(`${isPhoto?'Photo analysis':'Recorded video analysis'} · ${s.frames} ${isPhoto?'image':'sampled frames'} · ${s.elapsed_s.toFixed(1)} s processing. Model candidates; inspect the boxes.`);diagnostics();draw(true);window.dispatchEvent(new CustomEvent('damage-run-loaded',{detail:{run:id,result:data}}));
 }
 function draw(force=false){
  if(!data?.frames.length)return;
  const t=data.media_kind==='photo'?0:(player.currentTime||0);let n=Math.min(data.frames.length-1,Math.floor(t*data.processed_fps+1e-6));
  if(!force&&frameNumber===n)return;frameNumber=n;const frame=data.frames[n];
  canvas.width=data.width;canvas.height=data.height;context.clearRect(0,0,canvas.width,canvas.height);
  const counts={light:0,medium:0,severe:0,unknown:0};
  const box=(xy,colour,label,dashed=false)=>{const [x,y,r,b]=xy.map((v,i)=>v*(i%2?canvas.height:canvas.width));context.strokeStyle=colour;context.lineWidth=2;context.setLineDash(dashed?[7,5]:[]);context.strokeRect(x,y,r-x,b-y);context.setLineDash([]);context.font='14px system-ui';const tw=context.measureText(label).width;context.fillStyle=colour;context.fillRect(x,Math.max(0,y-24),Math.min(tw+14,canvas.width-x),24);context.fillStyle='white';context.fillText(label,x+6,Math.max(17,y-7));};
  for(const c of frame.vehicles){const s=c.severity.label;counts[s]=(counts[s]||0)+1;const found=c.findings.length>0;box(c.box,found?colours[s]:'#8e91a8',`${data.media_kind==='photo'?'PHOTO #'+c.id:c.tracked===false?'UNTRACKED':'#'+c.id} · ${found?'DAMAGE CANDIDATE':'not confirmed'}${found&&s!=='unknown'?' / '+s.toUpperCase():''}`,!found);for(const f of c.findings)box(f.box,'#b953ad',`${f.label} · ${Math.round(100*f.confidence)}%`);}
  el('dv-time').textContent=data.media_kind==='photo'?'SINGLE PHOTO':`${t.toFixed(1)} s / ${data.duration_s.toFixed(1)} s`;
  el('dv-counts').innerHTML=Object.entries(counts).map(([key,value])=>`<div style="--severity:${colours[key]}"><strong>${value}</strong><span>${key}</span></div>`).join('');
  el('dv-tracks').innerHTML=frame.vehicles.length?frame.vehicles.map(c=>`<div class="damage-track"><div><b>${data.media_kind==='photo'?'Photo #'+c.id:c.tracked===false?'Untracked detection':'#'+c.id} · ${escape(c.vehicle_class)}</b><span class="severity-chip" style="--severity:${colours[c.severity.label]}">${escape(c.severity.label)}</span></div><p>Plate OCR: ${escape(c.plate?.text||c.plate?.candidate_text||'not read')} ${c.plate?.text?'· unverified':''}</p><p>${c.findings.length?`${c.findings.length} damage region(s) · ${c.repeat_evidence?'repeated proposal':data.media_kind==='photo'?'single-photo proposal':'single-frame proposal'}`:escape(c.reason)}</p>${Object.keys(c.severity.scores).length?Object.entries(c.severity.scores).map(([k,v])=>`<div class="severity-score"><span>${escape(k)}</span><progress max="1" value="${v}"></progress><small>${Math.round(v*100)}%</small></div>`).join(''):`<small>${escape(c.severity.reason)}</small>`}</div>`).join(''):'No vehicle detections in this sample. Try a clearer, closer view; an empty result is not proof that the road or vehicle is intact.';
  if(frame.omitted_vehicles)el('dv-tracks').insertAdjacentHTML('beforeend',`<p class="fine">${frame.omitted_vehicles} smaller vehicles omitted to bound processing cost.</p>`);
 }
 function diagnostics(){
  const cars=data.frames.flatMap(f=>f.vehicles),d=data.diagnostics||{},assessed=d.assessable_observations??cars.filter(c=>c.quality?.assessable).length;
  const reasons=d.abstention_reasons||cars.filter(c=>c.damage_status==='unknown').reduce((a,c)=>(a[c.reason]=(a[c.reason]||0)+1,a),{});
  const notes=Object.entries(reasons).map(([reason,count])=>`${count} × ${reason}`).join('\n');
  el('dv-diagnostics').textContent=`${cars.length} vehicle/subject observations · ${assessed} suitable for damage inference. ${data.media_kind==='photo'?0:d.untracked_observations??cars.filter(c=>c.tracked===false).length} untracked video observations (visible boxes; not unique vehicles or report tracks).\n${notes}${notes?'\n':''}${!cars.length?'No vehicles found: use a closer photo or another camera view.':assessed<cars.length?'Small, blurred or unsupported vehicles remain Unknown. For detail, attach an original close-up photo.':'Damage proposals still require review. No finding does not mean intact.'}`;
 }
 el('dv-photo-attach').onclick=()=>el('dv-photo-file').click();
 el('dv-photo-file').onchange=async()=>{
  const file=el('dv-photo-file').files[0];el('dv-photo-file').value='';if(!file||busy)return;
  if(file.size>12*1024**2){message('Choose a JPG, PNG or WebP photo up to 12 MB.');return;}
  lock(true);message('Uploading photo; YOLO11 damage analysis starts on the server…');
  try{const d=await api('/api/damage/photo-analysis?filename='+encodeURIComponent(file.name)+'&scope='+encodeURIComponent(el('dv-photo-scope').value),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});el('dv-progress').hidden=false;poll(d.run);}catch(e){message(e.message);lock(false);}
 };
 photo.addEventListener('load',()=>draw(true));
 async function poll(run){
  try{const s=await api('/api/status?run='+encodeURIComponent(run));message(s.message);el('dv-progress').value=s.progress||0;
   if(s.state==='error')throw Error(s.message);
   if(s.state==='complete'){el('dv-progress').hidden=true;lock(false);await libraryLoad(run);return;}
   pollTimer=setTimeout(()=>poll(run),1500);
  }catch(e){message(e.message);lock(false);el('dv-progress').hidden=true;}
 }
 el('dv-attach').onclick=()=>el('dv-file').click();
 el('dv-file').onchange=async()=>{const file=el('dv-file').files[0];el('dv-file').value='';if(!file)return;if(file.size>(library?.hosting?.max_upload_mb||500)*1024**2){message('Choose a video up to '+(library?.hosting?.max_upload_mb||500)+' MB.');return;}lock(true);message('Attaching video…');try{upload=await api('/api/upload?filename='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});await libraryLoad();el('dv-source').value=upload.id;sourceNote();message('Video attached. Press Analyse damage to run the models.');}catch(e){message(e.message);}finally{lock(false);}};
 el('dv-run').onclick=async()=>{if(busy)return;lock(true);message('Starting vehicle + damage + severity models…');try{const selected=el('dv-source').value,payload={max_seconds:Number(el('dv-seconds').value),...(upload&&selected===upload.id?{upload:upload.id}:{source:selected})};const d=await api('/api/damage/video',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});el('dv-progress').hidden=false;poll(d.run);}catch(e){lock(false);message(e.message);}};
 el('dv-history').onchange=()=>load(el('dv-history').value).catch(e=>message(e.message));
 el('dv-source').onchange=sourceNote;
 player.addEventListener('timeupdate',()=>draw());player.addEventListener('loadeddata',()=>draw(true));player.addEventListener('seeked',()=>draw(true));
 libraryLoad().catch(e=>message(e.message));
})();
