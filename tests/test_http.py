import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import AppServer
from core import QueueManager, Store
from test_core import FakeEngine


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.folder=Path(self.temp.name)
        self.manager=QueueManager(Store(self.folder/'jobs.sqlite3'),FakeEngine(),self.folder/'videos',autowork=False)
        self.server=AppServer(('127.0.0.1',0),self.manager,'test-session-secret')
        self.origin=f'http://127.0.0.1:{self.server.server_port}'
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.manager.store.close();self.temp.cleanup()

    def request(self,path,body=None,headers=None,authenticated=True):
        h={'X-FrameDock-Token':'test-session-secret'} if authenticated else {}
        h.update(headers or {})
        data=json.dumps(body).encode() if body is not None else None
        return self.opener.open(urllib.request.Request(self.origin+path,data=data,headers=h),timeout=4)

    def test_static_assets_have_csp(self):
        for path in ['/','/app.js','/style.css','/icon.svg']:
            with self.subTest(path=path),self.request(path,authenticated=False) as response:
                self.assertEqual(response.status,200)
                self.assertIn("frame-ancestors 'none'",response.headers['Content-Security-Policy'])
                self.assertGreater(len(response.read()),20)

    def test_private_api_requires_session_token(self):
        with self.assertRaises(urllib.error.HTTPError) as result:self.request('/api/state',authenticated=False)
        self.assertEqual(result.exception.code,403)

    def test_reject_other_origin_even_with_token(self):
        with self.assertRaises(urllib.error.HTTPError) as result:self.request('/api/action',{'action':'start'},headers={'Origin':'https://evil.example'})
        self.assertEqual(result.exception.code,403)

    def test_reject_foreign_host_dns_rebinding(self):
        with self.assertRaises(urllib.error.HTTPError) as result:self.request('/api/state',headers={'Host':'evil.example'})
        self.assertEqual(result.exception.code,403)

    def test_add_and_pause_api(self):
        opts=dict(self.manager.settings,folder=str(self.folder/'中文输出'))
        with self.request('/api/add',{'text':'https://vimeo.com/123','options':opts}) as response:
            self.assertEqual(json.load(response)['added'],1)
        with self.request('/api/action',{'action':'pause'}) as response:self.assertTrue(json.load(response)['ok'])
        with self.request('/api/state') as response:self.assertEqual(json.load(response)['jobs'][0]['state'],'paused')

    def test_unknown_routes_and_traversal_are_not_served(self):
        for path in ['/core.py','/../core.py','/api/unknown']:
            with self.subTest(path=path),self.assertRaises(urllib.error.HTTPError) as result:self.request(path)
            self.assertEqual(result.exception.code,404)

    def test_csv_escapes_formula_titles(self):
        self.manager.add('https://vimeo.com/123',self.manager.settings,start=False)
        job=next(iter(self.manager.jobs.values()));job['title']='=HYPERLINK("x")'
        with self.request('/api/export') as response:
            data=response.read().decode('utf-8-sig')
            self.assertIn("'=HYPERLINK",data)


if __name__=='__main__':unittest.main()
