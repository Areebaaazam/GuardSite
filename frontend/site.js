"use strict";
const $=(s,ctx=document)=>ctx.querySelector(s), $$=(s,ctx=document)=>[...ctx.querySelectorAll(s)];
const e=v=>String(v??"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#39;");
const status=x=>'<span class="status '+e(x)+'">'+e(String(x||"").replaceAll("_"," "))+'</span>';
const title=(n,k,d,act="")=>'<div class="hero"><div><span class="kicker">'+e(k)+'</span><h1>'+e(n)+'</h1><p>'+e(d)+'</p></div>'+act+'</div>';
const button=(label,attrs="",cls="")=>'<button class="'+cls+'" type="button" '+attrs+'>'+e(label)+'</button>';
const names={overview:"Overview",workspace:"Inspection",incidents:"Review queue",sites:"Sites & policies",inventory:"Inventory",evaluation:"Evaluation",models:"System"};
const mode={"construction":"Construction","warehouse":"Warehouse","industrial":"Industrial"};
const steps=["Primary inspector","Independent verifier","Safety & policy","Contradiction check","Adjudication","Final report"];
const empty=msg=>'<div class="empty">'+e(msg)+'</div>';
const datetime=s=>new Date(s).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"});
const blankState=()=>({page:"overview",demo:false,user:null,sites:[],runs:[],inspection:null,selected:null,frame:null,integrity:null,records:[],siteChoice:"",zonePoints:[],draw:false,batchMode:false,batch:null,batchHistory:[],intakeBusy:false});
let state=blankState();
let showRegister=false,socket=null,retimer=null,noticeTimer=null,stream=null,shot=null,trackingEpoch=0;
let viewReference=null, viewEpoch=0, viewRequests=new AbortController(), evaluationURL=null, logoutReference=null;
const sessionEvent="sg-session-change";
class StaleView extends Error {}
function requireView(epoch){if(epoch!==viewEpoch)throw new StaleView();}
function notice(msg){const t=$("#toast"); t.textContent=msg;t.hidden=false;clearTimeout(noticeTimer);noticeTimer=setTimeout(()=>t.hidden=true,5000);}
function fail(err){if(!(err instanceof StaleView)&&err?.name!=="AbortError")notice(err.message);}
function setAuthLocked(yes){for(const el of $$("#authForm input,#authForm button"))if(el.id!=="retryLogout")el.disabled=yes;}
function resetView(){
  if(state.batch){state.batch.cancel=true;for(const item of state.batch.items)item.file=null;}
  viewEpoch++;viewRequests.abort();viewRequests=new AbortController();
  stopCamera();stopTracking();state=blankState();viewReference=null;
  if(evaluationURL){URL.revokeObjectURL(evaluationURL);evaluationURL=null;}
  $("#main").replaceChildren();$("#userTag").textContent="";$("#crumb").textContent="Overview";
  $("#authForm").reset();if(showRegister)authMode();
  clearTimeout(noticeTimer);$("#toast").textContent="";$("#toast").hidden=true;
  display(false);
}
function announceSessionChange(){try{localStorage.setItem(sessionEvent,crypto.randomUUID());}catch{/* API view binding remains active */}}
window.addEventListener("storage",ev=>{
  if(ev.key!==sessionEvent)return;
  resetView();logoutReference=null;$("#retryLogout").hidden=true;setAuthLocked(false);
  notice("This browser session changed in another tab. Sign in again.");
});
window.addEventListener("pagehide",()=>{resetView();$("#retryLogout").hidden=!logoutReference;setAuthLocked(Boolean(logoutReference));});
window.addEventListener("focus",async()=>{if(viewReference)try{await api("/auth/me");}catch(err){fail(err);}});
async function api(path,opts={}){
  const epoch=viewEpoch;
  const authPath=["/auth/login","/auth/register","/auth/me"].includes(path);
  if(!viewReference&&!authPath)throw new StaleView();
  const headers={...opts.headers};
  if(viewReference)headers["X-Siteguards-View"]=viewReference;
  if(opts.body && !(opts.body instanceof FormData) && typeof opts.body!=="string"){headers["Content-Type"]="application/json";opts.body=JSON.stringify(opts.body);}
  const {timeoutMs,...fetchOpts}=opts;
  const signal=timeoutMs?AbortSignal.any([viewRequests.signal,AbortSignal.timeout(timeoutMs)]):viewRequests.signal;
  const r=await fetch("/api"+path,{...fetchOpts,headers,signal,cache:"no-store"});const body=await r.json().catch(()=>({}));
  requireView(epoch);
  if(!r.ok){
    if(viewReference&&(r.status===401||body.code==="session_changed")){
      resetView();notice("Your session ended. Sign in again.");throw new StaleView();
    }
    let detail=body.detail;if(Array.isArray(detail))detail=detail.map(x=>x.msg).join("; ");throw Object.assign(Error(detail||"Request failed ("+r.status+")"),{httpStatus:r.status});
  }
  return body;
}
async function refresh(){const epoch=viewEpoch;const values=await Promise.all([api("/sites"),api("/inspections?demo="+state.demo)]);requireView(epoch);[state.sites,state.runs]=values;}
async function init(){setAuthLocked(true);try{const a=await api("/auth/me");await enter(a);}catch(err){if(!(err instanceof StaleView)&&err?.name!=="AbortError")resetView();}finally{if(!logoutReference)setAuthLocked(false);}}
function display(yes){$("#app").hidden=!yes;$("#login").hidden=yes;}
async function enter(a){
  resetView();
  if(!a.username||!a.view_token)throw Error("The server did not establish a browser session.");
  viewReference=a.view_token;state.user=a.username;
  const epoch=viewEpoch;
  try{await refresh();requireView(epoch);$("#userTag").textContent=a.username;go("overview");display(true);}
  catch(err){if(epoch===viewEpoch)resetView();throw err;}
}
function authMode(){showRegister=!showRegister;$("#authTitle").textContent=showRegister?"Create workspace":"Sign in";$("#authGo").textContent=showRegister?"Create workspace":"Sign in";$("#authMode").textContent=showRegister?"Back to sign in":"Create a new workspace";$("#authHelp").textContent=showRegister?"Your media and reports are private to this local account.":"Access your sites and inspection history.";$("#invite").hidden=!showRegister;$("#authForm input[name=password]").autocomplete=showRegister?"new-password":"current-password";}
$("#authMode").addEventListener("click",authMode);
$("#authForm").addEventListener("submit",async ev=>{
  ev.preventDefault();if(logoutReference)return;
  const f=new FormData(ev.currentTarget);setAuthLocked(true);
  try{const a=await api("/auth/"+(showRegister?"register":"login"),{method:"POST",headers:f.get("invite")?{"x-siteguards-invite":f.get("invite")}:undefined,body:{username:f.get("username"),password:f.get("password")}});announceSessionChange();await enter(a);}catch(err){fail(err);}finally{if(!logoutReference)setAuthLocked(false);}
});
async function signOut(){
  const reference=logoutReference||viewReference;
  if(!reference)return;
  resetView();logoutReference=reference;setAuthLocked(true);$("#retryLogout").hidden=true;
  const epoch=viewEpoch;
  try{
    const r=await fetch("/api/auth/logout",{method:"POST",headers:{"X-Siteguards-View":reference},cache:"no-store",signal:viewRequests.signal});
    requireView(epoch);
    const body=await r.json().catch(()=>({}));requireView(epoch);
    if(!r.ok&&body.code!=="session_changed")throw Error("Sign-out was not confirmed.");
    logoutReference=null;setAuthLocked(false);
    if(r.ok)announceSessionChange();
  }catch(err){
    if(epoch!==viewEpoch)return;
    $("#retryLogout").hidden=false;notice("Server sign-out was not confirmed. Workspace is locked; retry sign-out.");
  }
}
$("#logout").addEventListener("click",signOut);
$("#retryLogout").addEventListener("click",signOut);
$("#theme").addEventListener("click",()=>{const v=document.documentElement.dataset.theme==="dark"?"light":"dark";document.documentElement.dataset.theme=v;localStorage.setItem("sg-theme",v);});
if(["light","dark"].includes(localStorage.getItem("sg-theme")))document.documentElement.dataset.theme=localStorage.getItem("sg-theme");
$("#topNew").addEventListener("click",()=>{if(batchBusy())return notice("Finish or stop the batch before starting another inspection.");state.batchMode=false;state.batch=null;state.inspection=null;go("workspace");});
function stopCamera(){if(stream){stream.getTracks().forEach(t=>t.stop()); stream=null;}shot=null;}
function stopTracking(){trackingEpoch++;if(socket){socket.onmessage=socket.onclose=socket.onerror=null;socket.close();socket=null;}clearTimeout(retimer);retimer=null;}
function go(page){if(!state.user)return;if(batchBusy())return notice("Finish or stop the batch before leaving. You can sign out at any time.");if(page!=="workspace"){state.batchMode=false;state.batch=null;}stopCamera();if(page!=="workspace")stopTracking();state.page=page;render();if(page==="workspace"&&state.inspection&&["queued","running"].includes(state.inspection.state))track(state.inspection.id);window.scrollTo(0,0);}
function sitesOptions(selected=""){return state.sites.map(s=>'<option value="'+e(s.id)+'" '+(s.id===selected?"selected":"")+'>'+e(s.name)+" · "+e(mode[s.mode])+'</option>').join("");}
function bysite(id){return state.sites.find(x=>x.id===id);}
function render(){ if(!state.user)return; const m=$("#main"); $("#crumb").textContent=names[state.page]; for(const b of $$("[data-page]")) b.setAttribute("aria-current",b.dataset.page===state.page?"page":"false");
  const view={overview,workspace,incidents,sites,inventory,evaluation,models};
  m.innerHTML=view[state.page]();
  if(state.page==="incidents")loadReviews();
  if(state.page==="models")loadModels();
}
function overview(){
  const launched=state.runs.length;const total=k=>state.runs.reduce((a,r)=>a+Number(r.totals[k]||0),0);
  const stats=[["Inspections",launched],["Supported observations",total("supported")],["Contradicted claims",total("contradicted")],["Need human review",total("human_review")+total("insufficient_evidence")+total("partially_supported")]];
  return title("Inspection overview","01 / SITUATION REPORT","Review your latest evidence and distinguish agreement, contradictions, and unresolved findings.",
    '<div class="chip-row">'+button(state.demo?"See real uploads":"See synthetic runs",'data-cmd="toggleDemo"')+button("Run QR demo",'data-cmd="demo"',"primary")+"</div>")+
    (state.demo?'<div class="callout warn"><b>Synthetic runs only.</b> The sample image is generated; detector outputs are computed live. These totals exclude real uploads.</div>':'<div class="callout"><b>Real uploads only.</b> Synthetic demo runs never count in this view. Data reflects up to 100 recent inspections. Historical incomplete reports do not count toward finding totals.</div>')+
    '<div class="stats">'+stats.map(([label,n])=>'<div class="panel"><span class="mono muted">'+e(label)+'</span><strong>'+n+'</strong></div>').join("")+'</div>'+
    '<div class="panel"><div class="subhead"><h2>Recent inspections</h2><span class="tag">'+(state.demo?"DEMO DATA":"LOCAL DATA")+'</span></div>'+
    (launched?'<div class="table-scroll"><table class="table"><thead><tr><th>Evidence source</th><th>Site</th><th>State</th><th>Time</th></tr></thead><tbody>'+state.runs.map(r=>'<tr><td>'+button(r.filename,'data-run="'+e(r.id)+'"',"textbutton")+'</td><td>'+e(bysite(r.site)?.name||(r.demo?"Synthetic fixture":"Site"))+'</td><td>'+status(r.vision_report_complete===false?'degraded':r.state)+'</td><td>'+e(datetime(r.created))+'</td></tr>').join("")+'</tbody></table></div>':empty("No inspections yet. Create a site, upload media, or run the synthetic QR demo."))+'</div>';
}
function workspace(){
  if(state.batchMode==="history")return batchHistoryView();
  if(state.batchMode)return batchView();
  return state.inspection?resultView(state.inspection):
  title("New inspection","02 / EVIDENCE INTAKE","Start with an image or a short recorded clip. The verifier scans the source without seeing the primary conclusions.",
  '<div class="chip-row">'+button("Run synthetic QR demo",'data-cmd="demo"')+(state.sites.length?button("Recorded file batch",'data-cmd="batchStart"')+button("Saved batch records",'data-cmd="batchHistory"'):"")+'</div>')+
  (state.sites.length?
    '<form id="upForm" class="panel autoform"><div class="subhead"><h2>Source and site</h2><span class="tag">REAL UPLOAD</span></div>'+
    '<div class="inline"><label>Inspection site<select name="site_id" required>'+sitesOptions(state.siteChoice)+'</select></label><label>Zone name<input name="zone" maxlength="80" placeholder="Aisle 04" value="Unspecified"></label></div>'+
    '<div class="inline"><label>Source label<input name="source" maxlength="80" value="Upload"></label><label>Media (JPEG, PNG, MP4)<input name="file" type="file" accept="image/jpeg,image/png,video/mp4"></label></div>'+
    '<div class="chip-row">'+button("Start webcam preview",'data-cmd="camera"')+button("Capture snapshot",'data-cmd="capture" disabled')+button("Stop camera",'data-cmd="stopCamera" disabled')+'</div><video id="cam" class="cam" hidden playsinline autoplay muted></video><p id="shotState" class="muted padtop"></p>'+
    '<div class="callout">Files up to 40 MiB, clips up to 3 minutes. Video analysis uses sampled frames, not continuous monitoring. A webcam image is only uploaded after you choose Inspect.</div>'+
    '<h3>Compare a reported claim <small>(optional)</small></h3><label>Claim type<select name="type"><option value="none">None</option><option value="count">Exact object count in the first frame</option><option value="manual">Free-text note for human review</option></select></label>'+
    '<div id="countFields" class="inline" hidden><label>Detector class<input name="count_label" placeholder="person or qr"></label><label>Reported visible count<input name="count" type="number" min="0" max="1000"></label></div><label id="noteField" hidden>Original note<textarea name="note" placeholder="Will be stored as untrusted text, not a model instruction."></textarea></label>'+
    '<button class="primary" type="submit">Inspect evidence</button></form>':
    '<div class="panel"><h2>Create a site first</h2><p class="muted">An inspection inherits the site’s selected mode and internal policies.</p>'+button("Configure a site",'data-page="sites"',"primary")+'</div>');
}
// Owner-selected, bounded browser-session batch. The existing upload API is
// authoritative: never claim a report from a local queue or retry an uncertain POST.
const BATCH_LIMIT=8, FILE_BYTES=40*1024*1024, BATCH_BYTES=160*1024*1024;
const batchBusy=()=>Boolean(state.batch?.active);
const batchStateLabel={waiting:"Not uploaded",uploading:"Uploading",queued:"Queued",running:"Processing",complete:"Report ready",failed:"Inspection failed",rejected:"Upload rejected",stopped:"Not uploaded · stopped",unknown:"Outcome unconfirmed",unavailable:"Record unavailable"};
function batchView(){
 const b=state.batch;
 return title("Recorded file batch","02 / EVIDENCE INTAKE","Select recorded images or clips from this device. Each is inspected separately under its own snapshot of the selected site rules.",
  b?.active?"":button("Back to single inspection",'data-cmd="batchClose"'))+
  (!b?'<form id="batchForm" class="panel autoform"><h2>Batch source and site</h2>'+
   '<div class="inline"><label>Inspection site<select name="site_id" required>'+sitesOptions(state.siteChoice)+'</select></label><label>Zone name<input name="zone" maxlength="80" value="Unspecified"></label></div>'+
   '<label>Source label<input name="source" maxlength="80" value="Recorded file batch"></label>'+
   '<label>Recorded files (JPEG, PNG, MP4)<input required name="files" type="file" multiple accept="image/jpeg,image/png,video/mp4"></label>'+
   '<div class="callout">Select 2–8 files; up to 40 MiB each, 160 MiB total, 3 minutes per clip. One file is uploaded and inspected at a time. No shared claim, automated review, combined safety verdict or background upload. Keep this tab open.</div>'+
   '<button class="primary" type="submit">Start batch inspection</button></form>':
   '<section class="panel" id="batchResults"><div class="subhead"><h2>Batch progress</h2><span class="tag">'+(b.active?"IN PROGRESS":"FINISHED")+'</span></div>'+
   '<p role="status" aria-live="polite">'+e(b.items.filter(x=>!["waiting","uploading","queued","running"].includes(x.status)).length)+" / "+b.items.length+' settled. '+(b.cancel?"Stop requested. No further files will be sent.":"")+'</p>'+
   '<p class="muted">A ready report is not a safety clearance. Accepted inspections remain in your normal inspection history, including failures. Stop only prevents further uploads; it does not terminate or delete an accepted inspection. Leaving this view, refreshing or signing out discards unsent selections and the local summary. Recover accepted slots from Saved batch records; never retry an unconfirmed slot blindly.</p>'+
   (b.active?button("Stop remaining uploads",'data-cmd="batchStop" '+(b.cancel?"disabled":""),"quiet"):"")+
   '<div class="table-scroll"><table class="table"><thead><tr><th>File</th><th>Status</th><th>Details</th></tr></thead><tbody>'+
   b.items.map((x,i)=>'<tr data-batch-row="'+i+'"><td>'+e(x.name)+'</td><td>'+e(batchStateLabel[x.status]||"Unknown")+'</td><td>'+e(x.detail||"")+(x.id&&!b.active?' '+button("Open inspection",'data-run="'+e(x.id)+'"',"textbutton"):"")+'</td></tr>').join("")+
   '</tbody></table></div>'+(!b.active?button("Start another batch",'data-cmd="batchStart"',"primary")+button("Saved batch records",'data-cmd="batchHistory"'):"")+'</section>');
}
function batchHistoryView(){
 const groups=state.batchHistory;
 return title("Saved batch records","02 / EVIDENCE INTAKE","Recent accepted records from this workspace (up to 20 batches). These are not a background upload queue.",button("Back to single inspection",'data-cmd="batchClose"'))+
 '<div class="callout warn">A missing slot means no surviving accepted record was found. It may have been unsent, rejected, deleted or still arriving. Refresh records before making a new upload. No files are resumed automatically, and no group-level safety verdict is made.</div>'+
 button("Refresh saved records",'data-cmd="batchHistory"')+
 (groups.length?groups.map(b=>{
  const slots=new Map(b.records.map(r=>[r.position,r]));
  const rows=Array.from({length:b.count},(_,i)=>{
    const r=slots.get(i+1);
    const label=!r?"No accepted record found":r.state==="complete"&&r.vision_report_complete!==true?"Inspection failed":r.state==="delete_pending"?"Record unavailable":batchStateLabel[r.state]||"Unknown";
    return '<tr><td>'+e(i+1)+'</td><td>'+e(r?.filename||"—")+'</td><td>'+e(label)+'</td><td>'+(r&&r.state!=="delete_pending"?button("Open inspection",'data-run="'+e(r.id)+'"',"textbutton"):"")+'</td></tr>';
  }).join("");
  return '<section class="panel" data-saved-batch="'+e(b.id)+'"><div class="subhead"><h2>Batch '+e(b.id.slice(0,8))+'</h2><span class="tag">'+e(b.records.length)+' / '+e(b.count)+' surviving records</span></div><div class="table-scroll"><table class="table"><thead><tr><th>Slot</th><th>File</th><th>Status</th><th>Record</th></tr></thead><tbody>'+rows+'</tbody></table></div></section>';
 }).join(""):empty("No accepted batch records in this workspace."));
}
function renderBatch(b){
 if(state.batch!==b||!state.batchMode||state.page!=="workspace")return;
 const focused=document.activeElement?.dataset?.cmd==="batchStop";
 render();
 if(focused&&!b.cancel&&b.active)$('[data-cmd="batchStop"]')?.focus({preventScroll:true});
}
function discardRemaining(b){
 b.cancel=true;
 for(const x of b.items)if(x.status==="waiting"){x.status="stopped";x.detail="No upload was started.";x.file=null;}
 renderBatch(b);
}
async function runBatch(data){
 if(batchBusy()||state.intakeBusy)return;
 const files=data.getAll("files");
 if(files.length<2||files.length>BATCH_LIMIT||files.some(f=>!f.size||f.size>FILE_BYTES)||files.reduce((n,f)=>n+f.size,0)>BATCH_BYTES)
   throw Error("Select 2–8 non-empty files, each at most 40 MiB and 160 MiB total.");
 const options={site_id:data.get("site_id"),zone:data.get("zone"),source:data.get("source")};
 const epoch=viewEpoch,b={id:crypto.randomUUID().replaceAll("-",""),active:true,cancel:false,items:files.map(f=>({name:f.name.slice(0,160),file:f,status:"waiting",detail:"",id:null}))};
 // No file references in application storage or on the server before its turn.
 files.length=0;data.delete("files");
 state.batch=b;state.demo=false;stopCamera();stopTracking();renderBatch(b);
 const active=()=>epoch===viewEpoch&&state.batch===b;
 try{
   for(const row of b.items){
     if(!active()||b.cancel)break;
     const payload=new FormData();
     for(const [key,value] of Object.entries(options))payload.set(key,value);
     payload.set("batch_id",b.id);payload.set("batch_count",String(b.items.length));payload.set("batch_position",String(b.items.indexOf(row)+1));
     payload.set("file",row.file);row.file=null;
     row.status="uploading";row.detail="Sending to the local inspection server.";renderBatch(b);
     try{
       const receipt=await api("/inspections",{method:"POST",body:payload,timeoutMs:120000});
       if(!active())return;
       if(typeof receipt.id!=="string"||!/^[a-f0-9]{32}$/.test(receipt.id))throw Error("The server did not return an inspection identifier.");
       row.id=receipt.id;
     }catch(err){
       if(!active())return;
       if([400,413,415,422].includes(err?.httpStatus)){row.status="rejected";row.detail=err.message;renderBatch(b);continue;}
       row.status="unknown";row.detail="Upload outcome could not be established. Check Saved batch records and inspection history before retrying. "+(err.httpStatus?err.message:"");
       discardRemaining(b);break;
     }finally{payload.delete("file");}
     if(!active())return;
     const deadline=performance.now()+600000;
     try{
       while(active()){
         if(performance.now()>=deadline)throw Error("Inspection confirmation timed out.");
         const result=await api("/inspections/"+row.id,{timeoutMs:20000});
         if(!active())return;
         if(result.id!==row.id)throw Error("Inspection identifier changed.");
         if(result.state==="complete"){
           row.status=result.vision_report_complete===true?"complete":"failed";
           row.detail=row.status==="complete"?"Both observation passes completed. Review the report.":"Vision report is incomplete; no completed finding is asserted.";
           break;
         }
         if(result.state==="failed"){row.status="failed";row.detail=result.error||"No completed report.";break;}
         if(result.state==="delete_pending"){row.status="unavailable";row.name="Record being removed";row.detail="Private content hidden.";break;}
         if(!["queued","running"].includes(result.state))throw Error("Unknown inspection state.");
         const detail=result.message||"Waiting for processing.";
         if(row.status!==result.state||row.detail!==detail){row.status=result.state;row.detail=detail;renderBatch(b);}
         await new Promise(resolve=>setTimeout(resolve,750));
       }
     }catch(err){
       if(!active())return;
       row.status="unknown";row.detail="Inspection status could not be established. Open its record or check history before retrying.";
       discardRemaining(b);break;
     }
     if(!active())return;
     renderBatch(b);
   }
 }finally{
   for(const row of b.items)row.file=null;
   if(active()){
     for(const row of b.items)if(row.status==="waiting"){row.status="stopped";row.detail="No upload was started.";}
     b.active=false;renderBatch(b);
     try{await refresh();}catch(err){fail(err);}
   }
 }
}
function reviewForm(r,f){
 const saved=(r.human_reviews||[]).find(q=>q.finding===f.id);
 const modes=[["open","Open"],["acknowledged","Acknowledged (not resolved)"],["reviewed","Reviewed"],["resolved","Resolution recorded"]];
 return '<p class="muted">Acknowledgement records a human response to evidence; it does not establish clearance or dispatch. Resolution is an operator-recorded decision, not a safety certification.</p>'+
 (saved?'<div class="callout" id="savedReview">Saved: '+status(saved.status)+' · Revision '+e(saved.revision)+' · '+e(datetime(saved.updated))+'</div>':'<p class="muted" id="savedReview">No human review saved for this finding.</p>')+
 '<form id="reviewForm" data-id="'+e(f.id)+'"><input type="hidden" name="revision" value="'+e(saved?.revision||0)+'"><label>Status<select name="status">'+modes.map(([value,label])=>'<option value="'+value+'" '+(value===(saved?.status||"open")?"selected":"")+'>'+e(label)+'</option>').join("")+'</select></label><label>Reviewer alias<input name="assignee" maxlength="80" value="'+e(saved?.assignee||"")+'"></label><label>Evidence and corrective action notes<textarea name="note" required maxlength="1400">'+e(saved?.note||"")+'</textarea></label><div class="actions"><button class="primary" type="submit">Save to review queue</button>'+button("Reload saved review",'data-cmd="reloadReview"')+'</div></form>';
}
function incompleteReview(r,f){
 const saved=(r.human_reviews||[]).find(q=>q.finding===f?.id);
 return '<div role="alert" class="callout warn"><b>Historical incomplete evidence · read-only.</b><p>New review decisions are blocked because vision processing did not complete. Correct the detectors and re-upload the source. Existing saved decisions are historical records only and do not establish safety, clearance or dispatch.</p></div>'+
 (saved?'<div class="finding"><b>Prior saved decision (historical)</b><p>'+status(saved.status)+' · Revision '+e(saved.revision)+' · '+e(datetime(saved.updated))+'</p><p>'+e(saved.note)+'</p><small>'+e(saved.assignee||"Unassigned")+'</small></div>':'<p class="muted">No prior review saved for this finding.</p>');
}
function resultView(r){
 if(r.state==="delete_pending")return title("Inspection removal pending","02 / RETENTION","Private content is hidden while permanent removal is pending. If storage is unavailable, retry when it is accessible.")+
  '<section class="panel"><div role="alert" class="callout warn">Removal cannot be undone once the server records the request. Previously downloaded copies or backups cannot be erased here.</div>'+button("Retry permanent removal",'data-cmd="deleteRecord"')+'</section>';
 const ready=r.state==="complete"&&!!r.report;
 const legacyIncomplete=ready&&r.vision_report_complete===false;
 const f=ready?(r.report.findings.find(x=>x.id===state.selected)||r.report.findings[0]):null;
 if(f&&!state.selected)state.selected=f.id;
 const frame=(r.frames||[]).find(x=>x.id===state.frame)||(r.frames||[]).find(x=>x.id===f?.evidence?.[0]?.frame_id)||(r.frames||[])[0];
 const retained=r.retention_state==="retained";
 const src=retained?(frame?.url || (r.mime!=="video/mp4"?r.original_url:null)):null;
 const rev=f&&!r.demo&&!legacyIncomplete;
 const overlays=(f?.evidence||[]).filter(x=>x.frame_id===frame?.id&&Array.isArray(x.box)).map((x,i)=>{
   const [a,b,c,d]=x.box;
   return '<div class="target '+(i%2?"alt":"")+'" style="left:'+(a*100)+'%;top:'+(b*100)+'%;width:'+((c-a)*100)+'%;height:'+((d-b)*100)+'%"><span>'+e(x.label)+'</span></div>';
 }).join("");
 const media=annotated=>src?'<div class="media-board" '+(annotated?'id="evidenceBoard"':"")+'><img src="'+e(src)+'" alt="'+(annotated?"Evidence with selected observation overlays":"Unannotated evidence frame")+'">'+(annotated?overlays+(state.draw?state.zonePoints.map(([x,y])=>'<i class="target alt" style="left:'+(x*100)+'%;top:'+(y*100)+'%;width:6px;height:6px"></i>').join(""):""):"")+'</div>':(retained?"Evidence will appear after decoding.":"Evidence media is unavailable after a retention removal request.");
 const filters=(r.frames||[]).map(x=>'<option '+(x.id===frame?.id?"selected":"")+' value="'+e(x.id)+'">'+e("Frame "+x.number+" · "+x.timestamp+" s")+'</option>').join("");
 return title(r.demo?"Synthetic QR inspection":"Inspection detail","02 / EVIDENCE WORKSPACE",r.filename+' · '+r.source+' · '+r.zone,
 button("New inspection",'data-cmd="new"'))+
 (r.demo?'<div class="callout warn"><b>Synthetic fixture.</b> The aisle image is synthetic and a deliberate zero-QR claim is supplied. Both QR detector passes process actual image pixels.</div>':'')+
 (r.duplicate_of?'<div class="callout">A prior inspection used the same SHA-256. This run is recorded separately; no incidents were duplicated automatically.</div>':'')+
 (r.error?'<div class="callout warn" role="alert">'+e(r.error)+'</div>':'')+
 (legacyIncomplete?'<div class="callout warn" role="alert"><b>Historical report: incomplete vision processing.</b> Findings below are retained for investigation, not validated conclusions. Review editing, inventory, evaluation, PDF and CSV are unavailable. Re-upload the source after correcting the detectors.</div>':'')+
 (!retained?'<div class="callout warn" role="status"><b>'+e(r.retention_state==="purged"?"Evidence media removed":"Evidence removal pending")+'</b><p>Original and frame access is blocked. Report metadata, findings, QR payloads and human review notes remain stored; this is not full-record erasure or secure disk wiping. JSON remains available and records the retention state.</p></div>':'')+
 '<div class="panel"><div class="subhead"><h2>'+e(r.message||"Processing source")+'</h2>'+status(r.state)+'</div><div class="steps">'+steps.map((n,i)=>'<span class="'+(r.idx===i?"active":"")+'">'+e((i+1)+" / "+n)+'</span>').join("")+'</div></div>'+
 '<div class="grid2 padtop"><section class="panel"><div class="subhead"><h2>Visual evidence</h2>'+(retained?'<a href="'+e(r.original_url)+'" target="_blank" rel="noopener">Open original</a>':'')+'</div>'+
 (retained&&filters?'<label>Evidence frame<select id="frameSelect">'+filters+'</select></label>':'')+
 '<div class="twoFrames"><div><div class="frame-label">ORIGINAL FRAME</div><div class="evidence">'+media(false)+'</div></div><div><div class="frame-label">SELECTED EVIDENCE</div><div class="evidence">'+media(true)+'</div></div></div>'+
 (f?.evidence?.length?'<div class="padtop">'+f.evidence.map(ev=>'<div class="meta">'+e(ev.provider+" / "+ev.label+" / "+ev.timestamp+" s")+'</div>').join("")+'</div>':'')+
 (retained&&!r.demo&&frame?'<div class="chip-row padtop">'+button(state.draw?"Cancel zone draw":"Draw a restricted zone",'data-cmd="drawZone"')+(state.draw?button("Save polygon ("+state.zonePoints.length+")",'data-cmd="saveZone" '+(state.zonePoints.length<3?"disabled":""),"primary"):"")+'</div>'+(state.draw?'<small>Click 3 or more corners on the selected evidence frame. Use the textarea on Sites for keyboard entry. Applies to future inspections for this camera view.</small>':''):"")+
 '<p class="meta padtop">Original SHA-256 / '+e(r.sha)+'</p>'+
 (retained&&["complete","failed"].includes(r.state)?'<div class="padtop">'+button("Verify stored evidence",'data-cmd="integrity"')+
 (state.integrity?.id===r.id?'<div role="status" class="callout '+(state.integrity.result.status==="verified"?"":"warn")+'"><b>'+e(state.integrity.result.status==="verified"?"Stored evidence hashes matched":"Evidence needs attention")+'</b><p>'+e(state.integrity.result.scope)+'</p><p>'+e(state.integrity.result.checked_at)+'</p><ul>'+state.integrity.result.files.map(file=>'<li>'+e(file.id==="original"?"Original source":"Frame "+file.id.slice(0,8))+' · '+e(file.status)+'</li>').join("")+'</ul></div>':'<small> Compare actual stored bytes with the recorded SHA-256 digests.</small>')+'</div>':"")+
 (["complete","failed"].includes(r.state)?'<div class="padtop">'+button("Delete entire inspection record",'data-cmd="deleteRecord"')+'<p class="muted">Removes this inspection’s stored media, report, claim, reviews and content-bearing history. Keeps only an opaque deletion marker. Separate site rules, expected inventory, independent copies and backups are outside this operation.</p></div>':"")+
 (["complete","failed"].includes(r.state)&&r.retention_state!=="purged"?'<div class="padtop">'+button(retained?"Remove stored evidence media":"Retry evidence removal",'data-cmd="purgeMedia"')+'<p class="muted">Removes source and derivatives, but retains the report and review records. Export anything needed before removing evidence.</p></div>':"")+'</section>'+
 '<section class="panel"><div class="subhead"><h2>Findings</h2><span class="tag">'+(ready?r.report.findings.length:0)+' RECORDED</span></div>'+
 (ready?'<div class="findings-scroll">'+(r.report.findings.length?r.report.findings.map(q=>'<article class="finding" aria-selected="'+(q.id===f?.id)+'"><div class="chip-row">'+status(q.status)+(q.severity?'<span class="severity">'+e(q.severity)+'</span>':'')+'</div><h3>'+e(q.label.replaceAll("_"," "))+'</h3><p>'+e(q.final)+'</p>'+button("Show this evidence",'data-finding="'+e(q.id)+'"',"quiet")+'</article>').join(""):empty("No localized findings. This does not show that the area is safe."))+'</div>':empty(r.state==="failed"?"Inspection failed. No findings or report were produced. Correct the error above and re-upload to retry.":"Findings appear when processing completes."))+'</section></div>'+
 (ready?'<div class="panel padtop"><div class="subhead"><h2>Agent execution</h2><span class="tag">ACTUAL RUN</span></div>'+r.report.notices.map(n=>'<div class="callout warn">'+e(n)+'</div>').join("")+
 '<div class="agentlist">'+r.report.agents.map(a=>'<article class="agent">'+status(a.status)+' <small>'+e(a.ms)+" ms</small><b>"+e(a.name)+'</b><p>'+e(a.summary)+'</p><small>'+e(a.providers.join(" · "))+'</small>'+(a.errors||[]).map(x=>'<p role="alert">'+e(x)+'</p>').join("")+'</article>').join("")+'</div></div>'+
 '<div class="grid2 padtop"><section class="panel"><h2>Inspection report</h2><p class="muted">'+e(r.report.statement)+'</p>'+(f?'<p><b>Before:</b> '+e(f.initial)+'</p><p><b>After:</b> '+e(f.final)+'</p>':'')+
 (f?.policy?'<p><b>Internal rule:</b> '+e(f.policy.name+" v"+f.policy.version)+" · "+e(f.policy.reference)+'</p>':'')+
 '<div class="actions">'+(retained&&!legacyIncomplete?["pdf","csv","json"]:["json"]).map(fmt=>'<a class="button" href="/api/inspections/'+e(r.id)+'/export.'+fmt+'">'+fmt.toUpperCase()+'</a>').join("")+'</div>'+
 '<details class="padtop" id="history"><summary>Review history</summary><div class="audit"></div></details></section>'+
 '<section class="panel"><h2>Human review</h2>'+(legacyIncomplete?incompleteReview(r,f):rev?reviewForm(r,f):empty(r.demo?"Synthetic findings cannot write to the real incident queue.":"Select a finding to create a review."))+'</section></div>':'');
}
function sites(){const sel=bysite(state.siteChoice)||state.sites[0];if(sel)state.siteChoice=sel.id;
 return title("Sites & policies","03 / OPERATING CONTEXT","Make site rules explicit. Each inspection records its own policy version and internal reference.")+
 '<div class="grid2"><section class="panel"><h2>Create inspection site</h2><form id="siteForm"><label>Name<input required name="name" maxlength="100" placeholder="North warehouse"></label><label>Mode<select name="mode">'+Object.entries(mode).map(([k,v])=>'<option value="'+k+'">'+e(v)+'</option>').join("")+'</select></label><button class="primary" type="submit">Create site</button></form></section>'+
 '<section class="panel"><h2>Site-specific rules</h2>'+(sel?'<label>Site<select id="siteChoice">'+sitesOptions(state.siteChoice)+'</select></label><form id="ruleForm"><label>Rules JSON (helmet or restricted_zone)<textarea name="rules" rows="7">'+e(JSON.stringify(sel.rules.map(({recorded,version,...x})=>x),null,2))+'</textarea></label><p class="muted">A zone polygon uses normalized [x, y] points. Draw it on an inspected frame, or enter it here. Coordinates are not metres.</p><button class="primary" type="submit">Save rule version</button></form>':empty("Create a site to define rules."))+'</section></div>';
}
function incidents(){return title("Review queue","04 / OPERATOR DECISIONS","Only findings a person deliberately saves appear here. Acknowledgement is not clearance or dispatch; resolution is an operator decision. No automatic enforcement.")+'<div class="panel" id="reviews">'+empty("Loading review queue…")+'</div>';}
async function loadReviews(){const box=$("#reviews");try{const rows=await api("/incidents");if(!box?.isConnected)return;box.innerHTML=rows.length?'<div class="table-scroll"><table class="table"><thead><tr><th>Inspection / finding</th><th>Status</th><th>Review note</th><th>Reviewer</th><th>Updated</th><th>Revision</th></tr></thead><tbody>'+rows.map(i=>'<tr><td>'+button(i.inspection_id.slice(0,8)+" · "+i.finding_label.replaceAll("_"," "),'data-run="'+e(i.inspection_id)+'" data-review-finding="'+e(i.finding)+'"',"textbutton")+'</td><td>'+status(i.status)+(i.review_read_only?'<div class="callout warn"><b>Historical incomplete evidence · read-only</b><p>Prior decision only; not clearance.</p></div>':'')+'</td><td>'+e(i.note)+'</td><td>'+e(i.assignee||"Unassigned")+'</td><td>'+e(datetime(i.updated))+'</td><td>'+e(i.revision)+'</td></tr>').join("")+'</tbody></table></div>':empty("No saved human reviews.");}catch(err){if(box?.isConnected)box.textContent=err.message;}}
function inventory(){
 return title("Inventory reconciliation","05 / VISIBLE RECORDS","Compare confirmed QR scans with your expected inventory, without calling unobserved items missing.")+
 '<div class="grid2"><section class="panel"><h2>Import expected items</h2>'+(state.sites.length?'<form id="inventoryForm"><label>Site<select name="site_id">'+sitesOptions(state.siteChoice)+'</select></label><label>CSV file<input name="csv" type="file" accept=".csv,text/csv" required></label><p class="muted">Columns: identifier, location, expected. Up to 1,000 rows. Repeated imports update matching identifiers.</p><button class="primary" type="submit">Import CSV</button></form>':empty("Create a site first."))+'</section>'+
 '<section class="panel"><h2>Compare an inspection</h2><label>Inspection<select id="invRun"><option value="">Choose an inspection</option>'+state.runs.filter(x=>x.state==="complete"&&x.vision_report_complete!==false).map(x=>'<option value="'+e(x.id)+'">'+e(x.filename)+(x.demo?" [demo]":"")+'</option>').join("")+'</select></label><div id="invResult">'+empty("Choose a completed inspection.")+'</div></section></div>';
}
function evaluation(){return title("Research evaluation","06 / COMPARATIVE MEASUREMENT","Compare first-pass localization to two-pass matches using your own exhaustively labeled frames.")+
 '<div class="panel autoform"><form id="evalForm"><label>Completed inspection<select name="inspection_id" required><option value="">Select completed run</option>'+state.runs.filter(x=>x.state==="complete"&&x.vision_report_complete!==false).map(x=>'<option value="'+e(x.id)+'">'+e(x.filename)+(x.demo?" [synthetic]":"")+'</option>').join("")+'</select></label><label>Ground truth JSON<textarea required name="truth" rows="9" placeholder="Paste your annotated frames JSON" ></textarea></label><p class="muted">Boxes are [left, top, right, bottom], normalized. Only supplied frames are evaluated. Manual labels must include every instance for the evaluated classes. Optional class_scope limits scoring to listed classes (e.g. [&quot;qr&quot;]); omit it to score all classes. For exact QR identity, set require_qr_identifier to true and give every QR object its intended identifier. Use an empty objects list only for an exhaustively labeled negative frame.</p><button type="submit" class="primary">Compute and export metrics</button></form><div id="evalResult" class="padtop"></div></div>';}
