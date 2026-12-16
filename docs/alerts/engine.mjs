/** Replay-only alert policy. No computer vision, audio capture, networking, or notifications. */
export const POLICY=Object.freeze({warning:180,escalate:600,heartbeat:60,maxReplay:1800});
export const ZONES=Object.freeze({
  'A-03':'Warehouse A / Aisle 03 / East crosswalk',
  'D-02':'Dispatch / Door 02 / Loading apron',
  'F-01':'Cold store / Freezer 01 / Interior call station',
  'M-04':'Mezzanine / Landing 04 / South stair',
});
export const DEVICES=Object.freeze({
  'CAM-A03':Object.freeze({zone:'A-03',label:'Aisle camera',kind:'camera'}),
  'CAM-D02':Object.freeze({zone:'D-02',label:'Dispatch camera',kind:'camera'}),
  'PANEL-F01':Object.freeze({zone:'F-01',label:'Freezer call panel',kind:'panel'}),
  'CAM-M04':Object.freeze({zone:'M-04',label:'Mezzanine camera',kind:'camera'}),
});
const ROLES=Object.freeze({
  blockage:['Shift supervisor'],
  collapse:['On-site response lead','Shift supervisor'],
  freezer:['Safety desk','Shift supervisor'],
  outage:['Site maintenance','Shift supervisor'],
});
const METHODS=Object.freeze({
  manual_call:'Inside call switch', inside_release:'Inside release status (release is mechanical)',
  edge_help:'Optional edge help signal (event only, no audio)',
});
const put=(time,type,device,extras={})=>({time,type,device,...extras});
function heartbeats(until, skip=()=>false){
  const out=[];
  for(let t=30;t<=until;t+=30) for(const d of Object.keys(DEVICES)) if(!skip(d,t))out.push(put(t,'heartbeat',d));
  return out;
}
const make=(events)=>Object.freeze(events.sort((a,b)=>a.time-b.time).map(Object.freeze));
export const SCENARIOS=Object.freeze({
  blockage:Object.freeze({title:'Persistent aisle blockage',detail:'An obstruction stays in the east crosswalk across both timer thresholds.',duration:750,events:make([
    ...heartbeats(750),put(0,'blocked','CAM-A03'),put(690,'clear','CAM-A03'),
  ])}),
  earlyClear:Object.freeze({title:'Aisle clears before escalation',detail:'The supervisor gets an early warning, but a verified clear observation prevents escalation.',duration:660,events:make([
    ...heartbeats(660),put(0,'blocked','CAM-A03'),put(270,'clear','CAM-A03'),
  ])}),
  response:Object.freeze({title:'Human response & outages',detail:'One possible collapse and a freezer help signal need human checks. A separate feed drops offline.',duration:510,events:make([
    ...heartbeats(510,(d,t)=>(d==='CAM-D02'&&t>60&&t<390)||(d==='PANEL-F01'&&t>180&&t<420)),
    put(45,'collapse_candidate','CAM-M04',{alone:true}),
    put(95,'manual_call','PANEL-F01'),put(115,'edge_help','PANEL-F01',{optIn:true}),
  ])}),
  interrupted:Object.freeze({title:'Camera loses the zone',detail:'The camera goes stale before 10 minutes. On recovery, a fresh observation starts a new timer.',duration:960,events:make([
    ...heartbeats(960,(d,t)=>d==='CAM-A03'&&t>510&&t<690),
    put(0,'blocked','CAM-A03'),put(720,'blocked','CAM-A03'),put(900,'clear','CAM-A03'),
  ])}),
});

