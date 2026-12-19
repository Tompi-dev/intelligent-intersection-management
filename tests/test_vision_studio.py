"""HTTP contract tests for local video delivery and mutation safeguards."""
import http.client
import importlib.util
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

    def test_damage_training_reports_validation_history_without_running_work(self):
        status,_,body=self.request('GET','/api/damage-training')
        self.assertEqual(status,200)
        data=json.loads(body)
        self.assertIn(data['state'],{'training','trained','not_started'})
        self.assertEqual(data['epochs'],30)
        self.assertTrue(all(set(r)=={'epoch','time_s','map50','map50_95'} for r in data['history']))

    def test_damage_photo_rejects_foreign_origin(self):
        status,_,_=self.request('POST','/api/damage/photo',b'photo',{'Origin':'https://example.com'})
        self.assertEqual(status,403)

    def test_full_photo_analysis_rejects_foreign_origin_and_oversize(self):
        status,_,_=self.request('POST','/api/damage/photo-analysis',b'photo',{'Origin':'https://example.com'})
        self.assertEqual(status,403)
        status,_,_=self.request('POST','/api/damage/photo-analysis',b'',{'Content-Length':str(vision_studio.MAX_PHOTO+1)})
        self.assertEqual(status,413)
        self.assertFalse(vision_studio.LOCK.locked())

    def test_damage_photo_size_rejected_before_read(self):
        status,_,_=self.request('POST','/api/damage/photo',b'',{'Content-Length':str(vision_studio.MAX_PHOTO+1)})
        self.assertEqual(status,413)

    @unittest.skipUnless(importlib.util.find_spec('cv2'),'Optional vision dependencies required')
    def test_damage_rejects_bad_photo_and_releases_lock(self):
        status,_,_=self.request('POST','/api/damage/photo',b'not photo')
        self.assertEqual(status,400)
        self.assertFalse(vision_studio.LOCK.locked())

    def test_damage_examples_cannot_read_arbitrary_paths(self):
        status,_,_=self.request('POST','/api/damage/example',json.dumps({'example':'../../secret.jpg'}),{'Content-Type':'application/json'})
        self.assertEqual(status,400)

    def test_damage_video_rejects_remote_urls_before_starting_a_job(self):
        status,_,_=self.request('POST','/api/damage/video',json.dumps({'source':'https://example.com/movie.mp4'}),{'Content-Type':'application/json'})
        self.assertEqual(status,400)
        self.assertFalse(vision_studio.LOCK.locked())

    def test_damage_video_requires_one_input_and_valid_duration(self):
        for payload in ({},{'source':'x','upload':'y'},{'upload':'../../secret','max_seconds':float('nan')}):
            status,_,_=self.request('POST','/api/damage/video',json.dumps(payload),{'Content-Type':'application/json'})
            self.assertEqual(status,400)
        self.assertFalse(vision_studio.LOCK.locked())

    def test_source_viewer_cannot_read_non_allowlisted_files(self):
        status,_,_=self.request('GET','/api/source?name=../../secret')
        self.assertEqual(status,400)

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

    def test_connected_status_starts_idle(self):
        status,_,data=self.request('GET','/api/control-status?run=sample')
        self.assertEqual(status,200)
        self.assertEqual(json.loads(data)['state'],'idle')

    def test_connected_status_rejects_traversal(self):
        status,_,_=self.request('GET','/api/control-status?run=../../outside')
        self.assertEqual(status,400)

    def test_connected_control_cannot_use_detection_only_result(self):
        folder=self.root/'detection-only';folder.mkdir(exist_ok=True)
        data={'profile':{'observed_arms':[],'gates':[]},'manifest':{}}
        (folder/'result.json').write_text(json.dumps(data))
        status,_,body=self.request('POST','/api/control',json.dumps({
            'run':'detection-only','acknowledge_synthetic_geometry':True}),{'Content-Type':'application/json'})
        self.assertEqual(status,400)
        self.assertIn('Directional',json.loads(body)['error'])

    def test_connected_control_requires_geometry_acknowledgement(self):
        folder=self.root/'ack-test';folder.mkdir(exist_ok=True)
        (folder/'result.json').write_text('{}')
        status,_,body=self.request('POST','/api/control',json.dumps({'run':'ack-test'}),{'Content-Type':'application/json'})
        self.assertEqual(status,400)
        self.assertIn('Acknowledge',json.loads(body)['error'])

    def test_upload_rejects_foreign_origin(self):
        status,_,_=self.request('POST','/api/upload?filename=test.mp4',b'video',
            {'Content-Type':'application/octet-stream','Origin':'https://example.com'})
        self.assertEqual(status,403)

    def test_upload_rejects_oversized_body_before_reading(self):
        status,_,_=self.request('POST','/api/upload?filename=test.mp4',b'',
            {'Content-Length':str(vision_studio.MAX_UPLOAD+1)})
        self.assertEqual(status,413)

    @unittest.skipUnless(importlib.util.find_spec("cv2"), "Optional vision dependency not installed")
    def test_invalid_video_is_removed(self):
        status,_,data=self.request('POST','/api/upload?filename=broken.mp4',b'not video')
        self.assertEqual(status,400)
        self.assertIn('decode',json.loads(data)['error'])
        self.assertEqual(list((self.root/'_uploads').iterdir()),[])

    def test_upload_never_uses_client_filename_as_path(self):
        def inspect(folder,filename):
            self.assertEqual(filename,'safe.mp4')
            self.assertEqual((folder/'input.video').read_bytes(),b'video')
            data={'id':folder.name,'title':filename}
            (folder/'metadata.json').write_text(json.dumps(data))
            return data
        with patch.object(vision_studio,'inspect_upload',side_effect=inspect):
            status,_,data=self.request('POST','/api/upload?filename=../../safe.mp4',b'video')
        self.assertEqual(status,201)
        name=json.loads(data)['id']
        self.assertTrue((self.root/'_uploads'/name/'input.video').is_file())

    def test_upload_analysis_requires_own_calibration(self):
        folder=self.root/'_uploads'/'calibration-test';folder.mkdir(parents=True,exist_ok=True)
        (folder/'metadata.json').write_text('{}')
        status,_,data=self.request('POST','/api/analyse',json.dumps({
            'upload':'calibration-test','profile':{'source_id':'other','gates':[]}}),
            {'Content-Type':'application/json'})
        self.assertEqual(status,400)
        self.assertIn('belong',json.loads(data)['error'])

    def test_uploaded_job_uses_local_file_and_releases_lock(self):
        folder=self.root/'_uploads'/'local-job';folder.mkdir(parents=True,exist_ok=True)
        (folder/'metadata.json').write_text(json.dumps({'title':'my clip.mp4'}))
        profile=json.loads((vision_studio.ROOT/'vision/montreal.json').read_text())
        with patch.object(vision_studio,'process') as process, patch.object(vision_studio,'fetch_source') as remote:
            self.assertTrue(vision_studio.LOCK.acquire(blocking=False))
            vision_studio.job('uploaded-result',{'upload':'local-job','profile':profile,'max_seconds':2})
            remote.assert_not_called()
            self.assertEqual(process.call_args.args[0],folder/'input.video')
            self.assertEqual(process.call_args.kwargs['max_seconds'],2)
            self.assertFalse(vision_studio.LOCK.locked())


if __name__=='__main__':unittest.main()
