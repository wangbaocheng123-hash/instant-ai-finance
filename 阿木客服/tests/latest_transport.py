"""Optional loopback integration test with Node.js, jsdom and a disposable database."""
from pathlib import Path
import subprocess,sys,tempfile,time
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import Desk
from browser import DONE

def run(root,n):
    d=Desk(root)
    try:
        if not n:
            with patch('browser.time.time',return_value=time.time()-86401):
                d.call('latest.config',dict(owner='local.test',engine='chrome',enabled=True))
        with patch('browser.subprocess.Popen'),patch('browser.executable',return_value='mock'):
            startup=d.call('latest.startup',{})
            if n:
                assert not startup['jobs']
                d.call('latest.manual',{})
            else:
                assert len(startup['jobs'])==1 and startup['jobs'][0]['automatic']
        job=d.web.jobs[-1]
        with subprocess.Popen(['node',str(Path(__file__).with_name('latest_worker.cjs')),str(root/'浏览器助手'),
                               job.server.address],stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            limit=time.monotonic()+15
            while time.monotonic()<limit and not job.finished and proc.poll() is None:
                d.call('web.poll',{})
                time.sleep(.01)
            if not job.finished and proc.poll() is None:proc.terminate()
            stdout,stderr=proc.communicate(timeout=8)
            assert proc.returncode==0,(stdout,stderr)
        assert job.finished and job.status==DONE,job.view()
        assert job.stats['main']==job.stats['replies']==1
        assert job.stats['added']==2*(1-n) and job.stats['duplicate']==2*n
        assert d.listpage({})['all']==2
        print('Bridge',n+1,job.status,job.stats)
    finally:
        d.web.close()
        d.conn.close()

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        for i in (0,1):run(Path(tmp),i)
