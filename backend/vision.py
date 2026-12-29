"""Local visual observation providers. Frame predictions are never synthetic."""
from dataclasses import dataclass, asdict
from functools import lru_cache
from pathlib import Path
import math, os

class VisionUnavailable(RuntimeError):
    pass

def cv():
    try:
        import cv2
        return cv2
    except ImportError as e:
        raise VisionUnavailable("OpenCV is not installed. Run setup first. No detections were made.") from e

@dataclass
class Observation:
    label: str
    box: list[float]
    provider: str
    score: float | None = None
    identifier: str | None = None

    def json(self):
        return asdict(self)

def unit_box(x1,y1,x2,y2,w,h):
    coords=(x1,y1,x2,y2)
    if not all(math.isfinite(float(v)) for v in coords): return None
    b = [max(0.0, min(1.0, float(v)/max(d,1))) for v,d in zip(coords,(w,h,w,h))]
    return [round(v,6) for v in b] if b[2]>b[0] and b[3]>b[1] else None

@lru_cache(maxsize=2)
def _model(path):
    try:
        from ultralytics import YOLO
        return YOLO(path)
    except Exception as e:
        raise VisionUnavailable("Configured YOLO weights could not load. Install the optional runtime and verify the local weights.") from e

def capabilities():
    return {
        "bundled":{"people":"Two separately trained OpenCV HOG/SVM pedestrian detectors. Image overlap is not proof of complete coverage.","qr":"OpenCV QR decoder; verifier re-decodes a separately binarized version of the original."},
        "optional":{"primary_yolo":bool(os.getenv("SITEGUARDS_PRIMARY_WEIGHTS")),"verifier_yolo":bool(os.getenv("SITEGUARDS_VERIFIER_WEIGHTS")),"helmet":"Needs validated models that explicitly support hardhat and bare_head classes."},
        "unsupported":["structural integrity","regulatory certification","real-world distance without calibration","forklift IDs or trajectories","recognizing worker identity","detection of fire/spill with the built-in person models"],
    }

def _humans(image, branch):
    c = cv()
    path = os.getenv("SITEGUARDS_PRIMARY_WEIGHTS" if branch=="primary" else "SITEGUARDS_VERIFIER_WEIGHTS")
    h,w=image.shape[:2]
    if path:
        p=Path(path)
        other=os.getenv("SITEGUARDS_VERIFIER_WEIGHTS" if branch=="primary" else "SITEGUARDS_PRIMARY_WEIGHTS")
        if not p.is_file() or (other and Path(other).resolve()==p.resolve()):
            raise VisionUnavailable("Configured YOLO weights must be existing local files and different for primary and verifier.")
        m=_model(str(p.resolve()))
        rows=[]
        try:
            pred=m.predict(source=image,verbose=False,device=os.getenv("SITEGUARDS_DEVICE","cpu"),conf=0.40,imgsz=640)[0]
            for b in pred.boxes:
                label=str(pred.names[int(b.cls.item())]).casefold().replace(" ","_")
                if label=="helmet": label="hardhat"
                box=unit_box(*b.xyxy[0].tolist(),w,h)
                if box is not None: rows.append(Observation(label,box,"YOLO:"+p.name,float(b.conf.item())))
        except Exception as e:
            raise VisionUnavailable("Configured YOLO inference failed. See runtime logs.") from e
        return rows[:100]
    hog=c.HOGDescriptor() if branch=="primary" else c.HOGDescriptor((48,96),(16,16),(8,8),(8,8),9)
    hog.setSVMDetector(c.HOGDescriptor_getDefaultPeopleDetector() if branch=="primary" else c.HOGDescriptor_getDaimlerPeopleDetector())
    ratio=min(1.0, 900/max(h,w))
    im=image if ratio==1 else c.resize(image,(max(1,round(w*ratio)),max(1,round(h*ratio))),interpolation=c.INTER_AREA)
    if im.shape[0]<hog.winSize[1] or im.shape[1]<hog.winSize[0]: return []
    detector="OpenCV HOG/SVM · INRIA" if branch=="primary" else "OpenCV HOG/SVM · Daimler"
    xy,weights=hog.detectMultiScale(im, hitThreshold=0.45, winStride=(8,8), padding=(8,8),scale=1.08)
    out=[]
    for (x,y,bw,bh),q in zip(xy,weights):
        box=unit_box(x,y,x+bw,y+bh,im.shape[1],im.shape[0])
        if box is not None: out.append(Observation("person",box,detector,round(float(q),3)))
    return out[:100]

