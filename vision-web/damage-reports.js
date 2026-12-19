'use strict';
(()=>{
 const el=id=>document.getElementById(id),esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 let active,book,drafts={},selected,busy=false,timer,lastMode='single';
 async function api(path,options){const r=await fetch(path,options),d=await r.json();if(!r.ok)throw Error(d.error||'Report request failed');return d;}
 function checks(){return [...el('dr-defects').querySelectorAll('input:checked')].map(e=>e.value);}
 function save(){if(selected==null)return;drafts[String(selected)]={plate:el('dr-plate').value,plate_confirmed:el('dr-plate-confirmed').checked,inspection_confirmed:el('dr-inspected').checked,inspection_basis:el('dr-basis').value,defects:checks()};}
 function choose(){save();selected=Number(el('dr-track').value);const track=active.result.tracks.find(t=>t.id===selected),r=drafts[String(selected)]||{};
  el('dr-plate').value=r.plate??track.plate?.text??'';el('dr-plate-confirmed').checked=!!r.plate_confirmed;el('dr-inspected').checked=!!r.inspection_confirmed;el('dr-basis').value=r.inspection_basis||'';
  for(const box of el('dr-defects').querySelectorAll('input'))box.checked=(r.defects||[]).includes(box.value);
  const plate=track.plate;
  el('dr-ocr').textContent=plate?`ANPR: ${plate.text||'госномер не распознан'}${plate.candidate_text&&!plate.text?' · неустойчивое предположение: '+plate.candidate_text:''}. ${plate.confidence!=null?'Score '+Math.round(plate.confidence*100)+'%. ':''}Результат не подтверждён человеком. ${plate.reason||''}`:'В этом старом анализе нет ANPR. Нажмите Analyse damage ещё раз, чтобы автоматически искать госномера.';
 }
 async function setup(event){active=event.detail;drafts={};selected=null;
  try{el('dr-technical').checked=false;el('dr-inspection-fields').disabled=true;el('dr-visual').hidden=true;book=book||await api('/api/damage/report-options');
   el('dr-defects').innerHTML=Object.entries(book.defects).map(([key,value])=>`<label class="report-check"><input type="checkbox" value="${esc(key)}">${esc(value.title)}</label>`).join('');
   el('dr-track').innerHTML=active.result.tracks.map(t=>`<option value="${t.id}">#${t.id} · ${esc(t.severity.toUpperCase())} · ${t.candidate_damage?(active.result.media_kind==='photo'?'предположение по одному фото':'есть повторные предложения'):'повреждение не подтверждено'}</option>`).join('');
   const candidate=active.result.tracks.find(t=>t.candidate_damage)||active.result.tracks[0];
   if(candidate){el('dr-track').value=String(candidate.id);choose();}
   const demo=book.demo_source_ids.includes(active.result.source.id);el('dr-rk').checked=false;el('dr-rk').disabled=demo;
   el('dr-jurisdiction').textContent=demo?'Зарубежный публичный деморолик: нормы РК только для справки.':'Юрисдикция не определяется по формату номера; подтвердите место записи отдельно.';
   el('dr-law-date').textContent=`Нормы проверены ${book.reviewed_at}. Статья 590 ч.5: 5 МРП; ч.6: 15 МРП только при установлении предусмотренных условий. Класс модели не заменяет доказательства. Документы и номера сохраняются на сервере приложения. В опубликованной версии файлы временные — скачайте нужные отчёты.`;
   el('dr-status').textContent='Отчёт сохраняет оценки модели, номер OCR, кадр и рекомендации. Для проверки номера используйте видимую табличку.';
   el('dr-one').disabled=el('dr-all').disabled=!candidate||busy;el('dr-downloads').innerHTML='';
  }catch(e){el('dr-status').textContent=e.message;}
 }
 function lock(value){busy=value;el('dr-one').disabled=el('dr-all').disabled=value||!active?.result.tracks.length;el('dr-progress').hidden=!value;}
 async function poll(job){try{const d=await api(`/api/damage/report-status?run=${encodeURIComponent(job.run)}&report=${encodeURIComponent(job.report)}`);el('dr-status').textContent=d.message;el('dr-progress').value=d.progress||0;
  if(d.state==='error')throw Error(d.message);
  if(d.state==='complete'){
   lock(false);const base=`/runs/${encodeURIComponent(job.run)}/reports/${encodeURIComponent(job.report)}/`,x=d.export;
   el('dr-downloads').innerHTML=`<a class="button secondary" download href="${base}${x.archive}">Все отчёты · ZIP ↓</a><a class="text-link" download href="${base}summary.docx">Сводка Word ↓</a><a class="text-link" download href="${base}summary.pdf">Сводка PDF ↓</a><a class="text-link" download href="${base}summary.csv">Журнал CSV ↓</a>`+x.records.map(r=>`<a class="text-link" download href="${base}${r.folder}/report.docx">#${r.track_id} Word ↓</a><a class="text-link" download href="${base}${r.folder}/report.pdf">#${r.track_id} PDF ↓</a>`).join('');return;
  }timer=setTimeout(()=>poll(job),1200);
 }catch(e){lock(false);el('dr-status').textContent=e.message;}}
 async function generate(mode){if(!active||busy)return;save();lastMode=mode;el('dr-visual').hidden=true;lock(true);el('dr-downloads').innerHTML='';el('dr-status').textContent='Сохраняю отдельные документы…';
  try{const payload={run:active.run,mode,review_mode:el('dr-technical').checked?'technical':'visual',track_id:selected,reviews:drafts,rk_confirmed:el('dr-rk').checked};const job=await api('/api/damage/reports',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});poll(job);}catch(e){lock(false);el('dr-status').textContent=e.message;el('dr-visual').hidden=!el('dr-technical').checked;}
 }
 el('dr-technical').onchange=()=>{el('dr-inspection-fields').disabled=!el('dr-technical').checked;if(el('dr-technical').checked)el('dr-inspection-details').open=true;};el('dr-visual').onclick=()=>{el('dr-technical').checked=false;el('dr-inspection-fields').disabled=true;generate(lastMode);};
 window.addEventListener('damage-run-loaded',setup);el('dr-track').onchange=choose;el('dr-one').onclick=()=>generate('single');el('dr-all').onclick=()=>generate('all');
})();
