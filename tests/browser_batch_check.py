"""Browser acceptance for bounded recorded-file batch intake, with synthetic media."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import cv2 as cv
import numpy as np
from playwright.sync_api import sync_playwright
from backend.vision import fixture


def wait_ready(base):
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=.4).close()
            return
        except OSError:
            time.sleep(.1)
    raise RuntimeError("Local server did not start")


def run():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        with socket.socket() as bind:
            bind.bind(("127.0.0.1", 0))
            port = bind.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        def start_server():
            return subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1",
                 "--port", str(port), "--workers", "1", "--lifespan", "on"],
                env={**os.environ, "SITEGUARDS_DATA": str(root / "data")}, stdout=subprocess.DEVNULL)
        proc = start_server()
        try:
            wait_ready(base)
            png = root / "first.png"
            png.write_bytes(fixture())
            invalid = root / "rejected.png"
            invalid.write_bytes(b"not an image")
            malformed = root / "failed.mp4"
            malformed.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(256))
            video = root / "valid.mp4"
            writer = cv.VideoWriter(str(video), cv.VideoWriter_fourcc(*"mp4v"), 6, (160, 120))
            assert writer.isOpened()
            for _ in range(12):
                writer.write(np.full((120, 160, 3), 100, dtype=np.uint8))
            writer.release()
            assert video.stat().st_size > 200
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.environ.get("SITEGUARDS_BROWSER") or shutil.which("chromium"), args=["--no-sandbox"])
                ctx = browser.new_context()
                p = ctx.new_page()
                errors = []
                p.on("pageerror", lambda error: errors.append(str(error)))
                p.goto(base)
                p.locator("#authMode").click()
                p.locator("[name=username]").fill("batch.qa")
                p.locator("[name=password]").fill("synthetic-batch-only")
                p.locator("#authGo").click()
                p.locator("#app").wait_for(state="visible")
                p.locator("nav [data-page=sites]").click()
                p.locator("#siteForm [name=name]").fill("Recorded test site")
                p.locator("#siteForm button[type=submit]").click()
                p.get_by_text("Site created.", exact=True).wait_for()

                def select_batch(files):
                    p.locator("#topNew").click()
                    p.get_by_role("button", name="Recorded file batch", exact=True).click()
                    p.locator("#batchForm [name=files]").set_input_files([str(f) for f in files])
                    p.locator("#batchForm button[type=submit]").click()

                # Wrap the real browser fetch without reconstructing multipart
                # bodies: Playwright interception can omit file bytes.
                p.evaluate(r"""()=>{
                    window.batchTestLog=[];window.batchTestMode='';
                    const real=window.fetch.bind(window);
                    window.fetch=async (url,opts={})=>{
                        const post=url==='/api/inspections' && opts.method==='POST';
                        const detail=typeof url==='string' && /^\/api\/inspections\/[a-f0-9]{32}$/.test(url);
                        if(post)window.batchTestLog.push({event:'post'});
                        const res=await real(url,opts);
                        if(post||detail){
                            const data=await res.clone().json();
                            window.batchTestLog.push({event:post?'receipt':'detail',status:res.status,id:data.id,state:data.state});
                            if(post && res.ok){
                                if(window.batchTestMode==='lose')throw new TypeError('Synthetic lost receipt after real server acceptance');
                                if(window.batchTestMode==='hold')await new Promise(resolve=>{window.releaseBatchReceipt=resolve;});
                            }
                        }
                        return res;
                    };
                }""")
                select_batch([png])
                p.get_by_text("Select 2–8 non-empty files, each at most 40 MiB and 160 MiB total.", exact=True).wait_for()
                assert p.evaluate("window.batchTestLog.filter(x=>x.event==='post').length") == 0
                extras = []
                for i in range(9):
                    extra = root / f"excess-{i}.png"
                    extra.write_bytes(png.read_bytes())
                    extras.append(extra)
                select_batch(extras)
                p.get_by_text("Select 2–8 non-empty files, each at most 40 MiB and 160 MiB total.", exact=True).wait_for()
                assert p.evaluate("window.batchTestLog.filter(x=>x.event==='post').length") == 0
                oversized = root / "oversized.mp4"
                with oversized.open("wb") as f:
                    f.truncate(41 * 1024 * 1024)
                select_batch([png, oversized])
                p.get_by_text("Select 2–8 non-empty files, each at most 40 MiB and 160 MiB total.", exact=True).wait_for()
                assert p.evaluate("window.batchTestLog.filter(x=>x.event==='post').length") == 0
                total_large = []
                for i in range(5):
                    fpath = root / f"total-{i}.mp4"
                    with fpath.open("wb") as f:
                        f.truncate(33 * 1024 * 1024)
                    total_large.append(fpath)
                select_batch(total_large)
                p.get_by_text("Select 2–8 non-empty files, each at most 40 MiB and 160 MiB total.", exact=True).wait_for()
                assert p.evaluate("window.batchTestLog.filter(x=>x.event==='post').length") == 0
                select_batch([png, invalid, malformed, video])
                p.get_by_text("4 / 4 settled.", exact=False).wait_for(timeout=90000)
                p.get_by_text("FINISHED", exact=True).wait_for()
                log = p.evaluate("window.batchTestLog")
                assert len([x for x in log if x["event"] == "post"]) == 4, log
                receipt_ids = [x["id"] for x in log if x["event"] == "receipt" and x["status"] == 202]
                assert len(receipt_ids) == 3, (log, p.locator("#batchResults").inner_text())
                # Before any subsequent POST, all earlier accepted records
                # must have had a terminal receipt from the real read API.
                active_id = None
                for event in log:
                    if event["event"] == "post":
                        assert active_id is None, log
                    elif event["event"] == "receipt" and event["status"] == 202:
                        active_id = event["id"]
                    elif event["event"] == "detail" and event.get("id") == active_id and event.get("state") in ("complete","failed"):
                        active_id = None
                assert active_id is None, log
                expected = ["Report ready", "Upload rejected", "Inspection failed", "Report ready"]
                for idx, label in enumerate(expected):
                    assert p.locator(f'[data-batch-row="{idx}"]').get_by_text(label, exact=True).is_visible()
                results = p.request.get(base + "/api/inspections").json()
                assert len(results) == 3
                assert {r["filename"]: r["state"] for r in results} == {"first.png": "complete", "failed.mp4": "failed", "valid.mp4": "complete"}
                for r in results:
                    detail = p.request.get(base + "/api/inspections/" + r["id"]).json()
                    assert detail["source"] == "Recorded file batch"
                    assert detail["claim"] is None
                    assert detail["human_reviews"] == []
                    if r["state"] == "complete":
                        assert detail["vision_report_complete"] is True
                        assert p.request.get(base + "/api/inspections/" + r["id"] + "/export.json").ok
                    else:
                        assert detail["report"] is None
                        assert not p.request.get(base + "/api/inspections/" + r["id"] + "/export.json").ok
                p.set_viewport_size({"width": 390, "height": 844})
                assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
                p.locator('[data-batch-row="0"] button').click()
                p.get_by_role("button", name="Verify stored evidence", exact=True).click()
                p.get_by_text("Stored evidence hashes matched", exact=True).wait_for()
                assert p.get_by_role("link", name="JSON", exact=True).count() == 1
                # Stop while the first real POST is accepted but its receipt is
                # held. The browser must never upload later files or delete the first.
                p.evaluate("window.batchTestLog=[];window.batchTestMode='hold';window.releaseBatchReceipt=null;")
                select_batch([png, video])
                p.wait_for_function("()=>typeof window.releaseBatchReceipt==='function'")
                p.locator("nav [data-page=overview]").click()
                assert p.locator("#batchResults").is_visible()
                p.get_by_role("button", name="Stop remaining uploads", exact=True).click()
                assert p.locator('[data-batch-row="1"]').get_by_text("Not uploaded · stopped", exact=True).is_visible()
                accepted = p.evaluate("window.batchTestLog.find(x=>x.event==='receipt').id")
                p.evaluate("window.releaseBatchReceipt()")
                p.get_by_text("FINISHED", exact=True).wait_for(timeout=60000)
                assert p.locator('[data-batch-row="0"]').get_by_text("Report ready", exact=True).is_visible()
                assert p.evaluate("window.batchTestLog.filter(x=>x.event==='post').length") == 1
                assert p.request.get(base + "/api/inspections/" + accepted).json()["state"] == "complete"

                # A lost receipt after actual server acceptance stops the
                # queue, without retrying the POST.
                p.evaluate("window.batchTestLog=[];window.batchTestMode='lose';")
                select_batch([png, video])
                p.get_by_text("FINISHED", exact=True).wait_for(timeout=30000)
                assert p.locator('[data-batch-row="0"]').get_by_text("Outcome unconfirmed", exact=True).is_visible()
                assert p.locator('[data-batch-row="1"]').get_by_text("Not uploaded · stopped", exact=True).is_visible()
                assert p.evaluate("window.batchTestLog.filter(x=>x.event==='post').length") == 1
                uncertain_id = p.evaluate("window.batchTestLog.find(x=>x.event==='receipt').id")
                assert p.request.get(base + "/api/inspections/" + uncertain_id).ok

                # Restart the real server on the same owned data. No accepted
                # batch metadata in JS or a session-local cache is sufficient.
                proc.terminate()
                proc.wait(timeout=20)
                proc=start_server()
                wait_ready(base)
                # A fresh console, after actual page reload, reconstructs the
                # accepted slot from owned server records without any upload.
                recovered = ctx.new_page()
                recovered.goto(base)
                recovered.locator("#app").wait_for(state="visible")
                recovered.reload()
                recovered.locator("#app").wait_for(state="visible")
                recovery_posts = []
                recovered.on("request",lambda req: recovery_posts.append(req.url) if req.method=="POST" and req.url.endswith("/api/inspections") else None)
                recovered.locator("#topNew").click()
                recovered.get_by_role("button",name="Saved batch records",exact=True).click()
                groups = recovered.request.get(base+"/api/recorded-batches").json()
                group = next(g for g in groups if any(r["id"]==uncertain_id for r in g["records"]))
                assert group["count"]==2
                assert len(group["records"])==1
                region = recovered.locator('[data-saved-batch="'+group["id"]+'"]')
                region.get_by_text("No accepted record found",exact=True).wait_for()
                region.get_by_text("first.png",exact=True).wait_for()
                recovered.get_by_role("button",name="Refresh saved records",exact=True).click()
                region.get_by_text("No accepted record found",exact=True).wait_for()
                assert not region.get_by_text("valid.mp4",exact=True).count()
                assert recovery_posts==[]
                recovered.set_viewport_size({"width":390,"height":844})
                assert recovered.evaluate("document.documentElement.scrollWidth <= innerWidth")
                region.get_by_role("button",name="Open inspection",exact=True).click()
                recovered.get_by_role("button",name="Verify stored evidence",exact=True).wait_for(timeout=60000)
                recovered.close()

                # A second signed-in tab logs out while a real receipt is held.
                # The page clears all batch names and files, no later upload.
                p.evaluate("window.batchTestLog=[];window.batchTestMode='hold';window.releaseBatchReceipt=null;")
                other = ctx.new_page()
                other.goto(base)
                other.locator("#app").wait_for(state="visible")
                select_batch([png, video])
                p.wait_for_function("()=>typeof window.releaseBatchReceipt==='function'")
                old_id = p.evaluate("window.batchTestLog.find(x=>x.event==='receipt').id")
                other.locator("#logout").click()
                p.locator("#login").wait_for(state="visible")
                assert not p.locator("#batchResults").count()
                assert not p.get_by_text("valid.mp4", exact=True).count()
                p.evaluate("window.releaseBatchReceipt()")
                p.wait_for_timeout(1200)
                assert p.evaluate("window.batchTestLog.filter(x=>x.event==='post').length") == 1
                p.evaluate("window.batchTestMode=''")
                p.locator("#authMode").click()
                p.locator("[name=username]").fill("batch.qa.other")
                p.locator("[name=password]").fill("synthetic-batch-only")
                p.locator("#authGo").click()
                p.locator("#app").wait_for(state="visible")
                assert p.request.get(base + "/api/inspections").json() == []
                assert p.request.get(base + "/api/recorded-batches").json() == []
                assert p.request.get(base + "/api/inspections/" + old_id).status == 404
                assert not errors, errors
                browser.close()
            print("PASS browser recorded batch: selection bound; actual PNG and encoded MP4; invalid input rejected and unplayable MP4 failed; no false reports/reviews; serial terminal gating; 390px layout; evidence/JSON; stop remaining after accepted upload; lost receipt not retried; server-backed saved slot recovered after server restart and browser reload with no new POST; missing slot unnamed; shared-session logout clears selection, no later upload, other account isolated.")
        finally:
            proc.terminate()
            proc.wait(timeout=20)


if __name__ == "__main__":
    run()