function models(){return title("System & capabilities","07 / RUNTIME STATUS","The local runtime works offline after dependencies install. Supported visual classes depend on the models you configure.")+
 '<div class="panel" id="modelBody">'+empty("Loading runtime status…")+'</div>'+
 '<div class="panel"><h2>Unavailable in this prototype</h2><p class="muted">RTSP ingestion, cross-camera tracking, unattended alerts, hosted multi-user tenancy, and semantic VLM report auditing are not enabled. Camera preview only uses this browser’s webcam with your permission, and does not capture automatically.</p><a href="/docs" target="_blank" rel="noopener">Open API documentation</a></div>';}
async function loadModels(){const el=$("#modelBody");try{const m=await api("/health");if(!el?.isConnected)return;el.innerHTML='<div class="subhead"><h2>Detector registry</h2>'+status(m.local_vision)+'</div>'+
 Object.entries({...m.capabilities.bundled,...m.capabilities.optional}).map(([k,v])=>'<div class="finding"><b>'+e(k.replaceAll("_"," "))+'</b><p>'+e(typeof v==="boolean"?(v?"Configured; validated during run":"Not configured"):v)+'</p></div>').join("")+
 '<p class="muted">Not inferred: '+e(m.capabilities.unsupported.join("; "))+'</p>';}catch(err){if(el?.isConnected)el.textContent=err.message;}}
