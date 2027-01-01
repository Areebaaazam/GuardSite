from __future__ import annotations

import asyncio, csv, hashlib, hmac, io, json, logging, os, re, secrets, sqlite3, time, uuid, warnings, shutil, threading, stat, tempfile, weakref
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape

from fastapi import FastAPI, Request, HTTPException, Response, UploadFile, File, Form, WebSocket
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, field_validator, model_validator
from PIL import Image, UnidentifiedImageError
from backend import vision, pipeline

ROOT=Path(__file__).resolve().parents[1]
DATA=Path(os.getenv("SITEGUARDS_DATA",str(ROOT/"data"))).resolve()
MAX=40*1024*1024
SESSION="sg_session"
SECURE=os.getenv("SITEGUARDS_SECURE_COOKIES")=="1"
USER_RE=re.compile(r"^[a-z0-9_.@-]{3,80}$")
MODES={"construction","warehouse","industrial"}
log=logging.getLogger("siteguards")
pool=None
rate={}
rate_lock=threading.Lock()
MAX_ACTIVE_INSPECTIONS=20
evidence_downloads=threading.BoundedSemaphore(4)
Image.MAX_IMAGE_PIXELS=16_000_000

def stamp(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def uid(): return uuid.uuid4().hex
def dump(value): return json.dumps(value,ensure_ascii=True,allow_nan=False)
def token_hash(s):return hashlib.sha256(s.encode()).hexdigest()
def view_token(raw):
    # A non-authorizing reference, separate from the HttpOnly bearer cookie.
    # A stale console cannot accidentally issue actions in a different workspace.
    return hashlib.sha256(("guardsite-console-v1:"+raw).encode()).hexdigest()

@contextmanager
def db():
    conn=sqlite3.connect(DATA/"workspace.sqlite3",timeout=15)
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA secure_delete=ON")
    try:
        with conn: yield conn
    finally: conn.close()

def audit(conn,org,action,subject,payload=None):
    conn.execute("INSERT INTO audit(org,stamp,action,subject,payload) VALUES(?,?,?,?,?)",
                 (org,stamp(),action,subject,dump(payload) if payload is not None else None))

@contextmanager
def workspace_lock(directory:Path):
    """Prevent two live processes from recovering or writing the same workspace."""
    directory.mkdir(parents=True,exist_ok=True)
    # Keep this file in place; unlinking an active lock could allow another
    # process to acquire a different inode. The OS releases it on process exit.
    fd=os.open(directory/".workspace.lock",os.O_RDWR|os.O_CREAT|getattr(os,"O_NOFOLLOW",0),0o600)
    try:
        try:
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Cannot lock workspace directory. Another GuardSite instance may be running; stop it before starting this one. Do not delete the lock file.") from exc
        yield
    finally:
        os.close(fd)

@asynccontextmanager
async def lifespan(app):
    global pool
    with workspace_lock(DATA):
        (DATA/"media").mkdir(parents=True,exist_ok=True)
        with db() as c:
            c.executescript((ROOT/"backend/schema.sql").read_text())
            # Preserve existing installations; retention columns are additive.
            columns={row["name"] for row in c.execute("PRAGMA table_info(inspection)")}
            if "retention_state" not in columns:
                c.execute("ALTER TABLE inspection ADD COLUMN retention_state TEXT NOT NULL DEFAULT 'retained'")
            if "purged_at" not in columns:
                c.execute("ALTER TABLE inspection ADD COLUMN purged_at TEXT")
            if "delete_requested_at" not in columns:
                c.execute("ALTER TABLE inspection ADD COLUMN delete_requested_at TEXT")
            # Only accepted inspections carry batch metadata. Nothing is persisted
            # about files that were never accepted (including filenames).
            for column, kind in (("batch_id","TEXT"),("batch_position","INTEGER"),("batch_count","INTEGER")):
                if column not in columns:
                    c.execute(f"ALTER TABLE inspection ADD COLUMN {column} {kind}")
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS inspection_batch_slot ON inspection(org,batch_id,batch_position) WHERE batch_id IS NOT NULL")
            incident_columns={row["name"] for row in c.execute("PRAGMA table_info(incident)")}
            if "revision" not in incident_columns:
                c.execute("ALTER TABLE incident ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
            c.execute("PRAGMA user_version=5")
            c.execute("DELETE FROM session WHERE expires<=?", (int(time.time()),))
            c.execute("UPDATE inspection SET state='failed', error='Worker was interrupted. Re-upload to retry.' WHERE state IN ('queued','running')")
            pending=[(r["org"],r["id"]) for r in c.execute("SELECT org,id FROM inspection WHERE retention_state='purge_pending' AND delete_requested_at IS NULL AND state IN ('complete','failed')")]
            pending_records=[(r["org"],r["id"]) for r in c.execute("SELECT org,id FROM inspection WHERE delete_requested_at IS NOT NULL AND state IN ('complete','failed')")]
        # A persisted request records explicit operator approval. A crash between
        # filesystem removal and database completion is recoverable and fail-closed.
        for org,ident in pending:
            finish_media_purge(org,ident)
        for org,ident in pending_records:
            finish_record_delete(org,ident)
        # Hold the lock until every accepted job has finished on orderly
        # shutdown. A hard process kill releases it and the next startup
        # marks genuinely interrupted work failed.
        pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix="inspect")
        try:
            yield
        finally:
            worker_pool,pool=pool,None
            worker_pool.shutdown(wait=True,cancel_futures=False)

app=FastAPI(title="SiteGuards AI",version="0.1.0",lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.mount("/static",StaticFiles(directory=ROOT/"frontend"),name="static")

@app.middleware("http")
async def guards(request, call_next):
    if pool is None:
        return Response('{"detail":"Workspace is not ready. Start GuardSite with its normal lifecycle."}',
                        status_code=503,media_type="application/json",headers={"Cache-Control":"no-store"})
    if request.method in ("POST","PUT","PATCH","DELETE"):
        origin=request.headers.get("origin")
        if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
            return Response('{"detail":"Cross-origin write denied."}',status_code=403,media_type="application/json")
    if request.headers.get("sec-fetch-site") == "cross-site" and request.url.path.startswith("/api"):
        return Response('{"detail":"Cross-site API access denied."}',status_code=403,media_type="application/json")
    # Browser console requests are bound to the session that opened that view.
    # A second tab can replace the shared browser cookie while the old view is
    # still visible. Direct local API clients may continue using cookie auth.
    reference=request.headers.get("x-siteguards-view")
    if request.url.path.startswith("/api") and reference is not None:
        raw=request.cookies.get(SESSION)
        if not raw or len(raw)>200 or not re.fullmatch(r"[0-9a-f]{64}",reference) or not hmac.compare_digest(view_token(raw),reference):
            return Response('{"detail":"The browser session changed. Sign in again.","code":"session_changed"}',
                            status_code=409,media_type="application/json",headers={"Cache-Control":"no-store"})
    # Check the session before Starlette parses or spools multipart data.
    if request.method == "POST" and request.url.path == "/api/inspections" and not get_account(request.cookies.get(SESSION)):
        return Response('{"detail":"Sign in to access this workspace."}',status_code=401,media_type="application/json")
    lengths=request.headers.getlist("content-length")
    length=lengths[0] if len(lengths)==1 else ""
    # Only bounded, explicitly sized request bodies are accepted. This also
    # prevents a chunked upload from being spooled before endpoint checks.
    if request.headers.get("transfer-encoding") or len(lengths)>1 or (lengths and not length.isdigit()):
        return Response('{"detail":"Invalid request body length."}',status_code=400,media_type="application/json")
    if request.method in ("POST","PUT","PATCH") and request.headers.get("content-type") and not lengths:
        return Response('{"detail":"Content-Length required."}',status_code=411,media_type="application/json")
    if length.isdigit() and int(length)>MAX+1024*1024:
        return Response('{"detail":"Request too large."}',status_code=413,media_type="application/json")
    r=await call_next(request)
    if not request.url.path.startswith(("/api/docs","/docs","/redoc")):
        r.headers["Content-Security-Policy"]="default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
    r.headers["X-Content-Type-Options"]="nosniff"
    r.headers["Referrer-Policy"]="no-referrer"
    r.headers["X-Frame-Options"]="DENY"
    r.headers["Permissions-Policy"]="camera=(self), microphone=(), geolocation=()"
    if request.url.path.startswith("/api") or request.url.path=="/": r.headers["Cache-Control"]="no-store"
    return r

@app.get("/",include_in_schema=False)
def home(): return FileResponse(ROOT/"frontend/index.html")

def throttle(req,scope,limit=12,seconds=300):
    now=time.monotonic()
    key=(scope,req.client.host if req.client else "local")
    # Never reset live counters merely because the registry grows. Prune
    # expired entries under the same lock used for all limit decisions.
    with rate_lock:
        hits=[v for v in rate.get(key,[]) if now-v<seconds]
        if len(hits)>=limit: raise HTTPException(429,"Too many attempts; try later.")
        if len(rate)>=2000 and key not in rate:
            for k, values in list(rate.items()):
                if not values or now-values[-1]>=300:
                    del rate[k]
            if len(rate)>=2000:
                raise HTTPException(429,"Too many attempts; try later.")
        rate[key]=hits+[now]

def get_account(raw):
    if not raw or len(raw)>200:return None
    with db() as c:
        return c.execute("SELECT a.* FROM account a JOIN session s ON a.id=s.user_id WHERE s.token=? AND s.expires>?",
                         (token_hash(raw),int(time.time()))).fetchone()

def account(request:Request):
    a=get_account(request.cookies.get(SESSION))
    if not a: raise HTTPException(401,"Sign in to access this workspace.")
    return a

def password_hash(p,salt=None):
    salt=salt or secrets.token_hex(16)
    key=hashlib.scrypt(p.encode(),salt=bytes.fromhex(salt),n=2**14,r=8,p=1,dklen=32,maxmem=64*1024**2)
    return salt+":"+key.hex()

def issue(c,res,user,previous=None):
    # Replace only the session in this browser; independent browser sessions
    # remain valid. Do not revoke anything until successful authentication.
    if previous and len(previous)<=200:
        c.execute("DELETE FROM session WHERE token=?",(token_hash(previous),))
    raw=secrets.token_urlsafe(32); expire=24*3600
    c.execute("INSERT INTO session VALUES(?,?,?)",(token_hash(raw),user,int(time.time())+expire))
    res.set_cookie(SESSION,raw,httponly=True,samesite="strict",secure=SECURE,max_age=expire,path="/")
    return view_token(raw)

class Login(BaseModel):
    username:str=Field(min_length=3,max_length=80)
    password:str=Field(min_length=10,max_length=128)

@app.post("/api/auth/register", status_code=201)
def register(body:Login,request:Request,response:Response):
    throttle(request,"register",6)
    name=body.username.strip().casefold()
    if not USER_RE.fullmatch(name): raise HTTPException(422,"Use 3–80 letters, digits, dots, @, hyphens or underscores.")
    join=os.getenv("SITEGUARDS_SIGNUP_CODE")
    if join and not hmac.compare_digest(request.headers.get("x-siteguards-invite",""),join):
        raise HTTPException(403,"This installation requires a valid workspace invite.")
    person,org=uid(),uid()
    try:
        with db() as c:
            c.execute("INSERT INTO account VALUES(?,?,?,?,?)",(person,name,password_hash(body.password),org,stamp()))
            audit(c,org,"workspace_created",org)
            reference=issue(c,response,person,request.cookies.get(SESSION))
    except sqlite3.IntegrityError: raise HTTPException(409,"That username is already registered.")
    return {"username":name,"view_token":reference}

@app.post("/api/auth/login")
def login(body:Login,request:Request,response:Response):
    throttle(request,"login",15)
    with db() as c:
        a=c.execute("SELECT id,username,password FROM account WHERE username=?",(body.username.strip().casefold(),)).fetchone()
        ph=a["password"] if a else ("0"*32+":"+"0"*64)
        if not hmac.compare_digest(password_hash(body.password,ph.split(":")[0]),ph) or not a:
            raise HTTPException(401,"Incorrect username or password.")
        reference=issue(c,response,a["id"],request.cookies.get(SESSION))
        return {"username":a["username"],"view_token":reference}

@app.post("/api/auth/logout")
def logout(request:Request,response:Response):
    raw=request.cookies.get(SESSION)
    if raw:
        with db() as c: c.execute("DELETE FROM session WHERE token=?",(token_hash(raw),))
    response.delete_cookie(SESSION,path="/",secure=SECURE,httponly=True,samesite="strict")
    return {"ok":True}

@app.get("/api/auth/me")
def me(request:Request):return {"username":account(request)["username"],"view_token":view_token(request.cookies[SESSION])}

@app.get("/api/health")
def health():
    try:
        vision.cv(); availability="available"
    except vision.VisionUnavailable: availability="unavailable"
    return {"ok":True,"local_vision":availability,"capabilities":vision.capabilities()}

class Rule(BaseModel):
    name:str=Field(min_length=1,max_length=100)
    kind:str
    severity:str="high"
    polygon:list[tuple[float,float]]=Field(default_factory=list,max_length=30)
    enabled:bool=True
    reference:str=Field(default="Internal inspection rule; visual triage only.",max_length=300)
    source_view:str=Field(default="",max_length=80)

    @field_validator("kind")
    @classmethod
    def kind_valid(cls,v):
        if v not in {"helmet","restricted_zone"}: raise ValueError("Supported rule kinds: helmet, restricted_zone")
        return v

    @field_validator("severity")
    @classmethod
    def severity_valid(cls,v):
        if v not in ("low","medium","high","critical"): raise ValueError("Unsupported severity.")
        return v

    @field_validator("polygon")
    @classmethod
    def points_valid(cls,v):
        if any(not(0<=x<=1 and 0<=y<=1) for x,y in v): raise ValueError("Points must be normalized.")
        return v

class Site(BaseModel):
    name:str=Field(min_length=1,max_length=100)
    mode:str
    rules:list[Rule]=Field(default_factory=list,max_length=30)

    @field_validator("mode")
    @classmethod
    def mode_valid(cls,v):
        if v not in MODES:raise ValueError("Unknown inspection mode.")
        return v

def rulecheck(rules):
    for rule in rules:
        if rule.kind=="restricted_zone" and len(set(rule.polygon))<3:
            raise HTTPException(422,"A restricted zone needs at least three distinct points.")

def row_site(r):
    return {"id":r["id"],"name":r["name"],"mode":r["mode"],"rules":json.loads(r["rules"]),"created":r["created"]}

def site_get(c,org,id):
    row=c.execute("SELECT * FROM site WHERE id=? AND org=?",(id,org)).fetchone()
    if not row:raise HTTPException(404,"Site not found.")
    return row_site(row)

@app.get("/api/sites")
def listsites(request:Request):
    with db() as c:return [row_site(r) for r in c.execute("SELECT * FROM site WHERE org=? AND name NOT LIKE 'Synthetic fixture:%' ORDER BY created",(account(request)["org"],))]

@app.post("/api/sites",status_code=201)
def newsite(body:Site,request:Request):
    org=account(request)["org"]; rulecheck(body.rules)
    name=body.name.strip()
    if not name:raise HTTPException(422,"Provide a site name.")
    ident=uid()
    defaults=[Rule(name="Visible helmet verification",kind="helmet").model_dump()] if body.mode=="construction" else []
    rules=[r.model_dump() for r in body.rules] or defaults
    for rule in rules:rule.update(version=1,recorded=stamp())
    with db() as c:
        c.execute("INSERT INTO site VALUES(?,?,?,?,?,?)",(ident,org,name,body.mode,dump(rules),stamp()))
        audit(c,org,"site_created",ident,{"mode":body.mode,"rules":rules})
        return site_get(c,org,ident)

@app.put("/api/sites/{ident}/rules")
def rules_update(ident:str,rules:list[Rule],request:Request):
    if len(rules)>30:raise HTTPException(422,"Limit of 30 rules per site.")
    org=account(request)["org"];rulecheck(rules)
    with db() as c:
        prev=site_get(c,org,ident)
        version=1+max([p.get("version",1) for p in prev["rules"]],default=0)
        data=[{**r.model_dump(),"version":version,"recorded":stamp()} for r in rules]
        c.execute("UPDATE site SET rules=? WHERE org=? AND id=?",(dump(data),org,ident))
        audit(c,org,"rules_saved",ident,{"previous":prev["rules"],"current":data})
        return site_get(c,org,ident)

def folder(ident): return DATA/"media"/ident

def media_type(p):
    with p.open("rb") as f: header=f.read(29)
    if header.startswith(b"\xff\xd8\xff") or header.startswith(b"\x89PNG\r\n\x1a\n"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error",Image.DecompressionBombWarning)
                with Image.open(p,formats=("JPEG","PNG")) as im:
                    if im.format not in ("JPEG","PNG") or getattr(im,"is_animated",False): raise ValueError()
                    im.verify()
                    return "image/jpeg" if im.format=="JPEG" else "image/png"
        except (Image.DecompressionBombWarning,Image.DecompressionBombError,UnidentifiedImageError,OSError,SyntaxError,ValueError):
            raise HTTPException(415,"Invalid or oversized image.")
    if len(header)>12 and header[4:8]==b"ftyp":
        if p.stat().st_size<200:raise HTTPException(415,"Truncated MP4.")
        return "video/mp4"
    raise HTTPException(415,"Upload a valid JPEG, PNG, or MP4.")

def update_job(ident,**data):
    if not set(data)<=set(("frames","state","error","idx","message","report")):raise ValueError("Invalid state update.")
    q=",".join(f"{key}=?" for key in data)
    with db() as c: c.execute("UPDATE inspection SET "+q+" WHERE id=?",(*data.values(),ident))

def job(ident,p,mime,profile,claim):
    records=[]
    try:
        update_job(ident,state="running",message="Decoding source",idx=-1)
        frames=[]
        c=vision.cv()
        for idx,offset,image in vision.frames(p,mime):
            k=uid(); height,width=image.shape[:2]
            if max(width,height)>1800:
                ratio=1800/max(width,height)
                image=c.resize(image,(round(width*ratio),round(height*ratio)),interpolation=c.INTER_AREA)
            ok,png=c.imencode(".png",image,[c.IMWRITE_PNG_COMPRESSION,3])
            if not ok: raise ValueError("Could not preserve decoded evidence frame.")
            (folder(ident)/(k+".png")).write_bytes(png.tobytes())
            rec={"id":k,"number":idx,"timestamp":offset,"width":image.shape[1],"height":image.shape[0],"source_width":width,"source_height":height,
                 "sha256":hashlib.sha256(png).hexdigest(),"url":f"/api/inspections/{ident}/frames/{k}"}
            records.append(rec); frames.append((rec,image))
        update_job(ident,frames=dump(records))
        raw=pipeline.run(frames,profile,claim,vision.observe,lambda i,n:update_job(ident,idx=i,message=n))
        update_job(ident,report=dump(raw),state="complete",idx=6,message="Inspection complete")
    except Exception as e:
        log.exception("Inspection %s failed",ident)
        update_job(ident,frames=dump(records),state="failed",error=str(e) if isinstance(e,(vision.VisionUnavailable,ValueError)) else "Inspection failed. See server logs.",message="Unable to complete inspection.")

def create_inspection(org,profile,ident,p,filename,mime,sha,source,zone,demo,claim,batch=None):
    with db() as c:
        # Reserve queue capacity transactionally across all intake routes.
        # A concurrent request cannot pass a stale count and then enqueue.
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT count(*) FROM inspection WHERE org=? AND state IN ('queued','running')",(org,)).fetchone()[0]>=5:
            raise HTTPException(429,"Wait for an active inspection to finish first.")
        if c.execute("SELECT count(*) FROM inspection WHERE state IN ('queued','running')").fetchone()[0]>=MAX_ACTIVE_INSPECTIONS:
            raise HTTPException(429,"The inspection engine is busy. Try again shortly.")
        if batch:
            batch_id, position, count = batch
            if c.execute("SELECT 1 FROM inspection WHERE org=? AND batch_id=? AND (batch_position=? OR batch_count<>?)",
                         (org,batch_id,position,count)).fetchone():
                raise HTTPException(409,"This batch slot is already recorded or its size conflicts. Review batch history.")
        else:
            batch_id=position=count=None
        dup=c.execute("SELECT id FROM inspection WHERE org=? AND demo=? AND sha=? AND delete_requested_at IS NULL ORDER BY created LIMIT 1",(org,int(demo),sha)).fetchone()
        snapshot={**profile,"source":source,"zone":zone}
        c.execute("""INSERT INTO inspection(id,org,site,profile,zone,source,created,filename,mime,sha,demo,duplicate_of,state,claim,batch_id,batch_position,batch_count)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (ident,org,profile["id"],dump(snapshot),zone,source,stamp(),filename,mime,sha,int(demo),dup["id"] if dup else None,
                   "queued",dump(claim) if claim else None,batch_id,position,count))
        audit(c,org,"inspection_queued",ident,{"demo":demo,"sha256":sha})
    try:
        pool.submit(job,ident,p,mime,snapshot,claim)
    except RuntimeError:
        log.exception("Worker refused inspection %s",ident)
        update_job(ident,state="failed",error="The inspection worker is unavailable. Re-upload to retry.",message="Unable to start inspection.")
        return {"id":ident,"state":"failed","duplicate_of":dup["id"] if dup else None}
    return {"id":ident,"state":"queued","duplicate_of":dup["id"] if dup else None}

@app.post("/api/inspections",status_code=202)
async def inspect(request:Request,site_id:str=Form(...),file:UploadFile=File(...),
                  source:str=Form("Upload",max_length=80),zone:str=Form("Unspecified",max_length=80),
                  note:str=Form("",max_length=2000),count_label:str=Form("",max_length=40),count:int|None=Form(None,ge=0,le=1000),
                  batch_id:str|None=Form(None,max_length=32),batch_position:int|None=Form(None,ge=1,le=8),
                  batch_count:int|None=Form(None,ge=2,le=8)):
    org=account(request)["org"]; throttle(request,"inspection:"+org,12,60)
    with db() as c:
        profile=site_get(c,org,site_id)
        if c.execute("SELECT count(*) FROM inspection WHERE org=? AND state IN ('queued','running')",(org,)).fetchone()[0]>=5:
            raise HTTPException(429,"Wait for an active inspection to finish first.")
    if bool(count_label)!=(count is not None) or (note.strip() and count is not None):
        raise HTTPException(422,"Enter one complete count claim or one note, not both.")
    if count_label and not re.fullmatch(r"[a-z0-9_]+",count_label.casefold()):
        raise HTTPException(422,"Use a detector class such as person or qr.")
    claim={"type":"count","label":count_label.casefold(),"count":count} if count is not None else ({"type":"manual","text":note.strip()} if note.strip() else None)
    batch=None
    if any(v is not None for v in (batch_id,batch_position,batch_count)):
        if (not batch_id or not re.fullmatch(r"[a-f0-9]{32}",batch_id) or
                batch_position is None or batch_count is None or batch_position>batch_count or claim is not None):
            raise HTTPException(422,"Supply valid batch metadata without a shared claim.")
        batch=(batch_id,batch_position,batch_count)
    ident=uid(); d=folder(ident);d.mkdir(exist_ok=False); tmp=d/"upload.tmp"
    size=0;digest=hashlib.sha256()
    try:
        with tmp.open("xb") as f:
            while b:=await file.read(256*1024):
                size+=len(b)
                if size>MAX: raise HTTPException(413,"Uploads are limited to 40 MiB.")
                digest.update(b); f.write(b)
        mime=media_type(tmp)
        path=d/{"image/jpeg":"original.jpg","image/png":"original.png","video/mp4":"original.mp4"}[mime];tmp.rename(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        if not any(d.iterdir()): d.rmdir()
        raise
    finally: await file.close()
    try:
        return create_inspection(org,profile,ident,path,Path((file.filename or "upload").replace(chr(92),"/")).name[:160],mime,digest.hexdigest(),source,zone,False,claim,batch)
    except HTTPException:
        shutil.rmtree(d)
        raise

@app.post("/api/demo",status_code=202)
def demo(request:Request,mode:str="warehouse"):
    org=account(request)["org"]; throttle(request,"demo:"+org,5,60)
    if mode not in MODES:raise HTTPException(422,"Unknown demo profile.")
    try: b=vision.fixture()
    except vision.VisionUnavailable as e:raise HTTPException(503,str(e))
    ident=uid();d=folder(ident);d.mkdir(exist_ok=False);path=d/"original.png";path.write_bytes(b)
    with db() as c:
        key=hashlib.sha256((org+"-demo-"+mode).encode()).hexdigest()[:32]
        c.execute("INSERT OR IGNORE INTO site VALUES(?,?,?,?,?,?)",(key,org,"Synthetic fixture: "+mode.title(),mode,"[]",stamp()))
        profile=site_get(c,org,key)
    try:
        return create_inspection(org,profile,ident,path,"synthetic-qr-warehouse.png","image/png",hashlib.sha256(b).hexdigest(),
                               "Synthetic fixture","Demo zone",True,{"type":"count","label":"qr","count":0})
    except HTTPException:
        shutil.rmtree(d)
        raise

def ins_get(c,org,id,allow_deleting=False):
    row=c.execute("SELECT * FROM inspection WHERE id=? AND org=?",(id,org)).fetchone()
    if not row:raise HTTPException(404,"Inspection not found.")
    if row["delete_requested_at"] and not allow_deleting:
        raise HTTPException(410,"Inspection record is pending permanent removal.")
    return row

def ins_view(r,full=False):
    if r["delete_requested_at"]:
        # Keep only a retryable identifier, not the private content.
        return {"id":r["id"],"filename":"Inspection deletion pending",
                "state":"delete_pending","demo":bool(r["demo"]),"created":r["delete_requested_at"],
                "totals":{},"vision_report_complete":None}
    std= {k:r[k] for k in ("id","site","source","zone","created","filename","mime","sha","duplicate_of","state","idx","message","error","retention_state","purged_at")}
    std["demo"]=bool(r["demo"])
    if full:
        for col in ("profile","frames","report","claim"):std[col]=json.loads(r[col]) if r[col] else None
        std["vision_report_complete"]=report_complete(std["report"]) if std["report"] else None
        std["original_url"]=f'/api/inspections/{r["id"]}/original' if r["retention_state"]=="retained" else None
        if r["retention_state"]!="retained":
            for frame_item in std["frames"] or []:frame_item["url"]=None
    else:
        report=json.loads(r["report"]) if r["report"] else None
        std["vision_report_complete"]=report_complete(report) if report else None
        std["totals"]=report["totals"] if std["vision_report_complete"] else {}
    return std

@app.get("/api/inspections")
def inspections(request:Request,demo:bool=False):
    org=account(request)["org"]
    with db() as c:return [ins_view(x) for x in c.execute("SELECT * FROM inspection WHERE org=? AND demo=? ORDER BY created DESC,rowid DESC LIMIT 100",(org,int(demo)))]

@app.get("/api/recorded-batches")
def recorded_batches(request:Request):
    """Reconcile recent accepted batch slots from authoritative owned records.
    Absent slots are intentionally unknown: rejected/unsent/deleted/late intake
    cannot be inferred from the surviving inspection records.
    """
    org=account(request)["org"]
    with db() as c:
        rows=c.execute("""SELECT * FROM inspection WHERE org=? AND demo=0 AND batch_id IN (
            SELECT batch_id FROM inspection WHERE org=? AND demo=0 AND batch_id IS NOT NULL
            GROUP BY batch_id ORDER BY MAX(rowid) DESC LIMIT 20)
            ORDER BY rowid DESC""",(org,org)).fetchall()
        batches={}
        for row in rows:
            batch=batches.setdefault(row["batch_id"],{"id":row["batch_id"],"count":row["batch_count"],"records":[]})
            view=ins_view(row)
            batch["records"].append({**{k:view.get(k) for k in ("id","filename","state","vision_report_complete","created")},
                                     "position":row["batch_position"]})
        for batch in batches.values(): batch["records"].sort(key=lambda r:r["position"])
        return list(batches.values())

@app.get("/api/inspections/{ident}")
def inspection(ident:str,request:Request):
    org=account(request)["org"]
    with db() as c:
        result=ins_view(ins_get(c,org,ident,allow_deleting=True),True)
        if result["state"]!="delete_pending":result["human_reviews"]=review_rows(c,org,ident)
        return result

def source_leaf(mime):
    return {"image/jpeg":"original.jpg","image/png":"original.png","video/mp4":"original.mp4"}[mime]

@contextmanager
def evidence_source(path):
    # Use one regular file descriptor, pin its directory and reject links
    # where the platform provides those flags. Nonblocking open avoids
    # waiting indefinitely on a substituted named pipe.
    if path.is_symlink() or path.parent.is_symlink():
        raise OSError("Unexpected symbolic link in evidence storage.")
    flags=os.O_RDONLY|getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)
    parent_fd=None
    fd=None
    try:
        if os.open in os.supports_dir_fd and hasattr(os,"O_DIRECTORY"):
            parent_fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|getattr(os,"O_NOFOLLOW",0))
            fd=os.open(path.name,flags,dir_fd=parent_fd)
        else:
            fd=os.open(path,flags)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Evidence is not a regular file.")
        with os.fdopen(fd,"rb") as source:
            fd=None
            yield source
    finally:
        if fd is not None:os.close(fd)
        if parent_fd is not None:os.close(parent_fd)

def check_file(path,expected,key,snapshot=None):
    result={"id":key,"expected_sha256":expected,"actual_sha256":None,"status":"unreadable"}
    try:
        digest=hashlib.sha256()
        size=0
        with evidence_source(path) as source:
            while chunk:=source.read(256*1024):
                size+=len(chunk)
                if size>MAX: return result
                digest.update(chunk)
                if snapshot is not None:snapshot.write(chunk)
        result["actual_sha256"]=digest.hexdigest()
        result["status"]="verified" if hmac.compare_digest(result["actual_sha256"],expected) else "modified"
    except FileNotFoundError:
        result["status"]="missing"
    except (OSError,TypeError):
        pass
    return result

def close_evidence_snapshot(snapshot,slots):
    try:snapshot.close()
    finally:slots.release()

class VerifiedEvidenceResponse(StreamingResponse):
    def __init__(self,snapshot,start,length,media_type,status_code,headers):
        self.snapshot=snapshot
        def content():
            snapshot.seek(start)
            remaining=length
            while remaining:
                data=snapshot.read(min(remaining,256*1024))
                if not data:raise OSError("Verified temporary snapshot became unreadable.")
                remaining-=len(data)
                yield data
        super().__init__(content(),media_type=media_type,status_code=status_code,headers=headers)
        # Fall back to cleanup if the request is cancelled before ASGI even
        # invokes the response. Finalizers are idempotent when called normally.
        self._release=weakref.finalize(self,close_evidence_snapshot,snapshot,evidence_downloads)

    async def __call__(self,scope,receive,send):
        try:
            await super().__call__(scope,receive,send)
        finally:
            # Always release even if the client disconnects before reading.
            self._release()

def evidence_range(request,size,etag):
    headers={"Accept-Ranges":"bytes","ETag":etag}
    requested=request.headers.get("range")
    if not requested or (request.headers.get("if-range") and request.headers["if-range"]!=etag):
        return 0,size,200,headers
    # Browsers request one contiguous byte range for seeking. Do not accept
    # unbounded or multipart ranges, which amplify resource usage.
    match=re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})",requested)
    if match and (match[1] or match[2]) and size:
        if match[1]:
            start=int(match[1]); end=min(size-1,int(match[2])) if match[2] else size-1
        else:
            suffix=int(match[2]); start=max(0,size-suffix);end=size-1
        if 0<=start<=end<size:
            headers["Content-Range"]=f"bytes {start}-{end}/{size}"
            return start,end-start+1,206,headers
    raise HTTPException(416,"Requested evidence range is unavailable.",headers={"Content-Range":f"bytes */{size}","Accept-Ranges":"bytes"})

def serve_verified_evidence(path,expected,key,mime,request,org,ident):
    if not evidence_downloads.acquire(blocking=False):
        raise HTTPException(503,"Evidence downloads are busy; try again shortly.")
    snapshot=None
    try:
        # A bounded private temporary snapshot is hashed during its single
        # source read. Do not subsequently reopen the original pathname.
        snapshot=tempfile.SpooledTemporaryFile(max_size=1024*1024,mode="w+b")
        checked=check_file(path,expected,key,snapshot=snapshot)
        label="Original evidence" if key=="original" else "Evidence frame"
        if checked["status"]=="missing":raise HTTPException(404,label+" unavailable.")
        if checked["status"]!="verified":raise HTTPException(409,label+" failed its SHA-256 check.")
        # Recheck authorization and pending removal after the potentially slow
        # snapshot read. An already sent response cannot be recalled.
        if account(request)["org"]!=org:raise HTTPException(404,"Inspection not found.")
        with db() as c:media_access(ins_get(c,org,ident))
        size=snapshot.tell()
        etag='"sha256-'+expected+'"'
        start,length,code,headers=evidence_range(request,size,etag)
        headers["Content-Length"]=str(length)
        response=VerifiedEvidenceResponse(snapshot,start,length,mime,code,headers)
        snapshot=None  # response takes ownership of snapshot and download slot
        return response
    except BaseException:
        try:
            if snapshot is not None:snapshot.close()
        finally:evidence_downloads.release()
        raise

def evidence_integrity(d):
    if d["retention_state"]!="retained":
        # Do not treat intentionally purged evidence like unexplained corruption.
        state=d["retention_state"]
        keys=[("original",d["sha"])]+[(f["id"],f["sha256"]) for f in (d["frames"] or [])]
        return {"status":"media_"+state,"checked_at":stamp(),
                "files":[{"id":key,"expected_sha256":digest,"actual_sha256":None,"status":state} for key,digest in keys],
                "scope":"Evidence media removal was requested by the workspace owner. The report and review records are retained; this is not a verified evidence export."}
    directory=folder(d["id"])
    files=[check_file(directory/source_leaf(d["mime"]),d["sha"],"original")]
    for item in d["frames"] or []:
        files.append(check_file(directory/(item["id"]+".png"),item["sha256"],item["id"]))
    return {"status":"verified" if all(f["status"]=="verified" for f in files) else "attention_required",
            "checked_at":stamp(),"files":files,
            "scope":"Compares stored file bytes with recorded SHA-256; not a signed proof of provenance or a safety certification."}

@app.get("/api/inspections/{ident}/integrity")
def integrity(ident:str,request:Request):
    org=account(request)["org"]
    with db() as c:d=ins_view(ins_get(c,org,ident),True)
    if d["state"] not in ("complete","failed"):
        raise HTTPException(409,"Wait for evidence processing to finish.")
    return evidence_integrity(d)

def media_access(r):
    if r["retention_state"]!="retained":
        raise HTTPException(410,"Evidence media was removed or is pending removal.")

def remove_evidence_directory(ident):
    # IDs are generated locally, but validate before filesystem actions.
    if not re.fullmatch(r"[0-9a-f]{32}",ident):
        log.error("Invalid persisted inspection identifier; media removal refused.")
        return False
    directory=folder(ident)
    try:
        if directory.is_symlink() or directory.parent.is_symlink():
            raise OSError("Unexpected symbolic link in media storage.")
        try:
            shutil.rmtree(directory)
        except FileNotFoundError:
            # A deleted directory is fine after a crash. A partially missing
            # child is not proof that every other child was removed.
            if directory.exists():raise
        if directory.exists() or directory.is_symlink():raise OSError("Media directory remains.")
    except OSError:
        log.exception("Media removal remains pending for inspection %s",ident)
        return False
    return True

def finish_media_purge(org,ident):
    with db() as c:
        row=ins_get(c,org,ident)
        if row["retention_state"]=="purged":return True
        if row["retention_state"]!="purge_pending" or row["state"] not in ("complete","failed"):return False
    if not remove_evidence_directory(ident):return False
    with db() as c:
        result=c.execute("UPDATE inspection SET retention_state='purged',purged_at=? WHERE org=? AND id=? AND retention_state='purge_pending'",(stamp(),org,ident))
        if result.rowcount:
            audit(c,org,"inspection_media_purged",ident)
    return True

class MediaPurge(BaseModel):
    confirm:Literal["PURGE_MEDIA"]

@app.delete("/api/inspections/{ident}/media")
def purge_media(ident:str,body:MediaPurge,request:Request):
    org=account(request)["org"]
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=ins_get(c,org,ident)
        if row["state"] not in ("complete","failed"):
            raise HTTPException(409,"Wait for processing to finish before removing evidence media.")
        if row["retention_state"]=="purged":
            return {"retention_state":"purged","purged_at":row["purged_at"]}
        if row["retention_state"]=="retained":
            c.execute("UPDATE inspection SET retention_state='purge_pending' WHERE org=? AND id=?",(org,ident))
            audit(c,org,"inspection_media_purge_requested",ident)
    if not finish_media_purge(org,ident):
        raise HTTPException(503,"Media removal is pending. Evidence access is blocked; retry after storage is available.")
    with db() as c:
        row=ins_get(c,org,ident)
        return {"retention_state":row["retention_state"],"purged_at":row["purged_at"]}

class RecordDelete(BaseModel):
    confirm:Literal["DELETE_INSPECTION"]

def deleted_record(c,org,ident):
    return c.execute("SELECT stamp FROM audit WHERE org=? AND subject=? AND action='inspection_record_deleted'",(org,ident)).fetchone()

def finish_record_delete(org,ident):
    with db() as c:
        row=c.execute("SELECT delete_requested_at,state FROM inspection WHERE org=? AND id=?",(org,ident)).fetchone()
        if not row:return bool(deleted_record(c,org,ident))
        if not row["delete_requested_at"] or row["state"] not in ("complete","failed"):return False
    if not remove_evidence_directory(ident):return False
    # Once approved, complete the logical data removal atomically. Preserve only
    # the opaque ID/time/action marker for idempotent retries, never old payloads.
    try:
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT delete_requested_at FROM inspection WHERE org=? AND id=?",(org,ident)).fetchone()
            if not row:return bool(deleted_record(c,org,ident))
            if not row["delete_requested_at"]:return False
            c.execute("DELETE FROM incident WHERE org=? AND inspection_id=?",(org,ident))
            c.execute("UPDATE inspection SET duplicate_of=NULL WHERE org=? AND duplicate_of=?",(org,ident))
            c.execute("DELETE FROM audit WHERE org=? AND subject=?",(org,ident))
            c.execute("DELETE FROM inspection WHERE org=? AND id=?",(org,ident))
            audit(c,org,"inspection_record_deleted",ident)
            return True
    except sqlite3.Error:
        log.exception("Inspection record removal remains pending")
        return False

@app.delete("/api/inspections/{ident}")
def delete_inspection(ident:str,body:RecordDelete,request:Request):
    org=account(request)["org"]
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT state,delete_requested_at FROM inspection WHERE org=? AND id=?",(org,ident)).fetchone()
        if not row:
            if deleted_record(c,org,ident):return {"status":"deleted"}
            raise HTTPException(404,"Inspection not found.")
        if row["state"] not in ("complete","failed"):
            raise HTTPException(409,"Wait for processing to finish before deleting the inspection.")
        if not row["delete_requested_at"]:
            c.execute("UPDATE inspection SET delete_requested_at=? WHERE org=? AND id=?",(stamp(),org,ident))
            audit(c,org,"inspection_record_delete_requested",ident)
    if not finish_record_delete(org,ident):
        raise HTTPException(503,"Inspection removal is pending. Record access is blocked; retry after storage is available.")
    return {"status":"deleted"}

@app.get("/api/inspections/{ident}/original")
def original(ident:str,request:Request):
    org=account(request)["org"]
    with db() as c:r=ins_get(c,org,ident)
    media_access(r)
    path=folder(r["id"])/source_leaf(r["mime"])
    return serve_verified_evidence(path,r["sha"],"original",r["mime"],request,org,ident)

@app.get("/api/inspections/{ident}/frames/{key}")
def frame(ident:str,key:str,request:Request):
    org=account(request)["org"]
    with db() as c:r=ins_get(c,org,ident)
    media_access(r)
    item=next((x for x in json.loads(r["frames"]) if x["id"]==key),None)
    if not item:raise HTTPException(404,"Evidence not found.")
    path=folder(r["id"])/(key+".png")
    return serve_verified_evidence(path,item["sha256"],key,"image/png",request,org,ident)

@app.websocket("/api/ws/{ident}")
async def ws(socket:WebSocket,ident:str):
    if pool is None:
        await socket.close(code=1013); return
    a=get_account(socket.cookies.get(SESSION))
    if not a:
        await socket.close(code=1008); return
    origin=socket.headers.get("origin")
    if origin and origin != ("https://" if socket.url.scheme=="wss" else "http://")+socket.headers.get("host",""):
        await socket.close(code=1008);return
    try:
        with db() as c: ins_get(c,a["org"],ident)
    except HTTPException:
        await socket.close(code=1008);return
    await socket.accept()
    try:
        last={}
        while True:
            if not get_account(socket.cookies.get(SESSION)):
                await socket.close(code=1008);return
            with db() as c: data=ins_view(ins_get(c,a["org"],ident))
            if data!=last:await socket.send_json(data);last=data
            if data["state"] in ("complete","failed"):
                await socket.close();return
            await asyncio.sleep(.6)
    except HTTPException:
        await socket.close(code=1008)
    except RuntimeError:return

class Review(BaseModel):
    status:Literal["open","acknowledged","reviewed","resolved"]
    note:str=Field(min_length=1,max_length=1400)
    assignee:str=Field(default="",max_length=80)
    # A legacy client that omits revision may create a new review, but cannot
    # overwrite an existing user's decision without reading its latest version.
    revision:int=Field(default=0,ge=0,le=2147483646,strict=True)

def review_rows(c,org,ident):
    return [dict(x) for x in c.execute("SELECT finding,status,note,assignee,updated,revision FROM incident WHERE org=? AND inspection_id=? ORDER BY updated,finding",(org,ident))]

@app.put("/api/inspections/{ident}/review/{finding}")
def review(ident:str,finding:str,body:Review,request:Request):
    org=account(request)["org"]
    if not body.note.strip():
        raise HTTPException(422,"Provide a review note and a valid status.")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=ins_get(c,org,ident)
        if row["demo"]:raise HTTPException(409,"Demo reviews cannot write to the real incident log.")
        result=json.loads(row["report"] or "{}")
        if not report_complete(result):
            raise HTTPException(409,"Vision processing was incomplete. Historical findings and prior reviews are read-only; re-upload after correcting the detectors.")
        if not any(f["id"]==finding for f in result.get("findings",[])):raise HTTPException(404,"Finding not found.")
        current=c.execute("SELECT revision FROM incident WHERE org=? AND inspection_id=? AND finding=?",(org,ident,finding)).fetchone()
        previous=current["revision"] if current else 0
        if body.revision!=previous:
            raise HTTPException(409,"The saved review changed. Reload the saved review before submitting another decision.")
        revision=previous+1
        note=body.note.strip(); assignee=body.assignee.strip(); updated=stamp()
        c.execute("""INSERT INTO incident(id,org,inspection_id,finding,status,note,assignee,updated,revision)
                     VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(inspection_id,finding) DO UPDATE SET
                     status=excluded.status,note=excluded.note,assignee=excluded.assignee,updated=excluded.updated,revision=excluded.revision""",
                  (uid(),org,ident,finding,body.status,note,assignee,updated,revision))
        decision={"finding":finding,"status":body.status,"note":note,"assignee":assignee,"updated":updated,"revision":revision}
        audit(c,org,"finding_reviewed",ident,{**decision,"previous_revision":previous})
        return {"ok":True,"review":decision}

@app.get("/api/incidents")
def incidents(request:Request):
    org=account(request)["org"]
    with db() as c:
        data=[]
        rows=c.execute("""SELECT i.id,i.inspection_id,i.finding,i.status,i.note,i.assignee,i.updated,i.revision,r.report
                          FROM incident i JOIN inspection r ON r.id=i.inspection_id AND r.org=i.org
                          WHERE i.org=? AND r.delete_requested_at IS NULL ORDER BY i.updated DESC,i.id LIMIT 100""",(org,))
        for row in rows:
            entry=dict(row)
            report=json.loads(entry.pop("report") or "{}")
            entry["vision_report_complete"]=report_complete(report)
            entry["review_read_only"]=not entry["vision_report_complete"]
            entry["finding_label"]=next((f["label"] for f in report.get("findings",[]) if f["id"]==entry["finding"]),"Historical finding")
            data.append(entry)
    return data

@app.get("/api/inspections/{ident}/history")
def history(ident:str,request:Request):
    org=account(request)["org"]
    with db() as c:
        ins_get(c,org,ident)
        return [{"stamp":r["stamp"],"action":r["action"],"detail":json.loads(r["payload"] or "{}")}
                for r in c.execute("SELECT * FROM audit WHERE org=? AND subject=? ORDER BY id",(org,ident))]

class InventoryRow(BaseModel):
    identifier:str=Field(min_length=1,max_length=256)
    location:str=Field(default="",max_length=80)
    expected:int=Field(ge=0,le=1000000)

@app.post("/api/sites/{site_id}/inventory")
def ingest_inventory(site_id:str,data:list[InventoryRow],request:Request):
    if not 1<=len(data)<=1000:raise HTTPException(422,"Provide 1 to 1,000 rows.")
    org=account(request)["org"]
    rows=[(org,site_id,x.identifier.strip(),x.location.strip(),x.expected) for x in data]
    if any(not x[2] for x in rows) or len({x[2] for x in rows})!=len(rows):
        raise HTTPException(422,"Identifiers must be nonempty and unique.")
    with db() as c:
        site_get(c,org,site_id)
        c.executemany("INSERT INTO inventory VALUES(?,?,?,?,?) ON CONFLICT(org,site,identifier) DO UPDATE SET location=excluded.location,expected=excluded.expected",rows)
        audit(c,org,"inventory_upsert",site_id,{"count":len(rows)})
    return {"rows":len(rows)}

@app.get("/api/inspections/{ident}/inventory")
def inventory_recon(ident:str,request:Request):
    org=account(request)["org"]
    with db() as c:
        row=ins_get(c,org,ident)
        if not row["report"]:raise HTTPException(409,"Complete the inspection first.")
        report=json.loads(row["report"])
        if not report_complete(report):raise HTTPException(409,"Vision processing was incomplete. Inventory reconciliation is unavailable.")
        result={}
        for f in report["findings"]:
            if f["status"]!="supported" or f["label"]!="qr":continue
            ev=f["evidence"][0]; identifier=ev["identifier"]
            data=result.setdefault(identifier,{"counts":{},"examples":[]})
            data["counts"][ev["frame_id"]]=1+data["counts"].get(ev["frame_id"],0)
            data["examples"].append(ev["frame_id"])
        expected={x["identifier"]:dict(x) for x in c.execute("SELECT identifier,location,expected FROM inventory WHERE org=? AND site=?",(org,row["site"]))}
        return [{"identifier":k,"expected":expected.get(k,{}).get("expected"),"expected_location":expected.get(k,{}).get("location"),
                 "observed_best_frame":max(result.get(k,{}).get("counts",{}).values(),default=0),
                 "evidence_frames":sorted(set(result.get(k,{}).get("examples",[]))),
                 "classification":"unexpected_visible" if k not in expected else ("unobserved_not_missing" if k not in result else (
                     "location_review" if expected[k]["location"] and expected[k]["location"].casefold()!=row["zone"].casefold() else
                     "observed_count_differs" if expected[k]["expected"]!=max(result[k]["counts"].values()) else "visible_count_matches"))}
                for k in sorted(expected.keys()|result.keys())]

def report_complete(report):
    # Existing databases may still hold reports from the previous behavior.
    # Do not delete or rewrite their findings; retain JSON for investigation.
    agents=report.get("agents",[])
    vision_passes={a["code"]:a["status"] for a in agents if a.get("code") in ("primary","verifier")}
    return vision_passes=={"primary":"complete","verifier":"complete"} and not any(a.get("errors") for a in agents)

def csvsafe(v):
    v=str(v or "")
    return "'"+v if v.lstrip().startswith(("=","+","-","@")) or v.startswith(("\t","\r","\n")) else v

@app.get("/api/inspections/{ident}/export.{fmt}")
def export(ident:str,fmt:str,request:Request):
    org=account(request)["org"]
    with db() as c:
        d=ins_view(ins_get(c,org,ident),True)
        d["human_reviews"]=review_rows(c,org,ident)
    if not d["report"]:raise HTTPException(409,"No completed report to export.")
    d["evidence_integrity"]=evidence_integrity(d)
    d["vision_report_complete"]=report_complete(d["report"])
    if not d["vision_report_complete"] and fmt.casefold() in ("pdf","csv"):
        raise HTTPException(409,"Vision processing was incomplete. Download the JSON report for investigation.")
    if d["evidence_integrity"]["status"]!="verified" and fmt.casefold() in ("pdf","csv"):
        raise HTTPException(409,"Evidence files need attention. Download the JSON integrity manifest for investigation.")
    fmt=fmt.casefold(); buf=io.BytesIO()
    header={"Content-Disposition":f'attachment; filename="siteguards-{d["id"][:10]}.{fmt}"'} if fmt in ("json","csv","pdf") else {}
    if fmt=="json":return Response(dump(d),media_type="application/json",headers=header)
    if fmt=="csv":
        s=io.StringIO();w=csv.writer(s);w.writerow(["id","label","status","severity","initial","final","frame_ids","human_review_status","human_review_note","human_review_assignee","human_review_updated","human_review_revision"])
        reviews={r["finding"]:r for r in d["human_reviews"]}
        for f in d["report"]["findings"]:
            review=reviews.get(f["id"],{})
            w.writerow([csvsafe(f[k]) for k in ("id","label","status","severity","initial","final")]+[csvsafe(" ".join(e["frame_id"] for e in f["evidence"]))]+[csvsafe(review.get(k)) for k in ("status","note","assignee","updated","revision")])
        return Response(s.getvalue(),media_type="text/csv",headers=header)
    if fmt=="pdf":
        from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.pagesizes import A4
        style=getSampleStyleSheet()
        data=[Paragraph("SiteGuards AI / Inspection Evidence",style["Title"]),
              Paragraph(escape(("SYNTHETIC FIXTURE / " if d["demo"] else "")+d["filename"]+" / "+d["created"]),style["Heading3"]),
              Paragraph(escape(d["report"]["statement"]),style["BodyText"]),Spacer(1,10)]
        for note in d["report"]["notices"]:data.append(Paragraph(escape(note),style["BodyText"]))
        data.append(Paragraph(escape("Evidence integrity: stored SHA-256 hashes matched at "+d["evidence_integrity"]["checked_at"]+". This is not a signed provenance guarantee."),style["BodyText"]))
        reviews={r["finding"]:r for r in d["human_reviews"]}
        for f in d["report"]["findings"][:500]:
            data.extend([Paragraph(escape(f'{f["label"]} / {f["status"]}'+(f' / {f["severity"]}' if f["severity"] else '')),style["Heading4"]),
                 Paragraph(escape(f["final"]),style["BodyText"]),
                 Paragraph(escape("Evidence: "+", ".join(f'{x["frame_id"][:8]} at {x["timestamp"]}s' for x in f["evidence"])),style["BodyText"])])
            if f["id"] in reviews:
                r=reviews[f["id"]]
                data.append(Paragraph(escape("Human review: "+r["status"]+" / revision "+str(r["revision"])+" / "+(r["assignee"] or "Unassigned")+" / "+r["updated"]+" / "+r["note"]),style["BodyText"]))
        if len(d["report"]["findings"])>500:data.append(Paragraph("PDF limited to 500 findings. Complete data is available in JSON and CSV.",style["BodyText"]))
        data.extend([Spacer(1,10),Paragraph(escape("Original SHA-256: "+d["sha"]),style["BodyText"])])
        SimpleDocTemplate(buf,pagesize=A4,title="SiteGuards inspection report").build(data)
        return Response(buf.getvalue(),media_type="application/pdf",headers=header)
    raise HTTPException(404,"Unsupported export.")

class GroundObject(BaseModel):
    label:str=Field(min_length=1,max_length=64)
    box:tuple[float,float,float,float]
    identifier:str|None=Field(default=None,min_length=1,max_length=256)
    @field_validator("box")
    @classmethod
    def normalized(cls,v):
        x,y,X,Y=v
        if not(0<=x<X<=1 and 0<=y<Y<=1):raise ValueError("An evidence box must be normalized and nonempty.")
        return v

class GroundFrame(BaseModel):
    frame_id:str=Field(min_length=32,max_length=32)
    objects:list[GroundObject]=Field(max_length=200)

class GroundTruth(BaseModel):
    frames:list[GroundFrame]=Field(min_length=1,max_length=12)
    iou_threshold:float=Field(default=.5,gt=0,le=1)
    class_scope:list[str]|None=Field(default=None,min_length=1,max_length=64)
    require_qr_identifier:bool=False

    @model_validator(mode="after")
    def validate_scope(self):
        objects=[o for frame in self.frames for o in frame.objects]
        if self.class_scope is not None:
            if len(set(self.class_scope))!=len(self.class_scope) or any(not re.fullmatch(r"[a-z0-9_]{1,64}", x) for x in self.class_scope):
                raise ValueError("Use distinct nonempty detector classes in class_scope.")
            if any(o.label not in self.class_scope for o in objects):
                raise ValueError("Every ground-truth object must belong to class_scope.")
        if self.require_qr_identifier and (self.class_scope is not None and "qr" not in self.class_scope):
            raise ValueError("QR identity evaluation requires qr in class_scope.")
        if any((o.identifier is not None and (o.label!="qr" or not self.require_qr_identifier)) or
               (self.require_qr_identifier and o.label=="qr" and not o.identifier) for o in objects):
            raise ValueError("Exact decoded QR identity mode requires an identifier on every QR object and none on other classes.")
        return self

def metrics(pred,truth,threshold,require_qr_identifier=False):
    scored=[]; used=set(); tp=0
    for p in sorted(pred,key=lambda x: x.get("score") or 0,reverse=True):
        m=max(((pipeline.overlap(p["box"],r["box"]),i) for i,r in enumerate(truth) if i not in used and p["label"]==r["label"] and
               (not require_qr_identifier or p["label"]!="qr" or p.get("identifier")==r.get("identifier"))),default=(0,-1))
        if m[0]>=threshold:
            used.add(m[1]);scored.append(m[0]);tp+=1
    return tp,len(pred)-tp,len(truth)-tp,scored

def metric_summary(tp,fp,fn,values):
    return {"tp":tp,"fp":fp,"fn":fn,"precision":round(tp/(tp+fp),4) if tp+fp else None,
            "recall":round(tp/(tp+fn),4) if tp+fn else None,
            "f1":round(2*tp/(2*tp+fp+fn),4) if 2*tp+fp+fn else None,
            "mean_iou":round(sum(values)/len(values),4) if values else None}

@app.post("/api/inspections/{ident}/evaluate")
def evaluate(ident:str,body:GroundTruth,request:Request):
    org=account(request)["org"]
    with db() as c:r=ins_view(ins_get(c,org,ident),True)
    if not r["report"]:raise HTTPException(409,"Complete an inspection first.")
    actual={q["id"] for q in r["frames"]}; ids=[q.frame_id for q in body.frames]
    if len(set(ids))!=len(ids) or not actual.issuperset(ids):
        raise HTTPException(422,"Ground truth must use distinct frame IDs from this inspection.")
    report=r["report"]
    if not report_complete(report):raise HTTPException(409,"Vision processing was incomplete. Evaluation metrics are unavailable.")
    results={}; frame_results={entry.frame_id:{} for entry in body.frames}
    for variant in ("primary_only","verifier_only","two_pass_overlap"):
        tp=fp=fn=0; values=[]
        for entry in body.frames:
            a=report["observations"]["primary"].get(entry.frame_id,[])
            b=report["observations"]["verifier"].get(entry.frame_id,[])
            pool= (a if variant=="primary_only" else b if variant=="verifier_only" else [p for p,v,_ in pipeline.reconcile(a,b) if p and v])
            if body.class_scope is not None:pool=[p for p in pool if p["label"] in body.class_scope]
            T,F,N,scores=metrics(pool,[x.model_dump() for x in entry.objects],body.iou_threshold,body.require_qr_identifier)
            frame_results[entry.frame_id][variant]=metric_summary(T,F,N,scores)
            tp+=T;fp+=F;fn+=N;values.extend(scores)
        results[variant]=metric_summary(tp,fp,fn,values)
    checked=evidence_integrity(r)
    # Evaluation is a read of the saved report, not fresh inference. Recheck
    # auth and deletion after evidence hashing; never expose removed records.
    if account(request)["org"]!=org:raise HTTPException(404,"Inspection not found.")
    with db() as c:
        current=ins_get(c,org,ident)
        if current["retention_state"]!=r["retention_state"]:
            raise HTTPException(409,"Evidence retention changed. Refresh before evaluating.")
    return {"inspection_id":ident,"source_sha256":r["sha"],"synthetic":r["demo"],"frame_count":len(ids),"frame_ids":ids,
            "sampled_frame_count":len(actual),"unlabeled_sampled_frames":len(actual)-len(ids),
            "class_scope":body.class_scope,"require_qr_identifier":body.require_qr_identifier,
            "iou_threshold":body.iou_threshold,"labels":body.model_dump(),"variants":results,
            "per_frame":frame_results,"evidence_integrity_status":checked["status"],"evidence_checked_at":checked["checked_at"],
            "calibration":"Only supplied sampled frames and scoped classes; not a field-safety benchmark."}
