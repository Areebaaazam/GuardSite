"""Local browser acceptance check; creates and discards a temporary database."""
import os,shutil,subprocess,sys,tempfile,time,urllib.request,socket
from pathlib import Path
from playwright.sync_api import sync_playwright
from backend.vision import fixture

def run():
    with tempfile.TemporaryDirectory() as temp:
        with socket.socket() as bind:
            bind.bind(('127.0.0.1',0)); port=bind.getsockname()[1]
        base=f'http://127.0.0.1:{port}'
        proc=subprocess.Popen([sys.executable,'-m','uvicorn','backend.app:app','--host','127.0.0.1','--port',str(port),'--workers','1','--lifespan','on'],env={**os.environ,'SITEGUARDS_DATA':temp},stdout=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try: urllib.request.urlopen(base+'/api/health',timeout=.4).close();break
                except OSError: time.sleep(.10)
            png=Path(temp)/'upload.png'; png.write_bytes(fixture())
            with sync_playwright() as pw:
                b=pw.chromium.launch(executable_path=None if os.environ.get('SITEGUARDS_BROWSER')=='managed' else os.environ.get('SITEGUARDS_BROWSER') or shutil.which('chromium') or None,args=['--no-sandbox'])
                context=b.new_context();p=context.new_page(); errors=[];p.on('pageerror',lambda error:errors.append(str(error)))
                p.goto(base)
                p.locator('#authMode').click();p.locator('[name=username]').fill('browser.qa')
                p.locator('[name=password]').fill('local-testing-only');p.locator('#authGo').click()
                p.locator('#app').wait_for(state='visible')
                p.locator('nav [data-page=sites]').click()
                p.locator('#siteForm [name=name]').fill('Browser QA warehouse')
                p.locator('#siteForm button[type=submit]').click()
                p.get_by_text('Site created.',exact=True).wait_for()
                p.locator('#topNew').click()
                p.locator('#upForm input[type=file]').set_input_files(str(png))
                p.locator('#upForm [name=type]').select_option('count')
                p.locator('[name=count_label]').fill('qr');p.locator('[name=count]').fill('0')
                p.locator('#upForm button[type=submit]').click()
                p.get_by_text('contradicted',exact=True).first.wait_for(timeout=20000)
                assert p.locator('#evidenceBoard img').evaluate('(img) => img.complete && img.naturalWidth > 0')
                p.get_by_role('button',name='Verify stored evidence',exact=True).click()
                p.get_by_text('Stored evidence hashes matched',exact=True).wait_for()
                p.locator('#reviewForm [name=status]').select_option('reviewed')
                note='Browser acceptance: reviewed synthetic sample as a real upload.'
                p.locator('#reviewForm [name=note]').fill(note)
                # Terminal websocket close must not trigger another render that
                # silently erases the operator's freshly entered review.
                p.wait_for_timeout(1100)
                assert p.locator('#reviewForm [name=note]').input_value()==note
                assert p.locator('#reviewForm [name=status]').input_value()=='reviewed'
                p.locator('#reviewForm button[type=submit]').click()
                p.get_by_text('Review saved.',exact=True).wait_for()
                p.wait_for_function("()=>document.querySelector('#reviewForm [name=revision]').value==='1'")
                finding_id=p.locator('#reviewForm').get_attribute('data-id')
                # A second actual browser tab opens the exact saved finding
                # from its queue. It must see the persisted decision and note.
                reviewer=context.new_page();reviewer.on('pageerror',lambda error:errors.append(str(error)))
                reviewer.goto(base);reviewer.locator('#app').wait_for(state='visible')
                reviewer.locator('nav [data-page=incidents]').click()
                reviewer.locator('[data-review-finding="'+finding_id+'"]').click()
                reviewer.locator('#reviewForm').wait_for()
                assert reviewer.locator('#reviewForm').get_attribute('data-id')==finding_id
                assert reviewer.locator('#reviewForm [name=note]').input_value()==note
                assert reviewer.locator('#reviewForm [name=status]').input_value()=='reviewed'
                assert reviewer.locator('#reviewForm [name=revision]').input_value()=='1'
                p.locator('#reviewForm [name=status]').select_option('acknowledged')
                ack_note='Browser acceptance: operator acknowledged, no clearance.'
                p.locator('#reviewForm [name=note]').fill(ack_note)
                p.locator('#reviewForm button[type=submit]').click()
                p.wait_for_function("()=>document.querySelector('#reviewForm [name=revision]').value==='2'")
                reviewer.locator('#reviewForm [name=status]').select_option('resolved')
                stale_note='Stale browser draft must not overwrite acknowledgement'
                reviewer.locator('#reviewForm [name=note]').fill(stale_note)
                reviewer.locator('#reviewForm button[type=submit]').click()
                reviewer.get_by_text('The saved review changed. Reload the saved review before submitting another decision.',exact=True).wait_for()
                assert reviewer.locator('#reviewForm [name=note]').input_value()==stale_note
                assert reviewer.locator('#reviewForm [name=revision]').input_value()=='1'
                reviewer.once('dialog',lambda dialog:dialog.accept())
                reviewer.get_by_role('button',name='Reload saved review',exact=True).click()
                reviewer.wait_for_function("()=>document.querySelector('#reviewForm [name=revision]').value==='2'")
                assert reviewer.locator('#reviewForm [name=status]').input_value()=='acknowledged'
                assert reviewer.locator('#reviewForm [name=note]').input_value()==ack_note
                reviewer.close()
                with p.expect_download() as download:
                    p.get_by_role('link',name='JSON',exact=True).click()
                import json
                payload=json.loads(Path(download.value.path()).read_text())
                assert payload['evidence_integrity']['status']=='verified'
                # Real HTTP request through the browser context; exact visible
                # evidence source supports a bounded single range.
                part=p.request.get(base+payload['original_url'],headers={"Range":"bytes=0-63"})
                assert part.status==206
                assert part.body()==png.read_bytes()[:64]
                assert part.headers['content-range'].startswith('bytes 0-63/')

                assert payload['human_reviews'][0]['note']==ack_note
                assert payload['human_reviews'][0]['status']=='acknowledged'
                assert payload['human_reviews'][0]['revision']==2
                # The actual evaluation form supports an explicit class
                # scope and identity-aware matching, and exports evidence status.
                p.locator('nav [data-page=evaluation]').click()
                p.locator('#evalForm [name=inspection_id]').select_option(payload["id"])
                scoped={"class_scope":["qr"],"require_qr_identifier":True,"frames":[{"frame_id":payload["frames"][0]["id"],"objects":[{"label":"qr","identifier":"SG-PALLET-042","box":[.379,.300,.591,.638]}]}]}
                p.locator('#evalForm [name=truth]').fill(json.dumps(scoped))
                with p.expect_response(lambda res:res.url.endswith("/evaluate") and res.request.method=="POST") as scored_response:
                    p.get_by_role('button',name='Compute and export metrics').click()
                assert scored_response.value.status==200,scored_response.value.text()
                p.get_by_text('Scope: qr.',exact=False).wait_for()
                p.get_by_text('QR identity: exact decoded identifier',exact=False).wait_for()
                with p.expect_download() as evaluation:
                    p.get_by_role('link',name='Download metrics JSON').click()
                scored=json.loads(Path(evaluation.value.path()).read_text())
                assert scored["class_scope"]==["qr"] and scored["require_qr_identifier"] is True
                assert scored["evidence_integrity_status"]=="verified"
                assert scored["variants"]["two_pass_overlap"]["tp"]==1
                assert scored["per_frame"][payload["frames"][0]["id"]]["two_pass_overlap"]["tp"]==1
                p.locator('nav [data-page=overview]').click()
                p.locator('[data-run="'+payload["id"]+'"]').click()

                p.once('dialog',lambda dialog:dialog.dismiss())
                p.get_by_role('button',name='Remove stored evidence media',exact=True).click()
                assert p.locator('#evidenceBoard img').is_visible()
                p.once('dialog',lambda dialog:dialog.accept())
                p.get_by_role('button',name='Remove stored evidence media',exact=True).click()
                p.get_by_text('Evidence media removed',exact=True).wait_for()
                assert not p.locator('#evidenceBoard img').count()
                assert p.request.get(base+payload['original_url']).status==410
                with p.expect_download() as retained_download:
                    p.get_by_role('link',name='JSON',exact=True).click()
                retained=json.loads(Path(retained_download.value.path()).read_text())
                assert retained['retention_state']=='purged'
                assert retained['evidence_integrity']['status']=='media_purged'
                assert retained['human_reviews'][0]['note'].startswith('Browser acceptance:')
                assert not (Path(temp)/'media'/retained['id']).exists()
                # Recreate an old persisted incomplete report only in this
                # disposable workspace. Actual review UI and API must now
                # preserve the prior acknowledgement but reject any new one.
                import sqlite3
                legacy_report=retained['report']
                legacy_report['agents'][0]['status']='degraded'
                legacy_report['agents'][0]['errors']=['Historical synthetic detector failure']
                with sqlite3.connect(Path(temp)/'workspace.sqlite3') as db:
                    db.execute("UPDATE inspection SET report=? WHERE id=?",(json.dumps(legacy_report),retained['id']))
                p.locator('nav [data-page=incidents]').click()
                queue_row=p.locator('tr').filter(has=p.locator('[data-review-finding="'+finding_id+'"]'))
                queue_row.get_by_text('Historical incomplete evidence · read-only',exact=True).wait_for()
                queue_row.locator('[data-review-finding="'+finding_id+'"]').click()
                p.get_by_text('Historical incomplete evidence · read-only.',exact=True).wait_for()
                p.get_by_text('Prior saved decision (historical)',exact=True).wait_for()
                assert p.get_by_text(ack_note,exact=True).is_visible()
                assert not p.locator('#reviewForm').count()
                assert not p.get_by_role('link',name='PDF',exact=True).count()
                legacy_url=base+'/api/inspections/'+retained['id']
                assert p.request.put(legacy_url+'/review/'+finding_id,data={'status':'resolved','note':'Blocked synthetic resolution','revision':2}).status==409
                legacy=p.request.get(legacy_url+'/export.json').json()
                assert legacy['vision_report_complete'] is False
                assert legacy['human_reviews'][0]['status']=='acknowledged'
                assert legacy['human_reviews'][0]['revision']==2
                # An actual invalid MP4 with an ftyp header enters the decoder;
                # the operator sees explicit failure and no completed report.
                malformed=Path(temp)/'unplayable.mp4'
                malformed.write_bytes(b'\x00\x00\x00\x18ftypmp42'+bytes(256))
                p.locator('#topNew').click()
                p.locator('#upForm input[type=file]').set_input_files(str(malformed))
                p.locator('#upForm button[type=submit]').click()
                p.get_by_text('Video could not be opened. Re-upload a playable MP4.',exact=True).wait_for(timeout=20000)
                p.get_by_text('Inspection failed. No findings or report were produced. Correct the error above and re-upload to retry.',exact=True).wait_for()
                assert not p.get_by_role('link',name='JSON',exact=True).count()
                assert not errors,errors
                p.set_viewport_size({'width':390,'height':844})
                assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
                # A second tab shares the browser session and must also lose
                # the previous workspace on sign-out. Separately hold a real
                # successful old-account response across the account switch,
                # deliberately omitting abort in this test-only wrapper.
                # Model an authorized webcam permission result arriving
                # after navigation and sign-out. No physical camera is used.
                p.locator('#topNew').click()
                p.evaluate("""()=>{
                    Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:()=>new Promise(resolve=>{
                        window.releaseOldCamera=()=>resolve({getTracks:()=>[{stop:()=>{window.oldCameraStopped=true;}}]});
                    })});
                }""")
                p.get_by_role('button',name='Start webcam preview').click()
                p.wait_for_function("()=>typeof window.releaseOldCamera==='function'",polling=100)
                p.locator('nav [data-page=overview]').click()
                p.get_by_role('button',name='upload.png',exact=True).wait_for()
                peer=context.new_page();peer.goto(base)
                peer.locator('#app').wait_for(state='visible')
                peer.get_by_role('button',name='upload.png',exact=True).wait_for()
                p.bring_to_front()
                old_view=p.evaluate("viewReference")
                former_cookie=next(c['value'] for c in context.cookies() if c['name']=='sg_session')
                path='/api/inspections/'+retained['id']
                p.evaluate("""path => {
                    const real=window.fetch.bind(window);
                    let captured=false;
                    window.fetch=(input,options={})=>{
                        if(input===path&&!captured){
                            captured=true;
                            return real(input,{...options,signal:undefined}).then(response=>new Promise(resolve=>{
                                window.releaseOldRun=()=>resolve(response);
                            }));
                        }
                        return real(input,options);
                    };
                }""",path)
                p.get_by_role('button',name='upload.png',exact=True).click()
                p.wait_for_function("()=>typeof window.releaseOldRun==='function'",polling=100)
                p.route('**/api/auth/logout',lambda route:route.abort(),times=1)
                p.locator('#logout').click()
                p.locator('#retryLogout').wait_for(state='visible')
                assert p.locator('#authGo').is_disabled()
                assert p.locator('#main').inner_html()==''
                assert p.locator('#userTag').inner_text()==''
                assert p.evaluate("state.user===null && state.runs.length===0 && state.sites.length===0 && !viewReference")
                p.locator('#retryLogout').click()
                p.locator('#authGo').wait_for(state='visible')
                p.wait_for_function("()=>!document.querySelector('#authGo').disabled")
                peer.locator('#login').wait_for(state='visible')
                assert peer.locator('#main').inner_html()==''
                p.locator('#authMode').click();p.locator('[name=username]').fill('browser.second')
                p.locator('[name=password]').fill('local-testing-only');p.locator('#authGo').click()
                p.locator('#app').wait_for(state='visible')
                assert p.locator('#userTag').inner_text()=='browser.second'
                p.evaluate("window.releaseOldRun();window.releaseOldCamera()")
                p.wait_for_function("()=>window.oldCameraStopped===true",polling=100)
                p.wait_for_timeout(400)
                assert p.get_by_text('No inspections yet.',exact=False).is_visible()
                assert p.evaluate("state.inspection===null && state.runs.length===0 && state.sites.length===0")
                assert 'upload.png' not in p.locator('#main').inner_html()
                stale={'X-Siteguards-View':old_view}
                assert p.request.post(base+'/api/sites',headers=stale,data={'name':'Stale write','mode':'warehouse'}).status==409
                assert p.request.post(base+'/api/auth/logout',headers=stale).status==409
                assert p.request.get(base+'/api/auth/me').json()['username']=='browser.second'
                assert p.request.get(base+'/api/sites').json()==[]
                old_context=b.new_context()
                old_context.add_cookies([{'name':'sg_session','value':former_cookie,'url':base}])
                assert old_context.request.get(base+'/api/auth/me').status==401
                # Exercise full record deletion on a separate real upload.
                p.locator('nav [data-page=sites]').click()
                p.locator('#siteForm [name=name]').fill('Second workspace retention QA')
                p.locator('#siteForm button[type=submit]').click()
                p.get_by_text('Site created.',exact=True).wait_for()
                p.locator('#topNew').click()
                p.locator('#upForm input[type=file]').set_input_files(str(png))
                p.locator('#upForm [name=type]').select_option('manual')
                p.locator('[name=note]').fill('Disposable private claim')
                p.locator('#upForm button[type=submit]').click()
                p.get_by_text('manual claim',exact=True).wait_for(timeout=20000)
                p.get_by_role('button',name='Show this evidence',exact=True).last.click()
                p.locator('#reviewForm [name=note]').fill('Disposable private review')
                p.locator('#reviewForm button[type=submit]').click()
                p.get_by_text('Review saved.',exact=True).wait_for()
                rid=p.evaluate("state.inspection.id")
                p.once('dialog',lambda dialog:dialog.dismiss())
                p.get_by_role('button',name='Delete entire inspection record',exact=True).click()
                assert p.request.get(base+'/api/inspections/'+rid).status==200
                p.once('dialog',lambda dialog:dialog.accept('DELETE INSPECTION'))
                p.get_by_role('button',name='Delete entire inspection record',exact=True).click()
                p.get_by_text('Inspection record deleted.',exact=True).wait_for()
                assert p.request.get(base+'/api/inspections/'+rid).status==404
                assert p.request.get(base+'/api/inspections/'+rid+'/export.json').status==404
                assert not (Path(temp)/'media'/rid).exists()
                assert 'Disposable private claim' not in p.locator('#main').inner_html()
                assert 'Disposable private review' not in p.request.get(base+'/api/incidents').text()
                assert not p.request.get(base+'/api/inspections').json()
                import sqlite3
                with sqlite3.connect(Path(temp)/'workspace.sqlite3') as db:
                    assert db.execute('SELECT action,payload FROM audit WHERE subject=?',(rid,)).fetchall()==[('inspection_record_deleted',None)]
                    assert db.execute('SELECT id FROM inspection WHERE id=?',(payload['id'],)).fetchone()
                assert not errors,errors
                p.locator('#logout').click()
                p.locator('#authGo').wait_for(state='visible')
                p.wait_for_function("()=>!document.querySelector('#authGo').disabled")
                b.close()
            print('PASS Chromium: unplayable video failed without a report, account registration, site creation, real upload, two-pass + contradicted finding, evidence frame, digest verification, human review JSON export, class-scoped exact QR evaluation and metrics JSON export, cancelled then confirmed retention purge and retained audit report, 390px layout, sign-out failure/retry, two-tab clearing, exact finding reopened, saved review prefilled, stale resolution rejected and latest acknowledgement reloaded, historical incomplete review read-only in detail and queue with prior decision preserved, held old response fenced, synthetic late camera acquisition stopped, stale read/write/logout blocked, old cookie revoked; separate full record deletion cancelled then explicitly typed and confirmed, source/report/review removed, minimal deletion marker verified.')
        finally:
            proc.terminate();proc.wait(timeout=10)
def run_detector_failure():
    # No fake detections: run the real backend with a deliberately missing
    # local model and a genuine QR image generated by OpenCV.
    with tempfile.TemporaryDirectory() as temp:
        with socket.socket() as bind:
            bind.bind(('127.0.0.1',0)); port=bind.getsockname()[1]
        base=f'http://127.0.0.1:{port}'
        env={**os.environ,'SITEGUARDS_DATA':temp,'SITEGUARDS_PRIMARY_WEIGHTS':str(Path(temp)/'missing-model.pt')}
        proc=subprocess.Popen([sys.executable,'-m','uvicorn','backend.app:app','--host','127.0.0.1','--port',str(port),'--workers','1','--lifespan','on'],env=env,stdout=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try: urllib.request.urlopen(base+'/api/health',timeout=.4).close();break
                except OSError: time.sleep(.10)
            png=Path(temp)/'upload.png'; png.write_bytes(fixture())
            with sync_playwright() as pw:
                b=pw.chromium.launch(executable_path=None if os.environ.get('SITEGUARDS_BROWSER')=='managed' else os.environ.get('SITEGUARDS_BROWSER') or shutil.which('chromium') or None,args=['--no-sandbox'])
                p=b.new_page(); errors=[];p.on('pageerror',lambda error:errors.append(str(error)))
                p.goto(base)
                p.locator('#authMode').click()
                p.locator('[name=username]').fill('browser.failure')
                p.locator('[name=password]').fill('local-testing-only');p.locator('#authGo').click()
                p.locator('#app').wait_for(state='visible')
                p.locator('nav [data-page=sites]').click()
                p.locator('#siteForm [name=name]').fill('Synthetic detector failure QA')
                p.locator('#siteForm button[type=submit]').click()
                p.get_by_text('Site created.',exact=True).wait_for()
                p.locator('#topNew').click()
                p.locator('#upForm input[type=file]').set_input_files(str(png))
                p.locator('#upForm [name=type]').select_option('count')
                p.locator('[name=count_label]').fill('qr');p.locator('[name=count]').fill('0')
                p.locator('#upForm button[type=submit]').click()
                p.get_by_text('Vision processing was incomplete (Primary Inspector).',exact=False).wait_for(timeout=20000)
                p.get_by_text('Inspection failed. No findings or report were produced.',exact=False).wait_for()
                assert not p.get_by_role('link',name='JSON',exact=True).count()
                assert not p.get_by_role('link',name='PDF',exact=True).count()
                assert not p.get_by_role('link',name='CSV',exact=True).count()
                p.get_by_role('button',name='Verify stored evidence',exact=True).click()
                p.get_by_text('Stored evidence hashes matched',exact=True).wait_for()
                assert not errors,errors
                b.close()
            print('PASS Chromium: real unavailable primary model prevented completed report despite decodable QR; failure shown, exports absent and original/evidence hashes matched.')
        finally:
            proc.terminate();proc.wait(timeout=10)

if __name__=='__main__':
    run()
    run_detector_failure()
