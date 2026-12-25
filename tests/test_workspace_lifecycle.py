"""Process-level acceptance of exclusive workspace ownership and crash recovery."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import httpx


# The real worker starts on a real demo submission. Only its detector is
# paused at a test-only boundary so we can deterministically interrupt it.
PAUSED_SERVER = """
import os,time
from pathlib import Path
import uvicorn
from backend import app as svc
original=svc.vision.observe
def paused(*args):
    gate=Path(os.environ['SITEGUARDS_TEST_GATE'])
    gate.touch()
    while not gate.with_suffix('.release').exists():
        time.sleep(.05)
    return original(*args)
svc.vision.observe=paused
uvicorn.run(svc.app,host='127.0.0.1',port=int(os.environ['SITEGUARDS_TEST_PORT']))
"""


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        return s.getsockname()[1]


class WorkspaceLifecycle(unittest.TestCase):
    def test_second_instance_refused_before_recovery_and_real_crash_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            data=root/'data'
            gate=root/'worker-entered'
            processes=[]
            logs=[]

            def launch(paused=False,without_lifespan=False):
                port=free_port()
                env={**os.environ,'SITEGUARDS_DATA':str(data),
                     'SITEGUARDS_TEST_PORT':str(port),'SITEGUARDS_TEST_GATE':str(gate),
                     'SITEGUARDS_SECURE_COOKIES':'0','SITEGUARDS_SIGNUP_CODE':''}
                # Capture startup errors without printing workspace details.
                log=(root/f'server-{len(logs)}.log').open('w+')
                logs.append(log)
                command=[sys.executable,'-c',PAUSED_SERVER] if paused else [
                    sys.executable,'-m','uvicorn','backend.app:app','--host','127.0.0.1','--port',str(port)]
                if without_lifespan:
                    command.extend(['--lifespan','off'])
                proc=subprocess.Popen(command,env=env,stdout=log,stderr=subprocess.STDOUT)
                processes.append(proc)
                return proc,f'http://127.0.0.1:{port}',log

            def ready(proc,base,log,expected=200):
                for _ in range(150):
                    if proc.poll() is not None:
                        log.seek(0)
                        self.fail(log.read())
                    try:
                        if httpx.get(base+'/api/health',timeout=.4,trust_env=False).status_code==expected:
                            return
                    except httpx.HTTPError:
                        pass
                    time.sleep(.1)
                self.fail('Server never became ready.')

            try:
                first,base,log=launch(paused=True)
                ready(first,base,log)
                with httpx.Client(base_url=base,trust_env=False) as client:
                    login={'username':'crash.operator','password':'synthetic-test-password'}
                    self.assertEqual(client.post('/api/auth/register',json=login).status_code,201)
                    queued=client.post('/api/demo')
                    self.assertEqual(queued.status_code,202,queued.text)
                    route='/api/inspections/'+queued.json()['id']
                    for _ in range(150):
                        if gate.exists(): break
                        time.sleep(.1)
                    self.assertTrue(gate.exists(),'Real job never reached detector boundary.')
                    self.assertEqual(client.get(route).json()['state'],'running')
                    blocked,_,blocked_log=launch()
                    self.assertNotEqual(blocked.wait(timeout=20),0)
                    blocked_log.seek(0)
                    self.assertIn('Cannot lock workspace directory',blocked_log.read())
                    # Explicitly disabling ASGI lifespan must not grant
                    # access to an existing unlocked workspace either.
                    unsafe,unsafe_base,unsafe_log=launch(without_lifespan=True)
                    ready(unsafe,unsafe_base,unsafe_log,expected=503)
                    with httpx.Client(base_url=unsafe_base,trust_env=False) as skipped:
                        self.assertEqual(skipped.post('/api/auth/login',json=login).status_code,503)
                        self.assertEqual(skipped.get('/').status_code,503)
                    unsafe.terminate()
                    unsafe.wait(timeout=10)
                    # The second startup must not mark the live job interrupted,
                    # clear sessions, or make itself the storage owner.
                    self.assertEqual(client.get(route).json()['state'],'running')
                    self.assertEqual(client.get('/api/auth/me').json()['username'],login['username'])
                    first.kill()
                    first.wait(timeout=10)
                recovered,new_base,new_log=launch()
                ready(recovered,new_base,new_log)
                with httpx.Client(base_url=new_base,trust_env=False) as client:
                    self.assertEqual(client.post('/api/auth/login',json=login).status_code,200)
                    interrupted=client.get(route).json()
                    self.assertEqual(interrupted['state'],'failed')
                    self.assertIn('Worker was interrupted',interrupted['error'])
                    self.assertEqual(client.get('/api/auth/me').json()['username'],login['username'])
                    # A new actual demo processes normally after recovery.
                    new=client.post('/api/demo')
                    self.assertEqual(new.status_code,202,new.text)
                    new_route='/api/inspections/'+new.json()['id']
                    for _ in range(150):
                        state=client.get(new_route).json()['state']
                        if state in ('complete','failed'): break
                        time.sleep(.1)
                    self.assertEqual(state,'complete')
                recovered.terminate()
                self.assertIsNotNone(recovered.wait(timeout=15))
                # POSIX SIGTERM can exercise orderly shutdown during an active
                # job. Windows subprocess.terminate is a hard termination;
                # native Windows graceful shutdown remains a separate gate.
                drained_route=None
                if os.name=="posix":
                    gate.unlink()
                    draining,drain_base,drain_log=launch(paused=True)
                    ready(draining,drain_base,drain_log)
                    with httpx.Client(base_url=drain_base,trust_env=False) as client:
                        self.assertEqual(client.post('/api/auth/login',json=login).status_code,200)
                        submitted=client.post('/api/demo')
                        self.assertEqual(submitted.status_code,202,submitted.text)
                        drained_route='/api/inspections/'+submitted.json()['id']
                        for _ in range(150):
                            if gate.exists(): break
                            time.sleep(.1)
                        self.assertTrue(gate.exists())
                        self.assertEqual(client.get(drained_route).json()['state'],'running')
                    draining.terminate()
                    for _ in range(100):
                        if 'Waiting for application shutdown.' in Path(drain_log.name).read_text(): break
                        time.sleep(.1)
                    else:
                        self.fail('Orderly shutdown did not reach worker drain.')
                    forbidden,_,forbidden_log=launch()
                    self.assertNotEqual(forbidden.wait(timeout=15),0)
                    forbidden_log.seek(0)
                    self.assertIn('Cannot lock workspace directory',forbidden_log.read())
                    self.assertIsNone(draining.poll())
                    gate.with_suffix('.release').touch()
                    draining.wait(timeout=20)
                    drain_log.seek(0)
                    self.assertIn('Application shutdown complete.',drain_log.read())

                final,final_base,final_log=launch()
                ready(final,final_base,final_log)
                # The persistent lock file does not prevent a later startup.
                self.assertTrue((data/'.workspace.lock').exists())
                if drained_route:
                    with httpx.Client(base_url=final_base,trust_env=False) as client:
                        self.assertEqual(client.post('/api/auth/login',json=login).status_code,200)
                        self.assertEqual(client.get(drained_route).json()['state'],'complete')
            finally:
                for proc in processes:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=10)
                for log in logs:
                    log.close()


if __name__=='__main__':
    unittest.main()