async function openRun(id,finding=null){if(batchBusy())return notice("Finish or stop the batch before opening an inspection.");const epoch=viewEpoch;stopTracking();const result=await api("/inspections/"+id);requireView(epoch);state.batchMode=false;state.batch=null;state.inspection=result;state.integrity=null;state.selected=result.report?.findings.some(q=>q.id===finding)?finding:null;state.frame=null;state.draw=false;state.zonePoints=[];go("workspace");}
function track(id){
 stopTracking();
 const epoch=viewEpoch, tracking=trackingEpoch;
 let busy=false;
 const active=()=>epoch===viewEpoch&&tracking===trackingEpoch&&state.page==="workspace"&&state.inspection?.id===id;
 const schedule=delay=>{if(active()&&!busy){clearTimeout(retimer);retimer=setTimeout(fallback,delay);}};
 async function fallback(){
   if(!active()||busy)return;
   busy=true;clearTimeout(retimer);retimer=null;
   try{
     const data=await api("/inspections/"+id);
     if(!active())return;
     state.inspection=data;
     // A terminal fetch is the one final render. Retire both websocket and
     // polling before enabling review controls, so close/error cannot schedule
     // a second result that replaces an operator's newly edited notes.
     const terminal=["complete","failed"].includes(data.state);
     if(terminal)stopTracking();
     render();
     if(terminal)await refresh();
   }catch(err){fail(err);}
   finally{busy=false;if(active())schedule(850);}
 }
 const protocol=location.protocol==="https:"?"wss:":"ws:";
 socket=new WebSocket(protocol+"//"+location.host+"/api/ws/"+id);
 socket.onmessage=ev=>{
   if(!active())return;
   const d=JSON.parse(ev.data);
   if(["complete","failed"].includes(d.state))void fallback();
   else if(!busy){state.inspection={...state.inspection,...d};render();}
 };
 socket.onclose=()=>schedule(350);
 socket.onerror=()=>schedule(500);
}
function parseCSV(raw){
 const rows=[];let row=[],value="",quoted=false;
 for(let i=0;i<raw.length;i++){const c=raw[i];if(c==='"'){if(quoted&&raw[i+1]==='"'){value+='"';i++;}else{quoted=!quoted;}}
 else if(c===","&&!quoted){row.push(value);value="";}
 else if((c==="\n"||c==="\r")&&!quoted){if(c==="\r"&&raw[i+1]==="\n")i++;row.push(value);rows.push(row);row=[];value="";}
 else value+=c;}
 if(quoted)throw Error("Unclosed CSV quote.");
 row.push(value);if(row.some(x=>x.trim()))rows.push(row);
 const hdr=(rows.shift()||[]).map(x=>x.trim().toLowerCase().replace(/^\uFEFF/,""));
 const [a,b,c]=["identifier","location","expected"].map(x=>hdr.indexOf(x)); if(Math.min(a,b,c)<0)throw Error("CSV needs identifier, location, expected headers.");
 return rows.filter(r=>r.some(v=>v.trim())).map(r=>{if(!/^\d+$/.test((r[c]||"").trim()))throw Error("Expected quantities must be whole numbers.");return {identifier:r[a],location:r[b],expected:Number(r[c])};});
}
document.addEventListener("click",async ev=>{
 if(!state.user)return;const epoch=viewEpoch;const x=ev.target.closest("button");const cmd=x?.dataset.cmd;
 try{
  if(x?.dataset.page){go(x.dataset.page);return;}
  if(x?.dataset.run){await openRun(x.dataset.run,x.dataset.reviewFinding||null);return;}
  if(x?.dataset.finding){state.selected=x.dataset.finding;state.frame=null;render();$(".finding[aria-selected=true]")?.scrollIntoView({block:"nearest"});return;}
  if(ev.target.closest("#evidenceBoard")&&state.draw){const b=$("#evidenceBoard").getBoundingClientRect();state.zonePoints.push([(ev.clientX-b.left)/b.width,(ev.clientY-b.top)/b.height].map(v=>Math.round(Math.max(0,Math.min(1,v))*10000)/10000));render();return;}
  if(ev.target.closest("#history summary")&&!$("#history").open){const box=$("#history .audit");const d=await api("/inspections/"+state.inspection.id+"/history");if(box.isConnected)box.innerHTML=d.map(a=>'<p>'+e(a.action.replaceAll("_"," ")+" · "+datetime(a.stamp)+(a.detail.status?" · "+a.detail.status:"")+(a.detail.revision?" · revision "+a.detail.revision:"")+(a.detail.note?" · "+a.detail.note:""))+'</p>').join("");}
  if(!cmd)return;
  if(cmd==="new"){if(batchBusy())return;state.batchMode=false;state.batch=null;state.inspection=null;go("workspace");}
  if(cmd==="batchStart"){if(batchBusy()||state.intakeBusy)return;state.batchMode=true;state.batch=null;state.inspection=null;stopCamera();stopTracking();render();}
  if(cmd==="batchHistory"){
    if(batchBusy()||state.intakeBusy)return;
    x.disabled=true;
    try{const groups=await api("/recorded-batches");requireView(epoch);if(!x.isConnected||state.page!=="workspace"||batchBusy()||state.intakeBusy)return;state.batchMode="history";state.batch=null;state.inspection=null;state.batchHistory=groups;stopCamera();stopTracking();render();}
    finally{if(x.isConnected)x.disabled=false;}
  }
  if(cmd==="batchClose"){if(batchBusy())return;state.batchMode=false;state.batch=null;render();}
  if(cmd==="batchStop"){if(batchBusy())discardRemaining(state.batch);}
  if(cmd==="toggleDemo"){state.demo=!state.demo;await refresh();render();}
  if(cmd==="purgeMedia"){
    const id=state.inspection?.id,user=state.user;
    if(!window.confirm("Permanently remove the stored original and evidence frame files for this inspection? Report metadata, findings, QR payloads and review notes will remain. This cannot be undone."))return;
    x.disabled=true;
    try {
      await api("/inspections/"+id+"/media",{method:"DELETE",body:{confirm:"PURGE_MEDIA"}});
      if(epoch===viewEpoch&&state.user===user&&state.inspection?.id===id){await openRun(id);await refresh();notice("Evidence media removed.");}
    } catch(error) {
      if(epoch===viewEpoch&&state.user===user&&state.inspection?.id===id)await openRun(id);
      throw error;
    }
  }
  if(cmd==="deleteRecord"){
    const id=state.inspection?.id,user=state.user;
    if(window.prompt("Permanently delete this inspection, its stored media, report, claim, reviews and content-bearing history? This cannot be undone; separate site records, copies and backups remain. Type DELETE INSPECTION to confirm.")!=="DELETE INSPECTION")return;
    // Hide the previously rendered private data before starting the operation.
    stopTracking();state.inspection={id,state:"delete_pending"};state.selected=null;state.frame=null;state.integrity=null;state.draw=false;state.zonePoints=[];
    if(evaluationURL){URL.revokeObjectURL(evaluationURL);evaluationURL=null;}
    state.runs=state.runs.filter(r=>r.id!==id);render();
    try {
      await api("/inspections/"+id,{method:"DELETE",body:{confirm:"DELETE_INSPECTION"}});
      if(epoch===viewEpoch&&state.user===user&&state.inspection?.id===id){
        state.inspection=null;await refresh();go("overview");notice("Inspection record deleted.");
      }
    } catch(error) {
      if(epoch===viewEpoch&&state.user===user&&state.inspection?.id===id){
        try{await openRun(id);await refresh();}catch{/* Keep private content hidden when state cannot be verified. */}
      }
      throw error;
    }
  }
  if(cmd==="reloadReview"){
    if(!window.confirm("Reload the saved review and discard unsaved changes to this form?"))return;
    await openRun(state.inspection.id,state.selected);
    notice("Saved review reloaded.");
  }
  if(cmd==="integrity"){
    const id=state.inspection?.id, user=state.user;x.disabled=true;
    const result=await api("/inspections/"+id+"/integrity");
    if(epoch!==viewEpoch||state.user!==user || state.inspection?.id!==id || state.page!=="workspace")return;
    state.integrity={id,result};render();
  }
  if(cmd==="demo"){if(batchBusy()||state.intakeBusy)return;state.intakeBusy=true;x.disabled=true;
    try{const r=await api("/demo",{method:"POST"});state.demo=true;await openRun(r.id);}
    finally{if(epoch===viewEpoch)state.intakeBusy=false;}
  }
  if(cmd==="camera"){
    if(!navigator.mediaDevices?.getUserMedia)throw Error("Webcam access requires HTTPS or localhost.");
    const v=$("#cam");const acquired=await navigator.mediaDevices.getUserMedia({video:true,audio:false});
    if(epoch!==viewEpoch||!v?.isConnected){acquired.getTracks().forEach(t=>t.stop());return;}
    stopCamera();stream=acquired;v.srcObject=stream;v.hidden=false;await v.play();requireView(epoch);if(!v.isConnected)return; $('[data-cmd="capture"]').disabled=false;$('[data-cmd="stopCamera"]').disabled=false;
  }
  if(cmd==="capture"){
    const v=$("#cam");if(!v?.videoWidth)throw Error("No live webcam image is available.");
    const c=document.createElement("canvas");c.width=v.videoWidth;c.height=v.videoHeight;c.getContext("2d").drawImage(v,0,0);
    const captured=await new Promise(resolve=>c.toBlob(resolve,"image/png"));requireView(epoch);if(!v.isConnected)return;shot=captured;
    $("#shotState").textContent="Snapshot ready. Select Inspect to upload it.";$("#upForm input[name=source]").value="Local webcam snapshot";
  }
  if(cmd==="stopCamera"){const copy=shot;stopCamera();shot=copy;const v=$("#cam");v.srcObject=null;v.hidden=true;$('[data-cmd="capture"]').disabled=true;x.disabled=true;}
  if(cmd==="drawZone"){state.draw=!state.draw;state.zonePoints=[];render();}
  if(cmd==="saveZone"){const r=state.inspection;const site=bysite(r.site)|| (await api("/sites")).find(s=>s.id===r.site);
    if(!site||state.zonePoints.length<3)throw Error("A saved site and three corners are required.");
    await api("/sites/"+site.id+"/rules",{method:"PUT",body:[...site.rules,{name:"Restricted zone · "+r.zone,kind:"restricted_zone",severity:"high",polygon:state.zonePoints,source_view:r.source,reference:"Manually traced in "+r.source+". Apply only to the same camera view."}]});
    state.draw=false;state.zonePoints=[];await refresh();render();notice("Zone saved for future inspections.");
  }
 }catch(err){fail(err);}finally{if(x?.isConnected&&["demo","integrity","purgeMedia"].includes(cmd))x.disabled=false;}
});
document.addEventListener("change",async ev=>{
 if(!state.user)return;const epoch=viewEpoch;const a=ev.target;
 if(a.name==="type"&&a.closest("#upForm")){$("#countFields").hidden=a.value!=="count";$("#noteField").hidden=a.value!=="manual";}
 if(a.id==="siteChoice"){state.siteChoice=a.value;render();}
 if(a.id==="frameSelect"){state.frame=a.value;state.zonePoints=[];render();}
 if(a.id==="invRun"){const o=$("#invResult");if(!a.value){o.innerHTML=empty("Choose a completed inspection.");return;}
  try{const selected=a.value;const d=await api("/inspections/"+selected+"/inventory");requireView(epoch);if(!o.isConnected||a.value!==selected)return;o.innerHTML=d.length?'<div class="table-scroll"><table class="table"><thead><tr><th>QR</th><th>Expected</th><th>Best visible count</th><th>Status</th></tr></thead><tbody>'+d.map(r=>'<tr><td>'+e(r.identifier)+'</td><td>'+e(r.expected??"—")+'</td><td>'+e(r.observed_best_frame)+'</td><td>'+status(r.classification)+'</td></tr>').join("")+'</tbody></table></div>':empty("No inventory or verified QR observations.");}catch(err){fail(err);}}
});
document.addEventListener("submit",async ev=>{
 const epoch=viewEpoch;const form=ev.target;if(!state.user||!["upForm","batchForm","siteForm","ruleForm","reviewForm","inventoryForm","evalForm"].includes(form.id))return;
 ev.preventDefault();const data=new FormData(form);const b=$('button[type="submit"]',form);b.disabled=true;
 try{
  if(form.id==="siteForm"){let s=await api("/sites",{method:"POST",body:Object.fromEntries(data)});await refresh();state.siteChoice=s.id;render();notice("Site created.");}
  if(form.id==="ruleForm"){await api("/sites/"+state.siteChoice+"/rules",{method:"PUT",body:JSON.parse(data.get("rules"))});await refresh();render();notice("Rule version saved.");}
  if(form.id==="batchForm"){await runBatch(data);}
  if(form.id==="upForm"){
    if(batchBusy()||state.intakeBusy)return;
    state.intakeBusy=true;
    try{
    if(shot)data.set("file",shot,"webcam.png");
    if(!data.get("file")?.size)throw Error("Choose a file or capture a webcam snapshot.");
    const type=data.get("type");data.delete("type");
    if(type!=="count"){data.delete("count");data.delete("count_label");}else if(!data.get("count_label")||data.get("count")==="")throw Error("Enter a class and a count.");
    if(type!=="manual")data.delete("note");
    const r=await api("/inspections",{method:"POST",body:data});state.demo=false;await openRun(r.id);
    }finally{if(epoch===viewEpoch)state.intakeBusy=false;}
  }
  if(form.id==="reviewForm"){
    const ident=state.inspection.id,finding=form.dataset.id;
    const fields=[...form.querySelectorAll("input,select,textarea,button")];fields.forEach(x=>x.disabled=true);
    try{
      const body=Object.fromEntries(data);body.revision=Number(body.revision);
      const response=await api("/inspections/"+ident+"/review/"+finding,{method:"PUT",body});
      requireView(epoch);
      if(state.inspection?.id===ident){
        state.inspection.human_reviews=[...(state.inspection.human_reviews||[]).filter(q=>q.finding!==finding),response.review];
        if(form.isConnected)render();
      }
      notice("Review saved.");
    }finally{if(form.isConnected)fields.forEach(x=>x.disabled=false);}
  }
  if(form.id==="inventoryForm"){
    const file=data.get("csv");if(!file?.size||file.size>500000)throw Error("Pick a CSV under 500 KB.");
    const rows=parseCSV(await file.text());requireView(epoch);if(!form.isConnected)return;const r=await api("/sites/"+data.get("site_id")+"/inventory",{method:"POST",body:rows});notice(r.rows+" inventory records saved.");
  }
  if(form.id==="evalForm"){
    const payload=JSON.parse(data.get("truth"));const out=await api("/inspections/"+data.get("inspection_id")+"/evaluate",{method:"POST",body:payload});requireView(epoch);if(!form.isConnected)return;
    $("#evalResult").innerHTML='<div class="callout">Computed on '+e(out.frame_count)+' of '+e(out.sampled_frame_count)+' sampled frames (not the complete video). Scope: '+e(out.class_scope?.join(", ")||"all classes")+'. QR identity: '+e(out.require_qr_identifier?"exact decoded identifier":"localization only")+'. Evidence integrity: '+e(out.evidence_integrity_status)+'. Blank metrics mean undefined, not zero. Not a field-safety benchmark.</div>'+
      '<div class="table-scroll"><table class="table"><thead><tr><th>Baseline</th><th>TP</th><th>FP</th><th>FN</th><th>Precision</th><th>Recall</th><th>F1</th><th>Mean matched IoU</th></tr></thead><tbody>'+
      Object.entries(out.variants).map(([k,v])=>'<tr><td>'+e(k.replaceAll("_"," "))+'</td>'+["tp","fp","fn","precision","recall","f1","mean_iou"].map(m=>'<td>'+e(v[m]??"—")+'</td>').join("")+'</tr>').join("")+'</tbody></table></div><a class="button padtop" id="evalDownload" download="siteguards-evaluation.json">Download metrics JSON</a>';
    if(evaluationURL)URL.revokeObjectURL(evaluationURL);evaluationURL=URL.createObjectURL(new Blob([JSON.stringify(out,null,2)],{type:"application/json"}));$("#evalDownload").href=evaluationURL;
  }
 }catch(err){fail(err);}finally{if(b.isConnected)b.disabled=false;}
});
init();
