"""Opt-in paired HTTPS dry run. Two disposable browser-like clients without cookies."""
import re
import tempfile
import time
from urllib.parse import urlsplit

from app import build
from check_bridge import Client


def run():
    with tempfile.TemporaryDirectory() as work:
        app = build(work, 18746, 0)
        app.testing = True
        probe = app.extensions["probe"]
        owner = app.test_client()
        base = "http://127.0.0.1:18746"

        def page():
            return owner.get("/probe", base_url=base).text

        csrf = re.search('name="csrf" value="([^"]+)"', owner.get("/", base_url=base).text)[1]

        def post(**args):
            response = owner.post("/probe",base_url=base,data=dict(args,csrf=csrf))
            assert response.status_code==303

        try:
            post(agent='duet',target='pickle',action='start',transport='pair')
            for _ in range(100):
                info = probe.status()
                if info['phase']!='starting':
                    break
                time.sleep(1)
            if info['phase']!='waiting':
                raise RuntimeError(info['label'])
            urls = re.findall(r'https://[a-z0-9-]+\.trycloudflare\.com/test/[-\w]+',page())
            assert len(urls)==3 and urls[0]==urls[2] and urls[0]!=urls[1]
            left,right=map(urlsplit,urls[:2])
            origin='https://'+left.netloc
            assert left.netloc==right.netloc
            a,b=Client(origin),Client(origin)
            for path in ('/', '/join/fake', '/probe','/inbox','/api/v1/inbox'):
                a.request(path,status=404)
            a.request(left.path)
            a.request(left.path,dict(action='create'))
            assert 'data-phase="sent"' in page()
            print('PASS Duet role request, separate URLs and no primary inbox')
            b.request(right.path)
            b.request(right.path,dict(action='reply',answer='재고 있음'))
            assert 'data-phase="replied"' in page()
            assert probe.status()['answer_correct']
            fresh=Client(origin)
            word = re.search('확인 단어 ([A-F0-9]{6})',fresh.request(left.path))[1]
            assert word not in page()
            fresh.request(left.path,dict(action='ack'))
            assert 'data-phase="ack"' in page()
            post(action="compare",run=info['run'],word=word)
            assert 'data-phase="matched"' in page()
            print('PASS Pickle role reply and new browser retrieval, word matched')
        finally:
            probe.finish()
            app.extensions['store'].close()


if __name__=='__main__':
    run()
