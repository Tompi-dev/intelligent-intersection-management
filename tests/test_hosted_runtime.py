from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from src import hosted_runtime as hosted


class FakeRequest:
    def __init__(self,cookie=''):self.headers={'Cookie':cookie}


class HostedWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.base=self.root/'artifacts/hosted-sessions';self.seed=self.root/'artifacts/vision'
        folder=self.seed/'public-demo';folder.mkdir(parents=True)
        (folder/'result.json').write_text('{"public":true}')
        (folder/'video.mp4').write_bytes(b'public-video')
        (folder/'reports').mkdir();(folder/'reports/private.json').write_text('NEVER COPY')
        (self.root/'deployment').mkdir()
        (self.root/'deployment/public-manifest.json').write_text(json.dumps({'runs':['public-demo']}))
        self.env=patch.dict(os.environ,{'IIM_HOSTED':'1','IIM_SESSION_DIR':str(self.base),'IIM_PUBLIC_ORIGIN':'https://example.up.railway.app'})
        self.env.start();self.scope=patch.object(hosted,'ROOT',self.root);self.scope.start()

    def tearDown(self):self.scope.stop();self.env.stop();self.temp.cleanup()

    def test_two_visitors_never_share_uploads_or_generated_reports(self):
        a,b=FakeRequest(),FakeRequest();ar=hosted.request_root(a,self.seed);br=hosted.request_root(b,self.seed)
        self.assertNotEqual(ar,br)
        (ar/'private-result.json').write_text('private')
        self.assertFalse((br/'private-result.json').exists())
        self.assertFalse((ar/'public-demo/reports').exists())
        self.assertIn('HttpOnly',a._workspace_cookie);self.assertIn('Secure',a._workspace_cookie)

    def test_a_cookie_returns_only_its_own_workspace(self):
        a=FakeRequest();root=hosted.request_root(a,self.seed)
        token=SimpleCookie(a._workspace_cookie)[hosted.COOKIE].value
        b=FakeRequest(hosted.COOKIE+'='+token)
        self.assertEqual(hosted.request_root(b,self.seed),root)

    def test_invalid_cookie_cannot_select_arbitrary_directory(self):
        root=hosted.request_root(FakeRequest(hosted.COOKIE+'=../../outside'),self.seed)
        self.assertTrue(root.is_relative_to(self.base));self.assertTrue(hosted.TOKEN.fullmatch(root.name))

    def test_seed_metadata_changes_do_not_modify_public_original(self):
        root=hosted.request_root(FakeRequest(),self.seed)
        (root/'public-demo/result.json').write_text('changed')
        self.assertEqual((self.seed/'public-demo/result.json').read_text(),'{"public":true}')

    def test_expired_cookie_gets_fresh_workspace(self):
        a=FakeRequest();old=hosted.request_root(a,self.seed)
        os.utime(old,(time.time()-7*3600,time.time()-7*3600))
        token=SimpleCookie(a._workspace_cookie)[hosted.COOKIE].value
        fresh=hosted.request_root(FakeRequest(hosted.COOKIE+'='+token),self.seed)
        self.assertNotEqual(old,fresh);self.assertFalse(old.exists())

    def test_workspace_cannot_escape_artifacts(self):
        with patch.dict(os.environ,{'IIM_SESSION_DIR':str(self.root/'outside')}):
            with self.assertRaises(ValueError):hosted.request_root(FakeRequest(),self.seed)

    def test_quota_rejects_an_oversized_addition(self):
        root=hosted.request_root(FakeRequest(),self.seed)
        with self.assertRaises(ValueError):hosted.ensure_storage(root,351*1024**2)


if __name__=='__main__':unittest.main()
