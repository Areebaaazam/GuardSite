import {createReplay,SCENARIOS,ZONES,DEVICES} from './engine.mjs';
const $=id=>document.getElementById(id);
const form=$('scenario');
const fmt=n=>`${String(Math.floor(n/60)).padStart(2,'0')}:${String(n%60).padStart(2,'0')}`;
const make=(name,label,cls)=>{
  const el=document.createElement(name);if(label)el.textContent=label;if(cls)el.className=cls;return el;
};
const texts={warning:'Warning',escalated:'Escalated',urgent:'Urgent human check'};
for(const [key,scene] of Object.entries(SCENARIOS)){const o=make('option',scene.title);o.value=key;form.append(o);}
let active,run,timer=null,zoneFilter=null;
function doAnnounce(message){$('announce').textContent=message;}
function pause(){if(timer!==null){clearInterval(timer);timer=null;}$('play').textContent='Play replay';}
function next(n){
  const start=run.snapshot().clock;const end=Math.min(active.duration,start+n);
  const after=run.advance(end);
  if(end>=active.duration)pause();
  render(after);
}
function render(s){
  $('time').textContent=fmt(s.clock);$('remaining').textContent=`ENDS ${fmt(active.duration)}`;
  $('progress').style.width=`${active.duration?100*s.clock/active.duration:100}%`;
  $('count-alerts').textContent=String(s.alerts.filter(x=>x.state!=='resolved').length);
  $('count-acks').textContent=String(s.alerts.filter(x=>x.state==='acknowledged').length);
  $('count-offline').textContent=String(Object.values(s.devices).filter(x=>!x.online).length);
  for(const id of ['minute','end','play'])$(id).disabled=s.clock>=active.duration;
  renderMap(s);
  renderQueue(s);
  const journal=$('journal');
  journal.replaceChildren();
  for(const event of s.history){
    const row=make('li',null,'journal-row');
    row.append(make('time',fmt(event.time)),make('span',event.zone),make('p',event.text));journal.append(row);
  }
  if(!s.history.length)journal.append(make('li','No events yet. Advance the simulation clock.','empty-state'));
}
function recordFocus(wrap,field){
  const focus=document.activeElement;return wrap.contains(focus)?focus.dataset[field]:null;
}
function restoreFocus(wrap,field,key){
  if(!key)return;
  Array.from(wrap.querySelectorAll('button')).find(x=>x.dataset[field]===key)?.focus({preventScroll:true});
}
function renderMap(s){
  const floor=$('floorplan'),current=recordFocus(floor,'zone');
  floor.replaceChildren();
  for(const [device,d] of Object.entries(s.devices)){
    const zone=d.zone,z=s.zones[zone];
    const urgent=s.alerts.some(a=>a.zone===zone&&a.priority==='urgent'&&a.state!=='resolved');
    const state=!d.online?'offline':urgent?'urgent':z.interrupted?'interrupted':z.blocked?'blocked':'online';
    const text=state==='offline'?'Offline • coverage unknown':state==='urgent'?'Urgent human check':
      state==='interrupted'?'Fresh observation needed':state==='blocked'?`Blocked • ${fmt(s.clock-z.since)}`:'Source online';
    const b=make('button',null,'zone-button');b.type='button';b.dataset.zone=zone;b.dataset.state=state;
    b.setAttribute('aria-pressed',String(zone===zoneFilter));
    const labels=ZONES[zone].split(' / ');
    b.append(make('span',zone+' / '+labels[0],'meta'),make('strong',labels.slice(1).join(' / ')),
      make('span',device,'meta'),make('span',text,'zone-state'));
    b.addEventListener('click',()=>{
      zoneFilter=zoneFilter===zone?null:zone;render(run.snapshot());
      doAnnounce(zoneFilter?`Showing alerts for ${ZONES[zoneFilter]}.`:'Showing all zones.');
    });
    floor.append(b);
  }
  restoreFocus(floor,'zone',current);
}
function renderQueue(s){
  const content=$('queue'),current=recordFocus(content,'ack');content.replaceChildren();
  $('clear-filter').hidden=!zoneFilter;$('queue-zone').textContent=zoneFilter?ZONES[zoneFilter]:'Showing all fixture zones';
  const alerts=s.alerts.filter(a=>!zoneFilter||zoneFilter===a.zone);
  for(const a of alerts){
    const el=make('article',null,'alert-item');el.dataset.priority=a.priority;el.dataset.state=a.state;
    const top=make('div',null,'alert-top');top.append(make('span',`${texts[a.priority]} / ${fmt(a.opened)}`,'meta'),make('span',a.state,'alert-state'));
    const e=make('ul');for(const line of a.evidence)e.append(make('li',line));
    const controls=make('div',null,'alert-controls');controls.append(make('p',`Simulated recipients: ${a.route.join(' · ')}`));
    if(a.acknowledged!==null)controls.append(make('span',`Acknowledged at ${fmt(a.acknowledged)}`,'alert-state'));
    if(a.state==='open'){
      const ack=make('button','Acknowledge','quiet-button');ack.type='button';ack.dataset.ack=a.key;
      ack.addEventListener('click',()=>{if(run.acknowledge(a.key)){render(run.snapshot());doAnnounce('Alert acknowledged in the simulation.');}});
      controls.append(ack);
    }
    el.append(top,make('h3',a.text),make('p',ZONES[a.zone]),e,controls);
    if(a.resolution)el.append(make('p',a.resolution));content.append(el);
  }
  if(!alerts.length)content.append(make('p','No routed alerts in this view. Advance the replay to observe the decision thresholds.','empty-state'));
  restoreFocus(content,'ack',current);
}
function setup(){
  pause();zoneFilter=null;active=SCENARIOS[form.value];
  run=createReplay(active);$('case-description').textContent=active.detail;render(run.snapshot());
}
form.addEventListener('change',setup);
$('reset').addEventListener('click',()=>{setup();doAnnounce('Replay reset.');});
$('minute').addEventListener('click',()=>{pause();next(60);doAnnounce(`Clock ${fmt(run.snapshot().clock)}.`);});
$('end').addEventListener('click',()=>{pause();next(active.duration);doAnnounce('Replay complete.');});
$('clear-filter').addEventListener('click',()=>{zoneFilter=null;render(run.snapshot());doAnnounce('Showing all zones.');});
$('play').addEventListener('click',()=>{
  if(timer!==null){pause();return;}
  $('play').textContent='Pause replay';timer=setInterval(()=>next(15),250);
});
setup();
