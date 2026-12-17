'use strict';
if (document.getElementById('waiting')) setTimeout(() => location.reload(), 2500);
for (const button of document.querySelectorAll('[data-copy]')) {
  button.addEventListener('click', async () => {
    const field = document.getElementById(button.dataset.copy);
    const text = button.innerText;
    try {
      await navigator.clipboard.writeText(field.value);
      button.innerText = '복사됨 ✓';
    } catch {
      for (let p=field.parentElement; p; p=p.parentElement) if(p.tagName==='DETAILS') p.open=true;
      field.select();
      button.innerText = '선택된 문구를 복사하세요';
    }
    setTimeout(() => {button.innerText=text;},1800);
  });
}
for (const btn of document.querySelectorAll('[data-fill]')) {
  btn.addEventListener('click', () => {
    const el = document.querySelector('#send [name=question]');
    el.value = '[테스트] 검정 운동화 '+btn.dataset.fill+' 재고 확인';
    el.focus();
  });
}
const progress=document.querySelector('#progress');
if(progress){
  async function updateTrial(){
    if(document.visibilityState !== 'hidden'){
      try {
        const response=await fetch(progress.dataset.url,{cache:'no-store'});
        if(!response.ok) throw Error();
        const {stage,label}=await response.json();
        progress.textContent=label;
        document.querySelectorAll('.step').forEach(el=>el.classList.toggle('next',Number(el.dataset.step)===stage+1));
        if(stage===3)return;
      }catch{
        progress.textContent='상태 확인 지연 · 다시 연결하는 중';
      }
    }
    setTimeout(updateTrial,4000);
  }
  updateTrial();
}
const probe = document.querySelector('#probe');
if(probe && ['starting','waiting','connected','visited','replied','ack','sent','resolved','resolved_ack'].includes(probe.dataset.phase)){
  async function refreshProbe(){
    try{
      const r=await fetch('/probe/status',{cache:'no-store'});
      if(r.ok){
        const info=await r.json();
        if(info.phase!==probe.dataset.phase || info.run!==probe.dataset.run || Object.keys(info.events).length!==Number(probe.dataset.count)){
          location.reload();
          return;
        }
      }
    }catch{}
    setTimeout(refreshProbe,2000);
  }
  setTimeout(refreshProbe,1500);
}
