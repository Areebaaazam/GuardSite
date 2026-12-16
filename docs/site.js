'use strict';
const fixture=window.GUARDSITE_FIXTURE;
const $=id=>document.getElementById(id);
const buttons=Array.from(document.querySelectorAll('[data-view]'));
const note=$('state-note');
let replayed=false, timers=[];
const copy={
  source:['Source image. Synthetic geometry; no workers or real footage.','The source image alone contains no claim verdict. Use a pass or the matched view to see the saved evidence.',''],
  primary:['Original-color input to the first decode pass.','Pass A decoded SG-PALLET-042 directly from the original image. Its saved bounding box is shown.','PASS A / QR'],
  verifier:['Exact grayscale-and-threshold input to the second decode pass.','Pass B decoded the same tag after grayscale conversion and thresholding. It did not use Pass A’s output.','PASS B / QR'],
  match:['Original image and the matched decoder box.','Both passes found the same tag in the same region. At least one matched QR is visible, so the reported zero is contradicted.','MATCH / QR'],
};
function cancelReplay(){
  timers.forEach(clearTimeout);
  timers=[];
  $('replay').removeAttribute('aria-busy');
}
function choose(view){
  if(!Object.hasOwn(copy,view)||(!fixture&&view!=='source'))return;
  const box=$('evidence-box');
  const stage=$('image-stage');
  buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===view)));
  stage.dataset.view=view;
  $('fixture-image').src=view==='verifier'?'./fixture-threshold.png':'./fixture.png';
  $('view-caption').textContent=copy[view][0];
  box.hidden=view==='source';
  if(view!=='source'){
    const rect=(view==='match'?fixture.finding:fixture.passes[view][0]).box;
    box.style.inset=`${rect[1]*100}% ${(1-rect[2])*100}% ${(1-rect[3])*100}% ${rect[0]*100}%`;
    $('box-label').textContent=copy[view][2];
  }
  note.textContent=copy[view][1];
}
function finish(){
  cancelReplay();
  replayed=true;
  $('matched-number').textContent=String(fixture.finding.matched_qr);
  $('verdict').textContent='Contradicted';
  $('verdict').classList.add('warning');
  $('locate').disabled=false;
  $('report').disabled=false;
  choose('match');
}
function replay(){
  if(!fixture)return;
  cancelReplay();
  replayed=false;
  $('matched-number').textContent='—';
  $('verdict').textContent='Replaying…';
  $('verdict').classList.remove('warning');
  $('locate').disabled=true;
  $('report').disabled=true;
  $('replay').setAttribute('aria-busy','true');
  if(matchMedia('(prefers-reduced-motion: reduce)').matches){finish();return;}
  choose('primary');
  timers.push(setTimeout(()=>choose('verifier'),350),setTimeout(finish,720));
}
$('replay').addEventListener('click',replay);
$('locate').addEventListener('click',()=>{
  if(!replayed)return;
  choose('match');
  const frame=$('image-stage');
  frame.tabIndex=-1;
  frame.setAttribute('role','group');
  frame.setAttribute('aria-label','Matched evidence box on synthetic frame: QR tag SG-PALLET-042');
  frame.focus({preventScroll:true});
  frame.scrollIntoView({block:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
});
$('report').addEventListener('click',()=>{
  if(!replayed||!fixture)return;
  const url=URL.createObjectURL(new Blob([JSON.stringify(fixture,null,2)+'\n'],{type:'application/json'}));
  const a=document.createElement('a');
  a.href=url;
  a.download='GuardSite-Synthetic-Inspection.json';
  a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1200);
});
buttons.forEach(b=>b.addEventListener('click',()=>{
  const inProgress=timers.length>0;
  if(inProgress)finish();
  choose(b.dataset.view);
}));
if(!fixture){
  $('replay').disabled=true;
  buttons.forEach(b=>b.disabled=true);
  note.textContent='The saved evidence was unavailable. No analysis was performed.';
}
