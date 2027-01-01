"""Reproducible recorded QR localization/identity check on generated media only.

Runs the real local inspection API, OpenCV decoder and both observation passes.
The labels derive from rendered geometry before inference; no detector's output
is used to establish truth. This is deliberately NOT a workplace safety or
pedestrian benchmark. No internet, external footage or optional weights. A separate person-only
negative control can expose false positives but cannot measure human recall.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

import cv2 as cv
import numpy as np
from fastapi.testclient import TestClient
from backend import app as svc

W, H, FPS, SEGMENT_SECONDS = 640, 480, 6, 2
# Each case contains all visible QR symbols on an artificial scene. The final
# small-symbol case intentionally probes the resolution limit without forcing a
# successful decode. Blank case has no QR; all frames consist of generated pixels.
CASES = [
    ("large_center", [("SG-EVAL-A", 200, 100, 200, 0, 255)]),
    ("two_separated", [("SG-EVAL-B", 55, 105, 150, 0, 255),
                       ("SG-EVAL-C", 405, 225, 150, 0, 255)]),
    ("blank_control", []),
    ("off_center", [("SG-EVAL-D", 410, 25, 150, 0, 255)]),
    ("lower_contrast", [("SG-EVAL-E", 210, 180, 150, 90, 180)]),
    ("small_symbol", [("SG-EVAL-F", 325, 160, 25, 0, 255)]),
]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def render(symbols):
    img = np.full((H, W, 3), 207, dtype=np.uint8)
    cv.rectangle(img, (5, 325), (630, 475), (172, 181, 186), -1)
    cv.line(img, (10, 328), (630, 328), (98, 106, 114), 2)
    objects = []
    for identifier, x, y, size, black, white in symbols:
        matrix = cv.QRCodeEncoder_create().encode(identifier)
        # The OpenCV encoder includes two quiet-zone modules. The black
        # module footprint is used to label the symbol (not the quiet zone).
        shape = cv.resize(matrix, (size, size), interpolation=cv.INTER_NEAREST)
        yy, xx = np.where(shape == 0)
        assert xx.size
        painted = np.where(shape == 0, black, white).astype(np.uint8)
        img[y:y+size, x:x+size] = cv.cvtColor(painted, cv.COLOR_GRAY2BGR)
        objects.append({"label": "qr", "identifier": identifier,
                        "box": [(x+int(xx.min()))/W, (y+int(yy.min()))/H,
                                (x+int(xx.max())+1)/W, (y+int(yy.max())+1)/H]})
    return img, objects


def generate(path):
    writer = cv.VideoWriter(str(path), cv.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    if not writer.isOpened():
        raise RuntimeError("MP4 encoder unavailable")
    labels = []
    try:
        for i, (name, symbols) in enumerate(CASES):
            img, objects = render(symbols)
            for _ in range(FPS*SEGMENT_SECONDS):
                writer.write(img)
            labels.append({"case": name, "number": i*FPS*SEGMENT_SECONDS,
                           "timestamp": i*SEGMENT_SECONDS, "objects": objects})
    finally:
        writer.release()
    return labels


def benchmark(output: Path):
    if any(os.getenv(v) for v in ("SITEGUARDS_PRIMARY_WEIGHTS", "SITEGUARDS_VERIFIER_WEIGHTS")):
        raise RuntimeError("Run this reproducible benchmark with bundled detectors, not optional model weights.")
    output.mkdir(parents=True, exist_ok=True)
    path = output/"generated-qr-scenes.mp4"
    if path.exists() or (output/"recorded-qr-results.json").exists():
        raise FileExistsError("Choose a fresh output directory; existing evidence is not overwritten.")
    labels = generate(path)
    source_sha = sha(path.read_bytes())
    previous_data = svc.DATA
    try:
        with tempfile.TemporaryDirectory() as directory:
            svc.DATA = Path(directory)
            with TestClient(svc.app,base_url="http://localhost") as client:
                assert client.post("/api/auth/register",json={"username":"fixture.operator","password":"generated-fixture-only"}).status_code==201
                site = client.post("/api/sites",json={"name":"Generated QR scenes only","mode":"warehouse"}).json()["id"]
                with path.open("rb") as stream:
                    receipt = client.post("/api/inspections",data={"site_id":site,"source":"Synthetic generated QR benchmark"},files={"file":(path.name,stream,"video/mp4")})
                assert receipt.status_code==202,receipt.text
                ident=receipt.json()["id"]
                deadline=time.monotonic()+90
                while time.monotonic()<deadline:
                    detail=client.get("/api/inspections/"+ident).json()
                    if detail["state"] in ("complete","failed"):break
                    time.sleep(.15)
                assert detail["state"]=="complete" and detail["vision_report_complete"] is True,detail.get("error")
                assert detail["sha"]==source_sha
                frames=detail["frames"]
                assert [(f["number"],f["timestamp"]) for f in frames]==[(x["number"],x["timestamp"]) for x in labels],frames
                ground=[]
                for x,f in zip(labels,frames):
                    retrieved=client.get("/api/inspections/"+ident+"/frames/"+f["id"])
                    assert retrieved.status_code==200 and sha(retrieved.content)==f["sha256"]
                    ground.append({"frame_id":f["id"],"objects":x["objects"]})
                payload={"class_scope":["qr"],"require_qr_identifier":True,"iou_threshold":.5,"frames":ground}
                response=client.post("/api/inspections/"+ident+"/evaluate",json=payload)
                assert response.status_code==200,response.text
                result=response.json()
                assert result["evidence_integrity_status"]=="verified"
                assert result["source_sha256"]==source_sha and result["class_scope"]==["qr"] and result["require_qr_identifier"]
                assert result["sampled_frame_count"]==len(labels) and result["unlabeled_sampled_frames"]==0
                # The scene contains only generated geometry and QR patterns.
                # This is a negative-only control for bundled HOG person
                # detectors; it cannot measure human detection recall.
                control=client.post("/api/inspections/"+ident+"/evaluate",json={
                    "class_scope":["person"],"frames":[{"frame_id":f["id"],"objects":[]} for f in frames]})
                assert control.status_code==200,control.text
                control=control.json()
                assert all(v["tp"]==v["fn"]==0 and v["recall"] is None for v in control["variants"].values())
                cases=[]
                for label,frame in zip(labels,frames):
                    by_branch={branch:[{k:p[k] for k in ("identifier","box","provider")} for p in detail["report"]["observations"][branch][frame["id"]] if p["label"]=="qr"] for branch in ("primary","verifier")}
                    values=result["per_frame"][frame["id"]]
                    expected_ids={o["identifier"] for o in label["objects"]}
                    for variant in ("primary_only","verifier_only","two_pass_overlap"):
                        m=values[variant]
                        assert m["tp"]+m["fn"]==len(expected_ids)
                    cases.append({**label,"evidence_frame_sha256":frame["sha256"],"decoded":by_branch,"metrics":values,"person_negative_control":control["per_frame"][frame["id"]]})
                # Cross-check frame accounting independently with aggregate counts.
                for variant in result["variants"]:
                    for name in ("tp","fp","fn"):
                        assert sum(q["metrics"][variant][name] for q in cases)==result["variants"][variant][name]
                manifest={"schema":"guardsite.generated_recorded_qr_eval.v1","opencv_version":cv.__version__,
                          "source_sha256":source_sha,"width":W,"height":H,"fps":FPS,
                          "duration_seconds":len(CASES)*SEGMENT_SECONDS,"evaluated_sampled_frames":len(cases),
                          "class_scope":["qr"],"exact_qr_identity":True,"iou_threshold":.5,
                          "ground_truth_objects":sum(len(x["objects"]) for x in labels),
                          "evidence_integrity":result["evidence_integrity_status"],
                          "variants":result["variants"],"person_negative_control":control["variants"],"cases":cases,
                          "limitations":["Generated pixel geometry, six sampled frames of one short MP4.",
                            "No positive pedestrian examples or PPE evaluation. Person-only negative control measures false positives on these scenes and cannot estimate person recall. No real-world, operational or safety accuracy claim.",
                            "Both QR passes use OpenCV decoding with different preprocessing; overlap is not statistically independent evidence.",
                            "The synthetic clip goes through the normal recorded-upload endpoint, not the special demo endpoint."]}
                outfile=output/"recorded-qr-results.json"
                outfile.write_text(json.dumps(manifest,indent=2,sort_keys=True)+"\n",encoding="utf-8")
                print(json.dumps({"source_sha256":source_sha,"sampled_frames":len(cases),"objects":manifest["ground_truth_objects"],
                                  "evidence_integrity":manifest["evidence_integrity"],"variants":manifest["variants"],"person_negative_control":manifest["person_negative_control"]},indent=2))
                return manifest
    finally:
        svc.DATA=previous_data


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path,help="fresh folder for generated MP4 and measured JSON")
    benchmark(parser.parse_args().output)
