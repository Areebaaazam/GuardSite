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
        proc=subprocess.Popen([sys.executable,'-m','uvicorn','backend.app:app','--host','127.0.0.1','--port',str(port)],env={**os.environ,'SITEGUARDS_DATA':temp},stdout=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try: urllib.request.urlopen(base+'/api/health',timeout=.4).close();break
                except OSError: time.sleep(.10)
            png=Path(temp)/'upload.png'; png.write_bytes(fixture())
            with sync_playwright() as pw:
                b=pw.chromium.launch(executable_path=None if os.environ.get('SITEGUARDS_BROWSER')=='managed' else os.environ.get('SITEGUARDS_BROWSER') or shutil.which('chromium') or None,args=['--no-sandbox'])
                p=b.new_page(); errors=[];p.on('pageerror',lambda error:errors.append(str(error)))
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
                p.locator('#reviewForm [name=note]').fill('Browser acceptance: reviewed synthetic sample as a real upload.')
                p.locator('#reviewForm button[type=submit]').click()
                p.get_by_text('Review saved.',exact=True).wait_for()
                with p.expect_download() as download:
                    p.get_by_role('link',name='JSON',exact=True).click()
                import json
                payload=json.loads(Path(download.value.path()).read_text())
                assert payload['evidence_integrity']['status']=='verified'
                assert payload['human_reviews'][0]['note'].startswith('Browser acceptance:')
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
                assert not errors,errors
                p.set_viewport_size({'width':390,'height':844})
                assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
                p.locator('#logout').click()
                p.locator('#authGo').wait_for(state='visible')
                b.close()
            print('PASS Chromium: account registration, site creation, real upload, two-pass + contradicted finding, evidence frame, digest verification, human review JSON export, cancelled then confirmed retention purge and retained audit report, 390px layout, sign-out.')
        finally:
            proc.terminate();proc.wait(timeout=10)
if __name__=='__main__':run()
