"""Independent observations, conservative reconciliation, then deterministic reports."""
from collections import Counter
from time import perf_counter
import math, uuid

STATUSES=("supported","contradicted","partially_supported","insufficient_evidence","human_review")
AGENTS=[
  ("primary", "Primary Inspector"),
  ("verifier", "Independent Vision Verifier"),
  ("policy", "Safety & Policy"),
  ("contradiction", "Contradiction Check"),
  ("adjudication", "Adjudication & Correction"),
  ("report", "Final Report"),
]

def overlap(a,b):
    x=max(0., min(a[2],b[2])-max(a[0],b[0])); y=max(0.,min(a[3],b[3])-max(a[1],b[1]))
    union=(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-x*y
    return x*y/union if union>0 else 0.

def reconcile(primary, verifier):
    pairs=[]; used=set()
    for p in primary:
        candidates=[(overlap(p["box"],v["box"]),i,v) for i,v in enumerate(verifier)
                    if i not in used and p["label"]==v["label"] and p.get("identifier")==v.get("identifier")]
        strongest=max(candidates,default=None,key=lambda q:q[0])
        if strongest and strongest[0] >= .30:
            used.add(strongest[1]); pairs.append((p,strongest[2],strongest[0]))
        else:
            pairs.append((p,None,0))
    pairs.extend((None,v,0) for i,v in enumerate(verifier) if i not in used)
    return pairs

def finding(label, status, initial, final, evidence, policy=None, severity=None):
    return {"id":uuid.uuid4().hex,"label":label,"status":status,"severity":severity,
            "initial":initial,"final":final,"evidence":evidence,"policy":policy}

def point_inside(x,y,points):
    var=False
    for (x1,y1),(x2,y2) in zip(points,points[1:]+points[:1]):
        if (y1>y)!=(y2>y) and x < (x2-x1)*(y-y1)/(y2-y1)+x1: var=not var
    return var

def run(inputs, site, claim, observer, progress, ablate=()):
    runs=[]; findings=[]; notices=[]; phases={}
    def agent(index, fn, description):
        code,name=AGENTS[index]; progress(index, name)
        t=perf_counter()
        if code in ablate:
            runs.append({"code":code,"name":name,"status":"disabled","ms":0,"summary":"Disabled for this evaluation run.","providers":[]})
            return None
        result,providers,errors=fn()
        runs.append({"code":code,"name":name,"status":"degraded" if errors else "complete",
          "ms":round((perf_counter()-t)*1000,2),"summary":description(result),"providers":providers,"errors":errors})
        phases[code]=result
        return result
    def observations(branch):
        byframe={}; providers=set(); errors=set()
        for frame, image in inputs:
            o=observer(image,branch)
            for i,obj in enumerate(o["objects"]):
                obj={**obj,"id":f'{frame["id"]}-{branch}-{i}',"frame_id":frame["id"],"timestamp":frame["timestamp"]}
                byframe.setdefault(frame["id"],[]).append(obj)
                providers.add(obj["provider"])
            errors.update(o["errors"])
        byframe={f["id"]:byframe.get(f["id"],[]) for f,_ in inputs}
        if not providers and not errors: providers.add(f"OpenCV configured {branch} pipeline (no localized detections)")
        return byframe,sorted(providers),sorted(errors)
    a=agent(0,lambda:observations("primary"),lambda r:f"{sum(map(len,r.values()))} localized observations on {len(r)} frames.")
    b=agent(1,lambda:observations("verifier"),lambda r:f"{sum(map(len,r.values()))} observations without reading the primary claims.")
    # Runtime detector errors are not equivalent to a successful empty result.
    # A partial observation set can otherwise support an exact claim, produce
    # a false count contradiction, or hide conflicting PPE observations.
    if any(r["status"]=="degraded" for r in runs):
        failed=", ".join(r["name"] for r in runs if r["status"]=="degraded")
        raise ValueError(f"Vision processing was incomplete ({failed}). No inspection report was produced. Check the configured detectors and re-upload to retry.")
    a=a or {};b=b or {}
    rules=site.get("rules",[])
    agent(2,lambda:(rules,["Versioned internal rules"],[]),lambda r:f"{len(r)} site rules available. No legal compliance determination.")
    active_rules=phases.get("policy",[])
    def contradiction_stage():
        pairs={k:reconcile(a.get(k,[]),b.get(k,[])) for k in set(a)|set(b)}
        return pairs,["Class + spatial overlap"],[]
    pairs=agent(3,contradiction_stage,lambda r:f"{sum(not(p and v) for rows in r.values() for p,v,_ in rows)} one-pass observations need review.")
    if pairs is None: pairs={k:[(p,None,0) for p in v] for k,v in a.items()}
    def adjudicate():
        out=[]; confirmed={}
        for f,_ in inputs:
            k=f["id"]; person=[]
            for p,v,iou in pairs.get(k,[]):
                item=p or v; label=item["label"]
                evidence=[x for x in (p,v) if x]
                yes=bool(p and v)
                detail=f"Both passes localized this {label} (IoU {iou:.2f})." if yes else f"Only one pass localized this {label}; manual verification required."
                if item.get("identifier"): detail+=f" Decoded identifier: {item['identifier']}."
                out.append(finding(label,"supported" if yes else "human_review",
                    f"Primary pass: {label}" if p else "No corresponding primary detection.",detail,evidence))
                if yes: confirmed.setdefault(k,[]).append(p)
                if yes and label=="person": person.append(p)
            for rule in active_rules:
                if not rule.get("enabled",True) or (rule.get("source_view") and rule["source_view"]!=site.get("source")): continue
                if rule["kind"]=="restricted_zone":
                    for subject in person:
                        x0,y0,x1,y1=subject["box"]; x=(x0+x1)/2
                        mate=next((v for p,v,_ in pairs.get(k,[]) if p and p["id"]==subject["id"]),None)
                        if not mate:continue
                        u0,u1,u2,u3=mate["box"]; inside=point_inside(x,y1,rule["polygon"]) and point_inside((u0+u2)/2,u3,rule["polygon"])
                        if inside: out.append(finding("restricted_zone","supported","Possible restricted region entry.",
                            "Both pedestrian boxes place the estimated foot point inside the configured 2D zone. Check access authorization on site.",[subject,mate],rule,rule["severity"]))
                if rule["kind"]=="helmet":
                    matches=[q for q in confirmed.get(k,[]) if q["label"] in ("bare_head","hardhat")]
                    for subject in person:
                        x0,y0,x1,y1=subject["box"]; head_bottom=y0+.32*(y1-y0)
                        hits=[q for q in matches if x0<=(q["box"][0]+q["box"][2])/2<=x1 and y0<=(q["box"][1]+q["box"][3])/2<=head_bottom]
                        labels={q["label"] for q in hits}
                        if labels=={"bare_head"}:
                            q=hits[0]; other=next((v for p,v,_ in pairs[k] if p and p["id"]==q["id"]), None)
                            out.append(finding("helmet","supported","Possible visible bare head.",
                                "Both configured detectors localized a bare_head class in the pedestrian head region. Verify manually before acting.",[subject,q,other] if other else [subject,q],rule,rule["severity"]))
                        else:
                            status="supported" if labels=={"hardhat"} else "insufficient_evidence"
                            msg="Both detectors localized a hardhat inside the person’s head region." if status=="supported" else "Helmet status unknown. A model not seeing a hardhat is not proof that none is present."
                            out.append(finding("helmet",status,"Helmet check",msg,[subject,*hits],rule,None))
        if claim and claim.get("type")=="manual":
            out.append(finding("manual_claim","human_review",claim["text"],"Untrusted note recorded as data. Free-text claims are not automatically adjudicated; attach evidence and review.",[]))
        if claim and claim.get("type")=="count":
            k=inputs[0][0]["id"]; target=claim["label"]; n=claim["count"]
            p=[x for x in a.get(k,[]) if x["label"]==target]; match=[x for x in confirmed.get(k,[]) if x["label"]==target]
            unpaired=[z for z in pairs.get(k,[]) if (z[0] or z[1])["label"]==target and not(z[0] and z[1])]
            if len(match)>n:
                status="contradicted"; summary=f"At least {len(match)} matched {target} detections are visible in the first sampled frame, exceeding the claimed {n}."
            elif len(match)==n and n>0 and not unpaired:
                status="partially_supported"; summary=f"{n} detections are matched across both passes in the first frame, but occlusion and missed objects cannot be excluded."
            else:
                status="insufficient_evidence"; summary=f"{len(match)} matched detections in the first frame; inadequate to establish the exact count or absence."
            out.append(finding("count_claim",status,f"Reported {target} count: {n}",summary,match or p))
        return out,["Conservative evidence rules"],[]
    findings=agent(4,adjudicate,lambda r:f"{len(r)} findings, including {sum(x['status'] in ('human_review','insufficient_evidence') for x in r)} requiring follow-up.") or []
    outcome=dict(Counter(x["status"] for x in findings))
    agent(5,lambda:(outcome,["Template; adjudicated data only"],[]),lambda r:"Rendered an evidence-only report.")
    if not findings: notices.append("No localized matches in sampled views. This does not mean the area is safe.")
    return {"findings":findings,"observations":{"primary":a,"verifier":b},"agents":runs,"totals":outcome,"notices":notices,
            "statement":"Assistive inspection only. Image evidence cannot certify safety or authorize disciplinary action."}