def _qr(image, branch):
    c=cv(); h,w=image.shape[:2]
    ratio=min(1.0,1000/max(h,w))
    source = image if ratio==1 else c.resize(image,(max(1,round(w*ratio)),max(1,round(h*ratio))),interpolation=c.INTER_AREA)
    if branch=="verifier":
        grey=c.cvtColor(source,c.COLOR_BGR2GRAY)
        source=c.threshold(grey,0,255,c.THRESH_BINARY|c.THRESH_OTSU)[1]
    d=c.QRCodeDetector(); rows=[]
    okay,values,points,_=d.detectAndDecodeMulti(source)
    if not okay:
        value,pts,_=d.detectAndDecode(source)
        values=[value] if value else []
        points=[pts.reshape(4,2)] if value and pts is not None else []
    for value,p in zip(values,points if points is not None else []):
        if not value or len(value)>256: continue
        x1,y1=p.min(axis=0); x2,y2=p.max(axis=0)
        box=unit_box(x1,y1,x2,y2,source.shape[1],source.shape[0])
        if box: rows.append(Observation("qr",box,"OpenCV QR · original" if branch=="primary" else "OpenCV QR · independent threshold pass",None,value))
    return rows[:40]

def observe(image, branch):
    c=cv()
    arrays={"objects":[], "errors":[]}
    for fn in (_humans,_qr):
        try: arrays["objects"].extend(row.json() for row in fn(image,branch))
        except Exception as e:
            arrays["errors"].append(str(e) if isinstance(e,VisionUnavailable) else f"{fn.__name__} detector failed: {type(e).__name__}.")
    return arrays

def fixture():
    c=cv()
    import numpy as np
    p=np.full((600,960,3),236,dtype=np.uint8)
    c.rectangle(p,(0,330),(960,599),(206,216,220),-1)
    for x in (40,270,530,780):
        c.rectangle(p,(x,75),(x+140,297),(155,162,169),-1)
        c.line(p,(x,310),(x+140,310),(52,61,72),8)
    c.rectangle(p,(305,122),(642,457),(250,250,250),-1)
    qr=c.QRCodeEncoder_create().encode("SG-PALLET-042")
    p[161:402,345:586]=c.cvtColor(c.resize(qr,(241,241),interpolation=c.INTER_NEAREST),c.COLOR_GRAY2BGR)
    c.putText(p,"SYNTHETIC FIXTURE - QR CHECK",(34,556),c.FONT_HERSHEY_SIMPLEX,.77,(40,55,65),2,c.LINE_AA)
    res,b=c.imencode(".png",p)
    if not res: raise VisionUnavailable("Unable to encode demo fixture.")
    return b.tobytes()

def frames(path, mime, max_frames=12):
    c=cv()
    if mime in ("image/png","image/jpeg"):
        im=c.imread(str(path),c.IMREAD_COLOR)
        if im is None: raise ValueError("OpenCV could not decode the image.")
        yield 0,0.0,im
        return
    cap=c.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            raise ValueError("Video could not be opened. Re-upload a playable MP4.")
        fps=cap.get(c.CAP_PROP_FPS); count=cap.get(c.CAP_PROP_FRAME_COUNT)
        width=cap.get(c.CAP_PROP_FRAME_WIDTH); height=cap.get(c.CAP_PROP_FRAME_HEIGHT)
        if not all(math.isfinite(v) and v>0 for v in (fps,count,width,height)) or count<1 or count!=int(count):
            raise ValueError("Video does not provide valid frame-rate, frame-count or dimension metadata. Re-upload a playable MP4.")
        n=int(count); duration=n/fps
        if duration>180 or width*height>16_000_000:
            raise ValueError("Videos are limited to three minutes and 16 megapixels per frame.")
        samples=max(1,min(max_frames,math.ceil(duration/2)))
        # Deliberate sparse sampling is documented; losing planned samples is
        # not. Fail the inspection rather than quietly issue a partial report.
        plan=sorted({min(n-1,round(n*j/samples)) for j in range(samples)})
        for i in plan:
            if not cap.set(c.CAP_PROP_POS_FRAMES,i):
                raise ValueError(f"Video decoder could not seek to planned frame {i}. No inspection report was produced; re-upload a playable MP4.")
            ok,frame=cap.read()
            if not ok or frame is None or not frame.size:
                raise ValueError(f"Video decoder could not read planned frame {i}. No inspection report was produced; re-upload a playable MP4.")
            pos=cap.get(c.CAP_PROP_POS_FRAMES)
            if not math.isfinite(pos) or abs(pos-(i+1))>0.01:
                raise ValueError(f"Video decoder could not verify planned frame {i}. No inspection report was produced; re-upload a playable MP4.")
            h,w=frame.shape[:2]
            if h<1 or w<1 or h*w>16_000_000:
                raise ValueError("Decoded video frames exceed the supported dimensions. No inspection report was produced.")
            yield i,round(i/fps,3),frame
    finally:
        cap.release()
