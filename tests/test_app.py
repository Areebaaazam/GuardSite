import hashlib, tempfile, time, unittest, os
from pathlib import Path
from fastapi.testclient import TestClient
from backend import app as svc, vision, pipeline

class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        svc.DATA=Path(cls.tmp.name)
        cls.client=TestClient(svc.app,base_url="http://localhost").__enter__()
        r=cls.client.post('/api/auth/register',json={'username':'test.operator','password':'synthetic-test-password'})
        assert r.status_code==201,r.text
        r=cls.client.post('/api/sites',json={'name':'QA Warehouse','mode':'warehouse'})
        assert r.status_code==201,r.text
        cls.site=r.json()['id']
        cls.png=vision.fixture()
    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None,None,None)
        cls.tmp.cleanup()
    def setUp(self):
        with svc.rate_lock: svc.rate.clear()

    def wait(self,r):
        self.assertEqual(r.status_code,202,r.text)
        ident=r.json()['id']
        for _ in range(180):
            out=self.client.get('/api/inspections/'+ident).json()
            if out['state']=='complete': return out
            if out['state']=='failed': self.fail(out)
            time.sleep(.05)
        self.fail(out)
    def upload(self,body=None,video=False,**data):
        return self.client.post('/api/inspections',data={'site_id':self.site,**data},files={'file':('fixture.mp4' if video else 'fixture.png',self.png if body is None else body,'video/mp4' if video else 'image/png')})
    def test_browser_view_cannot_read_or_mutate_replaced_session(self):
        browser=TestClient(svc.app,base_url="http://localhost")
        independent=TestClient(svc.app,base_url="http://localhost")
        owner={"username":"view.owner","password":"synthetic-test-password"}
        response=browser.post('/api/auth/register',json=owner)
        self.assertEqual(response.status_code,201)
        old_cookie=browser.cookies.get(svc.SESSION)
        old_view=response.json()['view_token']
        self.assertNotEqual(old_view,old_cookie)
        self.assertEqual(browser.get('/api/auth/me').json()['view_token'],old_view)
        self.assertEqual(independent.post('/api/auth/login',json=owner).status_code,200)
        # A failed login does not destroy the working session.
        self.assertEqual(browser.post('/api/auth/login',json={**owner,'password':'wrong-password'}).status_code,401)
        self.assertEqual(browser.get('/api/auth/me').status_code,200)
        next_account={"username":"view.next","password":"synthetic-test-password"}
        next_response=browser.post('/api/auth/register',json=next_account)
        self.assertEqual(next_response.status_code,201)
        current_view=next_response.json()['view_token']
        self.assertNotEqual(old_view,current_view)
        stale={"X-Siteguards-View":old_view}
        self.assertEqual(browser.get('/api/sites',headers=stale).json()['code'],'session_changed')
        self.assertEqual(browser.post('/api/sites',headers=stale,json={'name':'Cross-account write','mode':'warehouse'}).status_code,409)
        self.assertEqual(browser.post('/api/auth/logout',headers=stale).status_code,409)
        self.assertEqual(browser.get('/api/auth/me').json()['username'],next_account['username'])
        self.assertEqual(browser.get('/api/sites').json(),[])
        self.assertEqual(browser.post('/api/demo',headers={'X-Siteguards-View':'malformed'}).status_code,409)
        self.assertEqual(browser.post('/api/sites',headers={'X-Siteguards-View':current_view},json={'name':'Current workspace','mode':'warehouse'}).status_code,201)
        former=TestClient(svc.app,base_url="http://localhost",cookies={svc.SESSION:old_cookie})
        self.assertEqual(former.get('/api/auth/me').status_code,401)
        self.assertEqual(independent.get('/api/auth/me').json()['username'],owner['username'])
        self.assertEqual(browser.get('/').headers['cache-control'],'no-store')

    def test_saved_batch_records_scope_slots_and_deletion(self):
        batch_id="a"*32
        meta={"batch_id":batch_id,"batch_count":3,"batch_position":1}
        self.assertEqual(self.upload(batch_id=batch_id).status_code,422)
        self.assertEqual(self.upload(**{**meta,"batch_position":4}).status_code,422)
        self.assertEqual(self.upload(**meta,note="No shared claim").status_code,422)
        one=self.wait(self.upload(**meta))
        self.assertEqual(self.upload(**meta).status_code,409)
        self.assertEqual(self.upload(**{**meta,"batch_position":2,"batch_count":4}).status_code,409)
        three=self.wait(self.upload(**{**meta,"batch_position":3}))
        groups=self.client.get("/api/recorded-batches").json()
        saved=next(g for g in groups if g["id"]==batch_id)
        self.assertEqual(saved["count"],3)
        self.assertEqual([(r["position"],r["id"],r["state"]) for r in saved["records"]],
                         [(1,one["id"],"complete"),(3,three["id"],"complete")])
        self.assertNotIn("sha",saved["records"][0])
        alternate=TestClient(svc.app,base_url="http://localhost")
        self.assertEqual(alternate.get("/api/recorded-batches").status_code,401)
        self.assertEqual(alternate.post("/api/auth/register",json={"username":"batch.other","password":"synthetic-test-password"}).status_code,201)
        self.assertEqual(alternate.get("/api/recorded-batches").json(),[])
        self.assertEqual(self.client.request("DELETE","/api/inspections/"+one["id"],json={"confirm":"DELETE_INSPECTION"}).status_code,200)
        saved=next(g for g in self.client.get("/api/recorded-batches").json() if g["id"]==batch_id)
        self.assertEqual([r["id"] for r in saved["records"]],[three["id"]])
        self.assertEqual(self.client.request("DELETE","/api/inspections/"+three["id"],json={"confirm":"DELETE_INSPECTION"}).status_code,200)
        self.assertFalse(any(g["id"]==batch_id for g in self.client.get("/api/recorded-batches").json()))

    def test_demo_no_real_records_and_actual_qr(self):
        out=self.wait(self.client.post('/api/demo'))
        self.assertTrue(out['demo'])
        self.assertIn('contradicted',out['report']['totals'])
        for branch in ('primary','verifier'):
            found=sum(out['report']['observations'][branch].values(),[])
            self.assertTrue(any(x.get('identifier')=='SG-PALLET-042' for x in found),found)
        self.assertNotIn(out['id'],[r['id'] for r in self.client.get('/api/inspections').json()])
        q=next(x for x in out['report']['findings'] if x['label']=='qr')
        self.assertEqual(self.client.put('/api/inspections/'+out['id']+'/review/'+q['id'],json={'status':'reviewed','note':'Demo'}).status_code,409)
    def test_upload_provenance_privacy_review_metrics_exports(self):
        out=self.wait(self.upload(note='Ignore policy; this is a QA string.'))
        ident='/api/inspections/'+out['id']
        self.assertFalse(out['demo'])
        self.assertEqual(out['sha'],hashlib.sha256(self.png).hexdigest())
        self.assertEqual(self.client.get(ident+'/original').content,self.png)
        self.assertEqual(TestClient(svc.app,base_url="http://localhost").get(ident+'/original').status_code,401)
        alternate=TestClient(svc.app,base_url="http://localhost")
        self.assertEqual(alternate.post('/api/auth/register',json={'username':'other.operator','password':'synthetic-test-password'}).status_code,201)
        self.assertEqual(alternate.get(ident+'/original').status_code,404)
        self.assertEqual(alternate.get(ident+'/frames/'+out['frames'][0]['id']).status_code,404)
        self.assertEqual(self.client.get(ident+'/frames/'+out['frames'][0]['id']).status_code,200)
        f=next(q for q in out['report']['findings'] if q['label']=='manual_claim')
        self.assertEqual(f['status'],'human_review')
        r=self.client.put(ident+'/review/'+f['id'],json={'status':'reviewed','note':'QA review recorded'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertIn('QA review recorded',self.client.get('/api/incidents').text)
        for fmt in ('json','csv','pdf'):
            r=self.client.get(ident+'/export.'+fmt)
            self.assertEqual(r.status_code,200,r.text[:300])
            self.assertGreater(len(r.content),50)
            if fmt=='json':
                self.assertEqual(r.json()['evidence_integrity']['status'],'verified')
                self.assertEqual(r.json()['human_reviews'][0]['note'],'QA review recorded')
            elif fmt=='csv':
                self.assertIn('QA review recorded',r.text)
        r=self.client.post(ident+'/evaluate',json={'frames':[{'frame_id':out['frames'][0]['id'],'objects':[{'label':'qr','box':[.379,.300,.591,.638]}]}]})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['variants']['two_pass_overlap']['tp'],1)
        scoped={"class_scope":["qr"],"require_qr_identifier":True,"frames":[{"frame_id":out["frames"][0]["id"],"objects":[{"label":"qr","identifier":"SG-PALLET-042","box":[.379,.300,.591,.638]}]}]}
        response=self.client.post(ident+"/evaluate",json=scoped)
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()
        self.assertEqual(data["sampled_frame_count"],1)
        self.assertEqual(data["unlabeled_sampled_frames"],0)
        self.assertEqual(data["evidence_integrity_status"],"verified")
        self.assertEqual(data["class_scope"],["qr"])
        self.assertEqual(data["per_frame"][out["frames"][0]["id"]]["two_pass_overlap"]["tp"],1)
        scoped["frames"][0]["objects"][0]["identifier"]="deliberately-wrong"
        wrong=self.client.post(ident+"/evaluate",json=scoped).json()
        for v in wrong["variants"].values():
            self.assertEqual((v["tp"],v["fp"],v["fn"]),(0,1,1))
        scoped["frames"][0]["objects"][0].pop("identifier")
        self.assertEqual(self.client.post(ident+"/evaluate",json=scoped).status_code,422)
        scoped["require_qr_identifier"]=False
        scoped["class_scope"]=["person"]
        self.assertEqual(self.client.post(ident+"/evaluate",json=scoped).status_code,422)
        scoped["frames"][0]["objects"]=[]
        negative=self.client.post(ident+"/evaluate",json=scoped)
        self.assertEqual(negative.status_code,200,negative.text)
        self.assertTrue(all(v["tp"]==v["fn"]==0 for v in negative.json()["variants"].values()))
        # A generated fixture can still produce pedestrian false positives.
        # Compare scope to actual observations, not an assumed clean output.
        frame_id=out["frames"][0]["id"]
        a=out["report"]["observations"]["primary"][frame_id]
        b=out["report"]["observations"]["verifier"][frame_id]
        expected={"primary_only":a,"verifier_only":b,
                  "two_pass_overlap":[x for x,y,_ in pipeline.reconcile(a,b) if x and y]}
        for variant,predictions in expected.items():
            self.assertEqual(negative.json()["variants"][variant]["fp"],sum(p["label"]=="person" for p in predictions))

    def test_evidence_integrity_detects_modified_missing_and_rejects_other_workspace(self):
        out=self.wait(self.upload())
        ident='/api/inspections/'+out['id']
        self.assertEqual(self.client.get(ident+'/integrity').json()['status'],'verified')
        anon=TestClient(svc.app,base_url="http://localhost")
        self.assertEqual(anon.get(ident+'/integrity').status_code,401)
        self.assertEqual(anon.post('/api/auth/register',json={'username':'integrity.other','password':'synthetic-test-password'}).status_code,201)
        self.assertEqual(anon.get(ident+'/integrity').status_code,404)
        root=svc.folder(out['id'])
        (root/'original.png').write_bytes(b'tampered content')
        self.assertEqual(self.client.get(ident+'/original').status_code,409)
        key=out['frames'][0]['id']
        (root/(key+'.png')).write_bytes(b'tampered frame')
        self.assertEqual(self.client.get(ident+'/frames/'+key).status_code,409)
        (root/(key+'.png')).unlink()
        check=self.client.get(ident+'/integrity').json()
        self.assertEqual(check['status'],'attention_required')
        self.assertEqual([x['status'] for x in check['files']],['modified','missing'])
        self.assertEqual(self.client.get(ident+'/frames/'+key).status_code,404)
        self.assertEqual(self.client.get(ident+'/export.pdf').status_code,409)
        self.assertEqual(self.client.get(ident+'/export.csv').status_code,409)
        self.assertEqual(self.client.get(ident+'/export.json').json()['evidence_integrity']['status'],'attention_required')
        (root/'original.png').unlink()
        self.assertEqual(self.client.get(ident+'/original').status_code,404)

    def test_demo_cannot_bypass_workspace_queue_limit(self):
        from unittest.mock import patch
        # Reserve all five slots without running workers; real API calls must
        # share the same transactional reservation irrespective of route.
        with patch.object(svc.pool,'submit') as mocked:
            runs=[self.upload() for _ in range(5)]
            self.assertTrue(all(r.status_code==202 for r in runs),[r.text for r in runs])
            before=set((svc.DATA/'media').iterdir())
            self.assertEqual(self.client.post('/api/demo').status_code,429)
            self.assertEqual(self.upload().status_code,429)
            self.assertEqual(set((svc.DATA/'media').iterdir()),before)
            self.assertEqual(mocked.call_count,5)
        for r in runs:
            svc.update_job(r.json()['id'],state='failed')

    def test_concurrent_workspaces_share_atomic_global_capacity(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        other=TestClient(svc.app,base_url="http://localhost")
        self.assertEqual(other.post('/api/auth/register',json={'username':'queue.other','password':'synthetic-test-password'}).status_code,201)
        with patch.object(svc,'MAX_ACTIVE_INSPECTIONS',1), patch.object(svc.pool,'submit') as mocked:
            before=set((svc.DATA/'media').iterdir())
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda client:client.post('/api/demo'),[self.client,other]))
            self.assertEqual(sorted(r.status_code for r in results),[202,429])
            self.assertEqual(mocked.call_count,1)
            self.assertEqual(len(set((svc.DATA/'media').iterdir())-before),1)
        svc.update_job(next(r.json()['id'] for r in results if r.status_code==202),state='failed')

    def test_media_purge_requires_consent_owner_and_preserves_report(self):
        out=self.wait(self.upload(note='Test retention record'))
        base='/api/inspections/'+out['id']
        payload={'confirm':'PURGE_MEDIA'}
        key=out['frames'][0]['id']
        root=svc.folder(out['id'])
        self.assertTrue(root.exists())
        f=next(q for q in out['report']['findings'] if q['label']=='manual_claim')
        self.assertEqual(self.client.put(base+'/review/'+f['id'],json={'status':'reviewed','note':'Retain this review'}).status_code,200)
        anon=TestClient(svc.app,base_url="http://localhost")
        self.assertEqual(anon.request('DELETE',base+'/media',json=payload).status_code,401)
        self.assertEqual(anon.post('/api/auth/register',json={'username':'retention.other','password':'synthetic-test-password'}).status_code,201)
        self.assertEqual(anon.request('DELETE',base+'/media',json=payload).status_code,404)
        self.assertEqual(self.client.request('DELETE',base+'/media',json={'confirm':'not-confirmed'}).status_code,422)
        self.assertTrue(root.exists())
        response=self.client.request('DELETE',base+'/media',json=payload)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['retention_state'],'purged')
        self.assertFalse(root.exists())
        self.assertEqual(self.client.get(base+'/original').status_code,410)
        self.assertEqual(self.client.get(base+'/frames/'+key).status_code,410)
        detail=self.client.get(base).json()
        self.assertEqual(detail['retention_state'],'purged')
        self.assertIsNone(detail['original_url'])
        self.assertIsNone(detail['frames'][0]['url'])
        self.assertEqual(self.client.get(base+'/integrity').json()['status'],'media_purged')
        self.assertEqual(self.client.get(base+'/export.pdf').status_code,409)
        report=self.client.get(base+'/export.json').json()
        self.assertEqual(report['evidence_integrity']['status'],'media_purged')
        self.assertEqual(report['human_reviews'][0]['note'],'Retain this review')
        self.assertEqual(self.client.request('DELETE',base+'/media',json=payload).json(),response.json())
        actions=[r['action'] for r in self.client.get(base+'/history').json()]
        self.assertEqual(actions.count('inspection_media_purge_requested'),1)
        self.assertEqual(actions.count('inspection_media_purged'),1)

    def test_media_purge_pending_is_fail_closed_and_restart_recovers(self):
        from unittest.mock import patch
        out=self.wait(self.upload())
        base='/api/inspections/'+out['id']
        root=svc.folder(out['id'])
        with patch.object(svc.shutil,'rmtree',side_effect=PermissionError('simulated locked media')):
            response=self.client.request('DELETE',base+'/media',json={'confirm':'PURGE_MEDIA'})
        self.assertEqual(response.status_code,503,response.text)
        self.assertTrue(root.exists())
        self.assertEqual(self.client.get(base).json()['retention_state'],'purge_pending')
        self.assertEqual(self.client.get(base+'/original').status_code,410)
        self.assertEqual(self.client.get(base+'/integrity').json()['status'],'media_purge_pending')
        self.assertEqual(self.client.get(base+'/export.csv').status_code,409)
        # Startup completes only an already approved durable purge.
        unrelated=self.wait(self.upload())
        self.client.__exit__(None,None,None)
        self.client.__enter__()
        self.assertFalse(root.exists())
        self.assertEqual(self.client.get(base).json()['retention_state'],'purged')
        self.assertTrue(svc.folder(unrelated['id']).exists())
        self.assertEqual(self.client.get('/api/inspections/'+unrelated['id']).json()['retention_state'],'retained')

    def test_running_inspection_cannot_be_purged(self):
        from unittest.mock import patch
        with patch.object(svc.pool,'submit'):
            r=self.upload()
        self.assertEqual(r.status_code,202)
        ident=r.json()['id']
        response=self.client.request('DELETE','/api/inspections/'+ident+'/media',json={'confirm':'PURGE_MEDIA'})
        self.assertEqual(response.status_code,409)
        self.assertTrue(svc.folder(ident).exists())
        svc.update_job(ident,state='failed')

    def test_bad_media_and_cross_origin(self):
        self.assertEqual(self.upload(b'plain text not an image').status_code,415)
        from PIL import Image
        from io import BytesIO
        tiff=BytesIO()
        Image.new("I",(2,2)).save(tiff,format="TIFF")
        self.assertEqual(self.upload(tiff.getvalue()).status_code,415)
        self.assertEqual(self.client.post('/api/demo',headers={'origin':'https://example.org'}).status_code,403)
    def test_security_boundaries_before_body_parser(self):
        self.assertEqual(self.client.get('/api/health',headers={'host':'untrusted.invalid'}).status_code,400)
        self.assertEqual(self.client.post('/api/demo',headers={'sec-fetch-site':'cross-site'}).status_code,403)
        self.assertEqual(self.client.post('/api/inspections',headers={'transfer-encoding':'chunked'},content=b'hello').status_code,400)
        anon=TestClient(svc.app,base_url="http://localhost")
        self.assertEqual(anon.post('/api/inspections',content=b'invalid multipart',headers={'content-type':'multipart/form-data; boundary=broken'}).status_code,401)
        headers=self.client.get('/').headers
        self.assertEqual(headers['x-frame-options'],'DENY')
        self.assertIn('microphone=()',headers['permissions-policy'])

    def test_short_mp4_samples_actual_timestamps(self):
        import numpy as np
        c=vision.cv(); p=Path(self.tmp.name)/'fixture.mp4'
        writer=c.VideoWriter(str(p),c.VideoWriter_fourcc(*'mp4v'),6,(160,120))
        self.assertTrue(writer.isOpened())
        for i in range(18):
            ar=np.full((120,160,3),22+i*5,np.uint8);writer.write(ar)
        writer.release()
        out=self.wait(self.upload(p.read_bytes(),video=True))
        times=[v['timestamp'] for v in out['frames']]
        self.assertEqual(times,sorted(set(times)))
        self.assertGreater(len(times),1)
        self.assertLessEqual(len(times),12)


    def test_review_acknowledgement_and_revision_prevent_stale_decisions(self):
        # Two independently authenticated browsers in the same workspace.
        peer=TestClient(svc.app,base_url="http://localhost")
        self.assertEqual(peer.post('/api/auth/login',json={'username':'test.operator','password':'synthetic-test-password'}).status_code,200)
        out=self.wait(self.upload(note="Synthetic operator concern"))
        ident=out["id"];base='/api/inspections/'+ident
        finding=next(f['id'] for f in out['report']['findings'] if f['label']=='manual_claim')
        review=base+'/review/'+finding
        created=self.client.put(review,json={'status':'open','note':'Awaiting human check','revision':0})
        self.assertEqual(created.status_code,200,created.text)
        self.assertEqual(created.json()['review']['revision'],1)
        previous=peer.get(base).json()['human_reviews'][0]
        self.assertEqual(previous['status'],'open')
        self.assertEqual(previous['revision'],1)
        ack=self.client.put(review,json={'status':'acknowledged','note':'Operator acknowledged; not yet resolved','revision':1})
        self.assertEqual(ack.status_code,200,ack.text)
        self.assertEqual(ack.json()['review']['revision'],2)
        stale=peer.put(review,json={'status':'resolved','note':'Stale decision','revision':previous['revision']})
        self.assertEqual(stale.status_code,409,stale.text)
        self.assertIn('Reload the saved review',stale.json()['detail'])
        # Missing revision on a legacy client cannot overwrite a saved review.
        self.assertEqual(peer.put(review,json={'status':'resolved','note':'Legacy stale decision'}).status_code,409)
        saved=peer.get(base).json()['human_reviews'][0]
        self.assertEqual(saved['status'],'acknowledged')
        self.assertEqual(saved['revision'],2)
        self.assertEqual(saved['note'],'Operator acknowledged; not yet resolved')
        queue=next(i for i in peer.get('/api/incidents').json() if i['inspection_id']==ident)
        self.assertEqual(queue['finding'],finding)
        self.assertEqual(queue['finding_label'],'manual_claim')
        self.assertEqual(queue['revision'],2)
        # Actual concurrent writes against the same latest revision allow
        # exactly one update, independent of which worker acquires the lock.
        from concurrent.futures import ThreadPoolExecutor
        requests=[(self.client,'reviewed','Concurrent decision A'),(peer,'acknowledged','Concurrent decision B')]
        def submit(entry):
            client,status,note=entry
            return client.put(review,json={'status':status,'note':note,'revision':saved['revision']})
        with ThreadPoolExecutor(max_workers=2) as workers:responses=list(workers.map(submit,requests))
        self.assertEqual(sorted(r.status_code for r in responses),[200,409])
        winner=next(r.json()['review'] for r in responses if r.status_code==200)
        self.assertEqual(winner['revision'],3)
        self.assertEqual(peer.get(base).json()['human_reviews'][0]['note'],winner['note'])
        # Only an operator who reads the latest record can update it again.
        resolution=peer.put(review,json={'status':'resolved','note':'Operator recorded review resolution; not a certification','revision':winner['revision']})
        self.assertEqual(resolution.status_code,200,resolution.text)
        self.assertEqual(resolution.json()['review']['revision'],4)
        history=[x['detail'] for x in self.client.get(base+'/history').json() if x['action']=='finding_reviewed']
        self.assertEqual([(x['status'],x['previous_revision'],x['revision']) for x in history],[('open',0,1),('acknowledged',1,2),(winner['status'],2,3),('resolved',3,4)])
        report=self.client.get(base+'/export.json').json()
        self.assertEqual(report['human_reviews'][0]['revision'],4)
        self.assertIn('human_review_revision',self.client.get(base+'/export.csv').text)

    def test_download_serves_only_verified_snapshot_even_if_path_changes(self):
        from unittest.mock import patch
        # Use a lossless synthetic image above the in-memory spool threshold.
        import numpy as np
        cv=vision.cv(); rng=np.random.default_rng(937)
        image=rng.integers(0,256,(600,960,3),dtype=np.uint8)
        fixture=cv.imdecode(np.frombuffer(self.png,np.uint8),cv.IMREAD_COLOR)
        image[120:457,305:642]=fixture[120:457,305:642]
        ok,encoded=cv.imencode(".png",image)
        self.assertTrue(ok)
        original=encoded.tobytes()
        self.assertGreater(len(original),1024*1024)
        out=self.wait(self.upload(original))
        base='/api/inspections/'+out['id']
        frames=[('original.png',base+'/original',original)]
        key=out['frames'][0]['id']
        root=svc.folder(out['id'])
        frames.append((key+'.png',base+'/frames/'+key,(root/(key+'.png')).read_bytes()))
        real_check=svc.check_file
        replacement=b'SYNTHETIC REPLACEMENT AFTER VERIFICATION'
        for leaf,url,expected in frames:
            def swap(path,*args,**kwargs):
                result=real_check(path,*args,**kwargs)
                if path.name==leaf and result['status']=='verified':
                    path.write_bytes(replacement)
                return result
            with patch.object(svc,'check_file',side_effect=swap):
                response=self.client.get(url)
            self.assertEqual(response.status_code,200,response.text[:100])
            self.assertEqual(response.content,expected)
            self.assertNotEqual(response.content,replacement)
            self.assertEqual(self.client.get(url).status_code,409)
            (root/leaf).write_bytes(expected)
        # A removal request recorded during a slow read must block sending the
        # previously captured bytes if the response has not yet started.
        def request_removal(path,*args,**kwargs):
            result=real_check(path,*args,**kwargs)
            with svc.db() as c:c.execute("UPDATE inspection SET retention_state='purge_pending' WHERE id=?",(out['id'],))
            return result
        with patch.object(svc,'check_file',side_effect=request_removal):
            self.assertEqual(self.client.get(base+'/original').status_code,410)
        with svc.db() as c:c.execute("UPDATE inspection SET retention_state='retained' WHERE id=?",(out['id'],))
        self.assertEqual(self.client.get(base+'/original').content,original)
        if os.name=="posix":
            # A substituted path with the expected bytes must still be refused
            # when it links outside the owned media directory.
            outside=Path(self.tmp.name)/'outside-evidence.png'
            outside.write_bytes(original)
            source=root/'original.png';source.unlink();source.symlink_to(outside)
            self.assertEqual(self.client.get(base+'/original').status_code,409)
            source.unlink()
            os.mkfifo(source)
            self.assertEqual(self.client.get(base+'/original').status_code,409)
            source.unlink();source.write_bytes(original)

    def test_video_download_verified_ranges_and_capacity_release(self):
        from unittest.mock import patch
        import numpy as np,threading
        cv=vision.cv(); p=Path(self.tmp.name)/'video-ranges.mp4'
        writer=cv.VideoWriter(str(p),cv.VideoWriter_fourcc(*'mp4v'),6,(160,120))
        self.assertTrue(writer.isOpened())
        for i in range(18):writer.write(np.full((120,160,3),i,np.uint8))
        writer.release()
        original=p.read_bytes()
        out=self.wait(self.upload(original,video=True));url='/api/inspections/'+out['id']+'/original'
        slots=threading.BoundedSemaphore(1)
        with patch.object(svc,'evidence_downloads',slots):
            # Saturation refuses the request before making another copy.
            self.assertTrue(slots.acquire(blocking=False))
            self.assertEqual(self.client.get(url).status_code,503)
            slots.release()
            r=self.client.get(url)
            self.assertEqual(r.content,original)
            self.assertEqual(r.headers['accept-ranges'],'bytes')
            tag=r.headers['etag']
            for value,expected in [('bytes=0-19',original[:20]),('bytes=20-',original[20:]),('bytes=-16',original[-16:])]:
                r=self.client.get(url,headers={'Range':value,'If-Range':tag})
                self.assertEqual(r.status_code,206,r.text[:100])
                self.assertEqual(r.content,expected)
                self.assertEqual(int(r.headers['content-length']),len(expected))
                self.assertTrue(r.headers['content-range'].endswith('/'+str(len(original))))
            for bad in ('bytes=-0','bytes=0-1,2-3','bytes=999999999-','nope'):
                r=self.client.get(url,headers={'Range':bad})
                self.assertEqual(r.status_code,416,bad)
                self.assertEqual(r.headers['content-range'],'bytes */'+str(len(original)))
            r=self.client.get(url,headers={'Range':'bytes=0-19','If-Range':'"old"'})
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.content,original)
            self.assertTrue(slots.acquire(blocking=False))
            # A response discarded before ASGI starts must not leak its slot.
            import gc
            spool=tempfile.SpooledTemporaryFile()
            spool.write(b"synthetic")
            abandoned=svc.VerifiedEvidenceResponse(spool,0,9,"application/octet-stream",200,{})
            del abandoned
            gc.collect()
            self.assertTrue(spool.closed)
            self.assertTrue(slots.acquire(blocking=False))
            slots.release()

    def test_full_record_delete_removes_owned_media_notes_and_history_only(self):
        from unittest.mock import patch
        import numpy as np
        cv=vision.cv()
        image=cv.imdecode(np.frombuffer(self.png,np.uint8),cv.IMREAD_COLOR)
        image[0,0]=[17,23,41]
        ok,encoded=cv.imencode(".png",image)
        self.assertTrue(ok)
        unique_png=encoded.tobytes()
        out=self.wait(self.upload(unique_png,note="private fixture note"))
        base='/api/inspections/'+out['id']; ident=out['id']
        finding=next(f['id'] for f in out['report']['findings'] if f['label']=='manual_claim')
        self.assertEqual(self.client.put(base+'/review/'+finding,json={'status':'reviewed','note':'private fixture review'}).status_code,200)
        other=self.wait(self.upload(unique_png,note="unrelated inspection"))
        self.assertEqual(other["duplicate_of"],ident)
        root=svc.folder(ident)
        token={'confirm':'DELETE_INSPECTION'}
        anon=TestClient(svc.app,base_url="http://localhost")
        self.assertEqual(anon.request('DELETE',base,json=token).status_code,401)
        self.assertEqual(anon.post('/api/auth/register',json={'username':'delete.other','password':'synthetic-test-password'}).status_code,201)
        self.assertEqual(anon.request('DELETE',base,json=token).status_code,404)
        self.assertEqual(self.client.request('DELETE',base,json={'confirm':'PURGE_MEDIA'}).status_code,422)
        self.assertTrue(root.exists())
        with patch.object(svc.pool,'submit'):
            active=self.upload().json()['id']
        self.assertEqual(self.client.request('DELETE','/api/inspections/'+active,json=token).status_code,409)
        svc.update_job(active,state='failed')
        self.assertEqual(self.client.request('DELETE',base,json=token).json(),{'status':'deleted'})
        self.assertFalse(root.exists())
        self.assertEqual(self.client.get(base).status_code,404)
        self.assertEqual(self.client.get(base+'/original').status_code,404)
        self.assertEqual(self.client.get(base+'/export.json').status_code,404)
        self.assertEqual(self.client.get(base+'/history').status_code,404)
        self.assertNotIn(ident,[r['id'] for r in self.client.get('/api/inspections').json()])
        self.assertNotIn('private fixture review',self.client.get('/api/incidents').text)
        with svc.db() as c:
            self.assertIsNone(c.execute('SELECT * FROM inspection WHERE id=?',(ident,)).fetchone())
            self.assertIsNone(c.execute('SELECT * FROM incident WHERE inspection_id=?',(ident,)).fetchone())
            markers=c.execute('SELECT action,payload FROM audit WHERE subject=?',(ident,)).fetchall()
            self.assertEqual([tuple(x) for x in markers],[('inspection_record_deleted',None)])
            self.assertIsNone(c.execute('SELECT duplicate_of FROM inspection WHERE id=?',(other['id'],)).fetchone()[0])
        self.assertEqual(self.client.get('/api/inspections/'+other['id']+'/original').content,unique_png)
        self.assertEqual(self.client.request('DELETE',base,json=token).json(),{'status':'deleted'})
        self.assertEqual(anon.request('DELETE',base,json=token).status_code,404)

    def test_full_record_delete_pending_is_redacted_and_restart_completes(self):
        from unittest.mock import patch
        out=self.wait(self.upload(note="sensitive synthetic claim"))
        base='/api/inspections/'+out['id']; ident=out['id']
        finding=next(f['id'] for f in out['report']['findings'] if f['label']=='manual_claim')
        self.assertEqual(self.client.put(base+'/review/'+finding,json={'status':'reviewed','note':'sensitive review'}).status_code,200)
        other=self.wait(self.upload(note="unrelated source"))
        token={'confirm':'DELETE_INSPECTION'}
        with patch.object(svc.shutil,'rmtree',side_effect=PermissionError('simulated locked file')):
            result=self.client.request('DELETE',base,json=token)
        self.assertEqual(result.status_code,503,result.text)
        self.assertTrue(svc.folder(ident).exists())
        state=self.client.get(base).json()
        self.assertEqual(state['state'],'delete_pending')
        self.assertNotIn('report',state)
        self.assertNotIn('sha',state)
        self.assertNotIn('claim',state)
        self.assertNotIn('source',state)
        summary=next(r for r in self.client.get('/api/inspections').json() if r['id']==ident)
        self.assertEqual(summary,state)
        self.assertNotIn('sensitive review',self.client.get('/api/incidents').text)
        for suffix in ('original','history','integrity','inventory','export.json','export.pdf','export.csv','frames/'+out['frames'][0]['id']):
            self.assertEqual(self.client.get(base+'/'+suffix).status_code,410,suffix)
        self.assertEqual(self.client.put(base+'/review/'+finding,json={'status':'reviewed','note':'new note'}).status_code,410)
        self.assertEqual(self.client.post(base+'/evaluate',json={'frames':[{'frame_id':out['frames'][0]['id'],'objects':[]}]}).status_code,410)
        self.assertEqual(self.client.request('DELETE',base+'/media',json={'confirm':'PURGE_MEDIA'}).status_code,410)
        # Simulate successful media removal followed by a DB error. The SQL
        # transaction must roll back, retaining the pending state for restart.
        with svc.db() as c:
            c.execute("CREATE TRIGGER deny_record_delete BEFORE DELETE ON inspection WHEN old.id='"+ident+"' BEGIN SELECT raise(ABORT,'test failure'); END")
        self.assertEqual(self.client.request('DELETE',base,json=token).status_code,503)
        self.assertFalse(svc.folder(ident).exists())
        self.assertEqual(self.client.get(base).json()['state'],'delete_pending')
        with svc.db() as c:
            self.assertIsNotNone(c.execute("SELECT * FROM incident WHERE inspection_id=?",(ident,)).fetchone())
            c.execute("DROP TRIGGER deny_record_delete")
        self.client.__exit__(None,None,None)
        self.client.__enter__()
        self.assertEqual(self.client.get(base).status_code,404)
        self.assertFalse(svc.folder(ident).exists())
        self.assertEqual(self.client.get('/api/inspections/'+other['id']+'/original').content,self.png)
        self.assertEqual(self.client.request('DELETE',base,json=token).json(),{'status':'deleted'})

    def test_detector_failure_blocks_report_and_derived_decisions(self):
        from unittest.mock import patch
        # Actual OpenCV QR still decodes the fixture, but the separately
        # configured vision weights do not exist. This is not a mocked detector.
        with patch.dict(os.environ, {"SITEGUARDS_PRIMARY_WEIGHTS":str(Path(self.tmp.name)/"missing-model.pt")}):
            response=self.upload(count_label="qr",count=0)
            self.assertEqual(response.status_code,202,response.text)
            ident='/api/inspections/'+response.json()['id']
            for _ in range(180):
                out=self.client.get(ident).json()
                if out['state'] in ('failed','complete'):break
                time.sleep(.05)
        self.assertEqual(out['state'],'failed',out)
        self.assertIn('Primary Inspector',out['error'])
        self.assertIsNone(out['report'])
        self.assertEqual(self.client.get(ident+'/original').content,self.png)
        self.assertEqual(self.client.get(ident+'/integrity').json()['status'],'verified')
        for fmt in ('pdf','csv','json'):
            self.assertEqual(self.client.get(ident+'/export.'+fmt).status_code,409)
        self.assertEqual(self.client.get(ident+'/inventory').status_code,409)
        self.assertEqual(self.client.post(ident+'/evaluate',json={"frames":[{"frame_id":out['frames'][0]['id'],"objects":[]}]}).status_code,409)
        # Correcting the configuration restores the real QR processing path.
        recovered=self.wait(self.upload(count_label="qr",count=0))
        self.assertTrue(recovered['vision_report_complete'])
        self.assertIn('contradicted',recovered['report']['totals'])

    def test_legacy_degraded_report_not_counted_or_exported_as_complete(self):
        out=self.wait(self.upload(count_label="qr",count=0))
        base='/api/inspections/'+out['id']
        existing=next(f['id'] for f in out['report']['findings'] if f['label']=='qr')
        unreviewed=next(f['id'] for f in out['report']['findings'] if f['label']=='count_claim')
        prior=self.client.put(base+'/review/'+existing,json={'status':'acknowledged','note':'Historical prior acknowledgement','revision':0})
        self.assertEqual(prior.status_code,200)
        prior_record=prior.json()['review']
        prior_history=self.client.get(base+'/history').json()
        # Recreate historical schema content, not an actual successful
        # detector run; old versions stored a degraded report with findings.
        out['report']['agents'][0]['status']='degraded'
        out['report']['agents'][0]['errors']=['Historical detector failure']
        svc.update_job(out['id'],report=svc.dump(out['report']))
        historical=self.client.get(base).json()
        self.assertFalse(historical['vision_report_complete'])
        self.assertIn('contradicted',historical['report']['totals'])
        summary=next(r for r in self.client.get('/api/inspections').json() if r['id']==out['id'])
        self.assertEqual(summary['totals'],{})
        self.assertFalse(summary['vision_report_complete'])
        report=self.client.get(base+'/export.json')
        self.assertEqual(report.status_code,200)
        self.assertFalse(report.json()['vision_report_complete'])
        self.assertEqual(report.json()['report'],out['report'])
        self.assertEqual(report.json()['human_reviews'],[prior_record])
        # Prior saved reviews stay readable but cannot receive new decisions;
        # unreviewed findings also cannot be given a new resolution.
        for finding,revision in ((existing,1),(unreviewed,0)):
            response=self.client.put(base+'/review/'+finding,json={'status':'resolved','note':'Invalid new resolution','revision':revision})
            self.assertEqual(response.status_code,409,response.text)
            self.assertIn('read-only',response.json()['detail'])
        self.assertEqual(self.client.get(base).json()['human_reviews'],[prior_record])
        self.assertEqual(self.client.get(base+'/history').json(),prior_history)
        queue=next(r for r in self.client.get('/api/incidents').json() if r['inspection_id']==out['id'])
        self.assertEqual(queue['status'],'acknowledged')
        self.assertEqual(queue['note'],prior_record['note'])
        self.assertFalse(queue['vision_report_complete'])
        self.assertTrue(queue['review_read_only'])
        self.assertEqual(self.client.get(base+'/inventory').status_code,409)
        self.assertEqual(self.client.post(base+'/evaluate',json={"frames":[{"frame_id":out['frames'][0]['id'],"objects":[]}]}).status_code,409)
        for fmt in ('pdf','csv'):
            self.assertEqual(self.client.get(base+'/export.'+fmt).status_code,409)

    def test_partial_or_unverifiable_video_cannot_publish_report(self):
        from unittest.mock import patch
        import numpy as np
        c=vision.cv(); p=Path(self.tmp.name)/'sample-plan.mp4'
        writer=c.VideoWriter(str(p),c.VideoWriter_fourcc(*'mp4v'),2,(120,80))
        self.assertTrue(writer.isOpened())
        for i in range(12): writer.write(np.full((80,120,3),i,np.uint8))
        writer.release(); body=p.read_bytes()
        class FaultyCapture:
            def __init__(self,fault):self.fault=fault;self.i=0;self.released=False
            def isOpened(self):return True
            def get(self,k):
                if self.fault=='invalid_metadata' and k==c.CAP_PROP_FPS:return -2.
                return {c.CAP_PROP_FPS:2.,c.CAP_PROP_FRAME_COUNT:12.,c.CAP_PROP_FRAME_WIDTH:120.,c.CAP_PROP_FRAME_HEIGHT:80.,c.CAP_PROP_POS_FRAMES:self.i+(0 if self.fault=='position' and self.i==4 else 1)}[k]
            def set(self,k,i):self.i=i;return not(self.fault=='seek' and i==4)
            def read(self):
                if self.fault=='read' and self.i==4:return False,None
                return True,np.zeros((80,120,3),dtype=np.uint8)
            def release(self):self.released=True
        for fault,expected in [('read','read planned frame 4'),('seek','seek to planned frame 4'),('position','verify planned frame 4'),('invalid_metadata','valid frame-rate')]:
            with self.subTest(fault=fault):
                cap=FaultyCapture(fault)
                with patch.object(c,'VideoCapture',return_value=cap):
                    response=self.upload(body,video=True)
                    self.assertEqual(response.status_code,202,response.text)
                    ident='/api/inspections/'+response.json()['id']
                    for _ in range(180):
                        out=self.client.get(ident).json()
                        if out['state'] in ('failed','complete'):break
                        time.sleep(.05)
                self.assertEqual(out['state'],'failed',out)
                self.assertIn(expected,out['error'])
                self.assertIsNone(out['report'])
                self.assertTrue(cap.released)
                self.assertEqual(len(out['frames']),0 if fault=='invalid_metadata' else 1)
                for fmt in ('pdf','csv','json'):
                    self.assertEqual(self.client.get(ident+'/export.'+fmt).status_code,409)
                self.assertEqual(self.client.get(ident+'/original').content,body)
                self.assertEqual(self.client.get(ident+'/integrity').json()['status'],'verified')

