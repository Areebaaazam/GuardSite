"""Generate only the explicitly synthetic public inspection sample."""
import argparse, hashlib, json
from pathlib import Path
import cv2
import numpy as np
from backend import vision, pipeline

parser = argparse.ArgumentParser()
parser.add_argument('output', type=Path)
args = parser.parse_args()
output = args.output
output.mkdir(parents=True, exist_ok=True)
blob = vision.fixture()
img = cv2.imdecode(np.frombuffer(blob, dtype=np.uint8), cv2.IMREAD_COLOR)
claim = {"type":"count", "label":"qr", "count":0}
record = pipeline.run(
    [({"id":"synthetic-frame-000", "timestamp":0.0},img)],
    {"source":"Synthetic fixture","rules":[]}, claim, vision.observe, lambda *a:None)
def only_public(o):
    return {key:o[key] for key in ('box','provider','label','identifier')}
def branch(name):
    return [only_public(o) for o in record['observations'][name]['synthetic-frame-000'] if o['label']=='qr']
a,b = branch('primary'),branch('verifier')
count = [x for x in record['findings'] if x['label']=='count_claim']
assert len(count)==1 and count[0]['status']=='contradicted'
assert len(a)==len(b)==1 and a[0]['identifier']==b[0]['identifier']=='SG-PALLET-042'
iou = pipeline.overlap(a[0]['box'],b[0]['box'])
assert iou >= .30
sha = hashlib.sha256(blob).hexdigest()
manifest={
  "schema":"guardsite.synthetic.replay.v1",
  "mode":"saved_synthetic_fixture", "opencv_version":cv2.__version__,
  "description":"Generated geometry only; no real workplace footage. These are saved outputs from actual QR computation on the bundled test frame. This page does not compute detections.",
  "frame":{"index":0,"timestamp_seconds":0,"width":img.shape[1],"height":img.shape[0],"asset":"fixture.png","sha256":sha},
  "claim":claim, "passes":{"primary":a,"verifier":b},
  "finding":{"status":"contradicted","matched_qr":1,"box":a[0]["box"],"box_iou":round(iou,6),"text":count[0]["final"]},
  "limits":["Only QR outputs are shown. This is not a PPE or real-world safety evaluation.", "Both QR passes use the same decoder with different preprocessing.", "Other inventory and conditions cannot be inferred from one synthetic frame."]
}
grey=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
threshold=cv2.threshold(grey,0,255,cv2.THRESH_BINARY|cv2.THRESH_OTSU)[1]
assert cv2.imwrite(str(output/'fixture-threshold.png'),threshold)
manifest['frame']['pass_b_asset']='fixture-threshold.png'
manifest['frame']['pass_b_sha256']=hashlib.sha256((output/'fixture-threshold.png').read_bytes()).hexdigest()
data=json.dumps(manifest,indent=2)
(output/'fixture.png').write_bytes(blob)
(output/'evidence.json').write_text(data+'\n',encoding='utf-8')
(output/'fixture.js').write_text('window.GUARDSITE_FIXTURE = '+data+';\n',encoding='utf-8')
print(f'Fixture sha256 {sha}; QR {a[0]["identifier"]}; IoU {iou:.6f}; {count[0]["final"]}')