const clone=o=>JSON.parse(JSON.stringify(o));
const assertEvent=(event)=>{
  if(!event||!Object.hasOwn(DEVICES,event.device)||!Object.hasOwn({heartbeat:1,blocked:1,clear:1,collapse_candidate:1,manual_call:1,inside_release:1,edge_help:1},event.type)) throw new TypeError('Invalid synthetic event');
  const d=DEVICES[event.device];
  if(['blocked','clear','collapse_candidate'].includes(event.type)&&d.kind!=='camera')throw new TypeError('Camera candidate required');
  if(Object.hasOwn(METHODS,event.type)&&d.kind!=='panel')throw new TypeError('Freezer panel fixture required');
};
export function createReplay(scenario){
  if(!scenario||!Number.isInteger(scenario.duration)||scenario.duration<0||scenario.duration>POLICY.maxReplay)throw new RangeError('Invalid replay duration');
  if(!Array.isArray(scenario.events))throw new TypeError('events must be an array');
  const events=scenario.events.map(event=>{
    assertEvent(event);
    if(!Number.isInteger(event.time)||event.time<0||event.time>scenario.duration)throw new RangeError('Invalid event time');
    return {...event};
  }).sort((a,b)=>a.time-b.time||Number(b.type==='heartbeat')-Number(a.type==='heartbeat'));
  const devices=Object.fromEntries(Object.entries(DEVICES).map(([id,value])=>[id,{...value,last:0,online:true,outageKey:null}]));
  const zones=Object.fromEntries(Object.keys(ZONES).map(id=>[id,{blocked:false,since:null,interrupted:false,device:null}]));
  const alerts=new Map(),history=[];
  let clock=-1,cursor=0,serial=0;
  const log=(type,zone,text)=>history.push({id:++serial,time:clock,type,zone,text});
  function open(key,type,zone,priority,text,evidence){
    if(alerts.has(key))return alerts.get(key);
    const alert={key,type,zone,priority,text,evidence:[evidence],opened:clock,updated:clock,state:'open',acknowledged:null,route:[...ROLES[type]]};
    alerts.set(key,alert);
    log('routed',zone,`${text} Simulated route: ${alert.route.join(', ')}.`);
    return alert;
  }
  function active(prefix,zone){return [...alerts.values()].filter(a=>a.type===prefix&&a.zone===zone&&a.state!=='resolved');}
  function resolve(last,reason){
    last.state='resolved';last.updated=clock;last.resolved=clock;last.resolution=reason;
    log('resolved',last.zone,reason);
  }
  function process(event){
    const {type,device}=event,d=devices[device],zone=d.zone,z=zones[zone];
    if(type==='heartbeat'){
      const wasOffline=!d.online;
      d.last=clock;d.online=true;
      if(wasOffline&&d.outageKey){
        resolve(alerts.get(d.outageKey),`${d.label} heartbeat restored. Previous visual evidence is not reused.`);
        d.outageKey=null;
      }
      return;
    }
    if(type==='edge_help'&&event.optIn!==true){log('ignored',zone,'Optional help event ignored: fixture did not opt in.');return;}
    if(!d.online){log('suppressed',zone,'Source marked offline; an untrusted event was not used as evidence.');return;}
    if(type==='blocked'){
      if(z.blocked&&!z.interrupted)return;
      for(const prev of active('blockage',zone)){
        prev.evidence.push('Fresh observation after an interruption; previous timer is not reused.');
        prev.updated=clock;
      }
      z.blocked=true;z.interrupted=false;z.since=clock;z.device=device;
      log('observed',zone,'Synthetic zone blockage observed. Persistence timer started.');
      return;
    }
    if(type==='clear'){
      if(!z.blocked)return;
      z.blocked=false;z.interrupted=false;z.since=null;
      const prior=active('blockage',zone);
      if(!prior.length)log('cleared',zone,'Fresh synthetic observation shows the zone clear.');
      for(const a of prior)resolve(a,'Fresh synthetic observation shows the zone clear. No safety certification.');
      return;
    }
    if(type==='collapse_candidate'){
      open(`collapse:${zone}`,'collapse',zone,'urgent','Possible collapse: request an immediate in-person welfare check.',
        event.alone===true?'Synthetic signal: person down, no other worker visible in the provided field of view. Not a diagnosis.':'Synthetic signal: person-down candidate. Not a diagnosis.');
      return;
    }
    if(type==='inside_release'){
      log('observed',zone,'Inside release activation reported in fixture. Release is mechanical; GuardSite does not control it.');
      return;
    }
    const evidence=METHODS[type];
    const previous=active('freezer',zone)[0];
    if(previous){
      if(!previous.evidence.includes(evidence)){previous.evidence.push(evidence);previous.updated=clock;log('corroborated',zone,`${evidence} added to the same incident.`);}
      return;
    }
    open(`freezer:${zone}`,'freezer',zone,'urgent','Freezer assistance requested: dispatch an in-person check.',evidence);
  }
  function checkOutages(){
    for(const [id,d] of Object.entries(devices)){
      if(d.online&&clock-d.last>=POLICY.heartbeat){
        d.online=false;d.outageKey=`outage:${id}:${clock}`;
        open(d.outageKey,'outage',d.zone,'warning',`${d.label} heartbeat missing.`,
          `No simulated heartbeat for ${POLICY.heartbeat} seconds. Source coverage unavailable; do not infer a safe zone.`);
        const z=zones[d.zone];
        if(z.blocked&&z.device===id){
          z.interrupted=true;z.since=null;
          for(const a of active('blockage',d.zone)){a.evidence.push('Source interrupted. Continuous blockage cannot be established.');a.updated=clock;}
          log('interrupted',d.zone,'Blockage clock stopped. New evidence is needed to restart.');
        }
      }
    }
  }
  function checkBlockage(){
    for(const [zone,z] of Object.entries(zones)){
      if(!z.blocked||z.interrupted||z.since===null)continue;
      const elapsed=clock-z.since;
      const related=active('blockage',zone);
      if(elapsed>=POLICY.escalate&&!related.some(a=>a.priority==='escalated')){
        open(`blockage:escalate:${zone}:${z.since}`,'blockage',zone,'escalated','Blockage reached 10 minutes. Escalate to the shift supervisor.',
          'Continuous synthetic observation after the most recent valid start; exact zone recorded.');
      }else if(elapsed>=POLICY.warning&&elapsed<POLICY.escalate&&!related.some(a=>a.priority==='warning'||a.priority==='escalated')){
        open(`blockage:warning:${zone}:${z.since}`,'blockage',zone,'warning','Blockage still present after 3 minutes. Ask the shift supervisor to check.',
          'Continuously blocked in this simulated zone. Warning does not assert cause.');
      }
    }
  }
  function advance(target){
    if(!Number.isInteger(target)||target<clock||target>scenario.duration)throw new RangeError('Replay clock must advance within fixture bounds');
    while(clock<target){
      clock+=1;
      while(events[cursor]?.time===clock&&events[cursor].type==='heartbeat')process(events[cursor++]);
      checkOutages();
      while(events[cursor]?.time===clock)process(events[cursor++]);
      checkBlockage();
    }
    return snapshot();
  }
  function acknowledge(key){
    const item=alerts.get(key);
    if(!item||item.state!=='open')return false;
    item.state='acknowledged';item.acknowledged=clock;item.updated=clock;
    log('acknowledged',item.zone,'Acknowledged in this simulation. Acknowledgement is not resolution or dispatch.');
    return true;
  }
  function snapshot(){
    return clone({clock,devices,zones,alerts:[...alerts.values()].sort((a,b)=>b.opened-a.opened),history:[...history].reverse()});
  }
  advance(0);
  return Object.freeze({advance,snapshot,acknowledge});
}