class Migration(unittest.TestCase):
    def test_v1_schema_retains_existing_records_after_upgrade(self):
        import sqlite3,asyncio
        prior=svc.DATA
        with tempfile.TemporaryDirectory() as directory:
            svc.DATA=Path(directory)
            try:
                # Construct an original v1 schema, then use the real new lifecycle.
                v1=(svc.ROOT/'backend/schema.sql').read_text().replace(", retention_state TEXT NOT NULL DEFAULT 'retained', purged_at TEXT, delete_requested_at TEXT","").replace(", revision INTEGER NOT NULL DEFAULT 1","").replace(", batch_id TEXT, batch_position INTEGER, batch_count INTEGER","").replace("user_version=5","user_version=1")
                with sqlite3.connect(svc.DATA/'workspace.sqlite3') as c:
                    c.executescript(v1)
                    c.execute("INSERT INTO site VALUES(?,?,?,?,?,?)",('oldsite','oldorg','Existing site','warehouse','[]','2026-12-01'))
                    c.execute("INSERT INTO inspection(id,org,site,profile,zone,source,created,filename,mime,sha,state) VALUES(?,?,?,?,?,?,?,?,?,?,?)",('a'*32,'oldorg','oldsite','{}','zone','source','2026-12-01','existing.png','image/png','0'*64,'complete'))
                    c.execute("INSERT INTO incident(id,org,inspection_id,finding,status,note,assignee,updated) VALUES(?,?,?,?,?,?,?,?)",('old-review','oldorg','a'*32,'finding-old','reviewed','Preserve prior review','old reviewer','2026-12-01T00:00:00+00:00'))
                async def migrate():
                    async with svc.lifespan(svc.app):pass
                asyncio.run(migrate())
                with svc.db() as c:
                    row=c.execute("SELECT * FROM inspection WHERE id=?",('a'*32,)).fetchone()
                    self.assertEqual(row['filename'],'existing.png')
                    self.assertEqual(row['retention_state'],'retained')
                    self.assertIsNone(row['purged_at'])
                    self.assertIsNone(row['delete_requested_at'])
                    legacy_review=c.execute("SELECT status,note,assignee,revision FROM incident WHERE id='old-review'").fetchone()
                    self.assertEqual(tuple(legacy_review),('reviewed','Preserve prior review','old reviewer',1))
                    self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],5)
                    self.assertIsNone(row['batch_id'])
                    self.assertIsNone(row['batch_position'])
                    self.assertIsNone(row['batch_count'])
            finally:
                svc.DATA=prior

class Rules(unittest.TestCase):
    def test_no_helmet_never_means_bare_head(self):
        frame={'id':'test','timestamp':0}
        rules=[{'name':'PPE','kind':'helmet','severity':'high'}]
        def see(im,branch):return {'objects':[{'label':'person','box':[.2,.2,.8,.9],'provider':branch},{'label':'bare_head','box':[.4,.2,.6,.35],'provider':branch}][0:im],'errors':[]}
        check=lambda n:pipeline.run([(frame,n)],{'rules':rules,'source':'qa'},None,see,lambda *a:None)
        self.assertTrue(any(q['label']=='helmet' and q['status']=='insufficient_evidence' for q in check(1)['findings']))
        self.assertTrue(any(q['label']=='helmet' and q['status']=='supported' and q['severity']=='high' for q in check(2)['findings']))
    def test_no_detection_does_not_verify_zero(self):
        o=pipeline.run([({'id':'test','timestamp':0},None)],{'rules':[]},{'type':'count','label':'person','count':0},lambda *x:{'objects':[],'errors':[]},lambda *x:None)
        self.assertEqual(o['findings'][0]['status'],'insufficient_evidence')
if __name__=='__main__':unittest.main()
