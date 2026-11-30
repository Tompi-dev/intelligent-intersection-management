"""HTTP contract tests for local video delivery and mutation safeguards."""
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import vision_studio


class StudioHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.root=Path(cls.temp.name)
        run=cls.root/'sample';run.mkdir();(run/'video.mp4').write_bytes(b'0123456789')
        cls.patch=patch.object(vision_studio,'RUNS',cls.root);cls.patch.start()
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),vision_studio.Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.port=cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.patch.stop();cls.temp.cleanup()

    def request(self,method,url,body=None,headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.port)
        c.request(method,url,body=body,headers=headers or {})
        r=c.getresponse();data=r.read();status=r.status;h=dict(r.getheaders());c.close()
        return status,h,data

    def test_health_identifies_application(self):
        status,h,data=self.request('GET','/api/health')
        self.assertEqual(status,200);self.assertEqual(json.loads(data)['app'],'intersection-vision-studio')

    def test_video_ranges_allow_seeking(self):
        status,h,data=self.request('GET','/runs/sample/video.mp4',headers={'Range':'bytes=2-5'})
        self.assertEqual(status,206);self.assertEqual(data,b'2345');self.assertEqual(h['Content-Range'],'bytes 2-5/10')

    def test_invalid_range_rejected(self):
        status,_,_=self.request('GET','/runs/sample/video.mp4',headers={'Range':'bytes=20-30'})
        self.assertEqual(status,416)

    def test_path_traversal_rejected(self):
        status,_,_=self.request('GET','/runs/sample/../../vision/sources.json')
        self.assertEqual(status,404)

    def test_foreign_origin_cannot_start_inference(self):
        status,_,_=self.request('POST','/api/analyse',body='{}',headers={'Content-Type':'application/json','Origin':'https://example.com'})
        self.assertEqual(status,403)

    def test_server_rejects_arbitrary_video_urls(self):
        status,_,_=self.request('POST','/api/analyse',body=json.dumps({'source':'https://example.com/video.mp4','profile':{}}),headers={'Content-Type':'application/json'})
        self.assertEqual(status,400)


if __name__=='__main__':unittest.main()
