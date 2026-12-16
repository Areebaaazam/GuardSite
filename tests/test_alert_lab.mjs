import test from 'node:test';
import assert from 'node:assert/strict';
import {createReplay,SCENARIOS,POLICY,DEVICES} from '../demo/alerts/engine.mjs';
const groups=(s,kind)=>s.alerts.filter(a=>a.type===kind);
const fixture=(duration,events)=>({duration,events});
const event=(time,type,device,extras={})=>({time,type,device,...extras});
function live(to,id='CAM-A03'){return Array.from({length:Math.floor(to/30)},(_,n)=>event((n+1)*30,'heartbeat',id));}

test('warning and ten-minute escalation each fire once at their exact thresholds, with exact zone and route',()=>{
  const r=createReplay(SCENARIOS.blockage);
  assert.equal(groups(r.advance(179),'blockage').length,0);
  const warn=groups(r.advance(180),'blockage');
  assert.equal(warn.length,1);assert.equal(warn[0].priority,'warning');assert.equal(warn[0].opened,180);
  assert.equal(warn[0].zone,'A-03');assert.deepEqual(warn[0].route,['Shift supervisor']);
  assert.equal(groups(r.advance(599),'blockage').length,1);
  const ten=groups(r.advance(600),'blockage');
  assert.equal(ten.length,2);assert.equal(ten[0].priority,'escalated');assert.equal(ten[0].opened,600);
  assert.equal(groups(r.advance(660),'blockage').length,2);
  assert(groups(r.advance(690),'blockage').every(a=>a.state==='resolved'));
});

test('fresh clear, including at the exact deadline, prevents escalation',()=>{
  const r=createReplay(SCENARIOS.earlyClear);
  assert.equal(groups(r.advance(r.snapshot().clock+POLICY.warning),'blockage')[0].state,'open');
  assert.equal(groups(r.advance(660),'blockage').length,1);
  assert.equal(groups(r.snapshot(),'blockage')[0].state,'resolved');
  const atDeadline=createReplay(fixture(600,[event(0,'blocked','CAM-A03'),...live(600),event(600,'clear','CAM-A03')]));
  assert(!groups(atDeadline.advance(600),'blockage').some(a=>a.priority==='escalated'));
});

test('outage before 10 minutes interrupts condition; heartbeat alone does not restore evidence; fresh observation restarts timer',()=>{
  const r=createReplay(SCENARIOS.interrupted);
  let s=r.advance(570);
  assert.equal(s.devices['CAM-A03'].online,false);
  assert.equal(groups(s,'outage')[0].zone,'A-03');
  assert.equal(s.zones['A-03'].interrupted,true);
  assert(s.zones['A-03'].blocked);assert.equal(s.zones['A-03'].since,null);
  s=r.advance(600);assert(!groups(s,'blockage').some(a=>a.priority==='escalated'));
  s=r.advance(690);
  assert(s.devices['CAM-A03'].online);assert(s.zones['A-03'].interrupted);
  assert(groups(s,'outage').every(a=>a.state==='resolved'));
  s=r.advance(720);assert.equal(s.zones['A-03'].since,720);
});

test('a stale observation at the heartbeat deadline cannot prove clear, and simultaneous genuine heartbeat is accepted',()=>{
  const stopped=createReplay(fixture(60,[event(0,'blocked','CAM-A03'),event(60,'clear','CAM-A03')]));
  let s=stopped.advance(60);
  assert(s.zones['A-03'].blocked);assert(s.zones['A-03'].interrupted);assert(s.history.some(e=>e.type==='suppressed'));
  const restored=createReplay(fixture(60,[event(0,'blocked','CAM-A03'),event(60,'clear','CAM-A03'),event(60,'heartbeat','CAM-A03')]));
  s=restored.advance(60);
  assert(!s.zones['A-03'].blocked);assert(s.devices['CAM-A03'].online);
  assert(groups(s,'outage').every(a=>a.zone!=='A-03'));
});

test('collapse candidate is an immediate human check and never a medical assertion',()=>{
  const r=createReplay(SCENARIOS.response);
  assert.equal(groups(r.advance(44),'collapse').length,0);
  const [a]=groups(r.advance(45),'collapse');
  assert.equal(a.opened,45);assert.equal(a.priority,'urgent');assert.equal(a.zone,'M-04');
  assert.match(a.text,/welfare check/i);assert.match(a.evidence[0],/Not a diagnosis/);
});

test('freezer manual call works in fixtures without optional audio, and opted-in event deduplicates',()=>{
  const r=createReplay(SCENARIOS.response);
  const [a]=groups(r.advance(95),'freezer');
  assert.equal(a.priority,'urgent');assert.equal(a.zone,'F-01');assert.equal(a.evidence[0],'Inside call switch');
  const list=groups(r.advance(115),'freezer');
  assert.equal(list.length,1);assert.equal(list[0].evidence.length,2);
  const optedOut=createReplay(fixture(31,[event(10,'edge_help','PANEL-F01',{optIn:false}),event(30,'inside_release','PANEL-F01')]));
  const s=optedOut.advance(31);
  assert.equal(groups(s,'freezer').length,0);assert(s.history.some(x=>x.type==='ignored'));assert(s.history.some(x=>/mechanical/.test(x.text)));
});

test('ack stays distinct from clear and a later escalation is still independently open',()=>{
  const r=createReplay(SCENARIOS.blockage);let [w]=groups(r.advance(181),'blockage');
  assert(r.acknowledge(w.key));assert(!r.acknowledge(w.key));assert(!r.acknowledge('unknown'));
  assert.equal(groups(r.snapshot(),'blockage')[0].state,'acknowledged');
  [w]=groups(r.advance(600),'blockage');
  assert.equal(w.state,'open');assert.equal(w.priority,'escalated');
});

test('routing captures panel and camera outage independently and omits false safe claims',()=>{
  const s=createReplay(SCENARIOS.response).advance(300);
  const a=groups(s,'outage');assert.deepEqual(a.map(o=>o.zone),['F-01','D-02']);
  assert(a.every(o=>o.route.includes('Site maintenance')));
  assert(a.every(o=>o.evidence[0].includes('do not infer a safe zone')));
});

test('skipping time is deterministic and snapshots cannot mutate state',()=>{
  const one=createReplay(SCENARIOS.response);
  const n=createReplay(SCENARIOS.response);
  for(let i=1;i<=510;i+=1)n.advance(i);
  const direct=one.advance(510);assert.deepEqual(direct,n.snapshot());
  direct.alerts.length=0;assert(n.snapshot().alerts.length);assert(one.snapshot().alerts.length);
  assert.throws(()=>one.advance(50),RangeError);assert.throws(()=>one.advance(511),RangeError);
  assert.throws(()=>createReplay(fixture(10,[event(0,'manual_call','CAM-A03')])),TypeError);
  assert.throws(()=>createReplay(fixture(10,[event(0,'unknown','CAM-A03')])),TypeError);
  assert.equal(Object.keys(DEVICES).length,4);
});
