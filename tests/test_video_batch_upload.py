"""Exercise the batch client against the real backend using an isolated database."""
import copy
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import server
from scripts import video_batch_upload as batch


class QuietHandler(server.AppHandler):
    def log_message(self, *args):
        pass


class VideoBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.password = secrets.token_urlsafe(24)
        self.patches = [patch.object(server, "DB_PATH", self.root / "database" / "test.sqlite3"),
                        patch.object(server, "MEDIA_ROOT", self.root / "storage"),
                        patch.object(server, "UPLOAD_ROOT", self.root / "storage" / "uploads"),
                        patch.dict(os.environ, {"LOCAL_ADMIN_PASSWORD": self.password})]
        for item in self.patches:
            item.start()
        server.MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
        server.initialize_database(reset=True)
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.client = batch.Client(f"http://127.0.0.1:{self.httpd.server_port}", timeout=5)
        self.client.login("admin", self.password)
        self.video = self.root / "测试视频.mp4"
        # A transport fixture with the MP4 signature, not a playback fixture.
        self.video.write_bytes(b"\x00\x00\x00\x18ftypisom" + bytes(range(256)) * 100)
        self.cover = self.root / "cover.jpg"
        Image.new("RGB", (32, 24), "blue").save(self.cover)
        self.manifest = {"version": 1, "reviewed": True, "items": [{
            "path": str(self.video), "sha256": batch.digest(self.video), "sizeBytes": self.video.stat().st_size,
            "coverPath": str(self.cover), "title": "批量上传测试", "summary": "本地隔离数据库上传测试。",
            "category": "测试", "collection": "批量测试合集", "status": "DRAFT",
            "durationSeconds": 60, "rewardIntervalSeconds": 30, "rewardPoints": 1}]}
        self.state = self.root / "state.json"

    def tearDown(self):
        self.client.logout()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def upload(self, **kwargs):
        return batch.run_batch(self.client, self.manifest, self.state, **kwargs)

    def test_upload_resume_and_verify_do_not_duplicate(self):
        before = len(self.client.videos())
        result = self.upload()
        record = next(iter(result["items"].values()))
        self.assertEqual(record["phase"], "verified")
        uploaded_files = list(server.UPLOAD_ROOT.iterdir())
        self.upload()
        self.upload(verify_only=True)
        self.assertEqual(len(self.client.videos()), before + 1)
        self.assertEqual(list(server.UPLOAD_ROOT.iterdir()), uploaded_files)
        self.assertNotIn(self.password, self.state.read_text())
        self.assertNotIn(self.client.token, self.state.read_text())

    def test_lost_create_response_recovers_existing_record(self):
        original = self.client.request
        def lose_response(method, path, *args, **kwargs):
            response = original(method, path, *args, **kwargs)
            if method == "POST" and path == "/api/admin/videos":
                raise OSError("Simulated lost response")
            return response
        before = len(self.client.videos())
        with patch.object(self.client, "request", side_effect=lose_response):
            with self.assertRaises(OSError):
                self.upload()
        self.upload()
        self.assertEqual(len(self.client.videos()), before + 1)

    def test_changed_file_or_reviewed_metadata_is_rejected(self):
        self.upload()
        self.manifest["items"][0]["title"] = "改动后的标题"
        with self.assertRaises(batch.UploadError):
            self.upload()
        self.video.write_bytes(b"changed")
        with self.assertRaises(batch.UploadError):
            batch.validate(self.manifest)

    def test_duplicate_content_rejected_before_network_write(self):
        duplicate = copy.deepcopy(self.manifest["items"][0])
        duplicate["title"] = "同内容不同名称"
        self.manifest["items"].append(duplicate)
        with self.assertRaises(batch.UploadError):
            self.upload()
        self.assertFalse(self.state.exists())

    def test_uncertain_file_upload_stops_instead_of_reuploading(self):
        item = self.manifest["items"][0]
        batch.save_json(self.state, {"version": 1, "baseUrl": self.client.base_url, "items": {
            item["sha256"]: {"signature": batch.signature(item), "phase": "uploading_video"}}})
        with self.assertRaises(batch.UploadError):
            self.upload()

    def test_other_origin_and_same_title_conflict_rejected(self):
        self.manifest["items"][0]["title"] = self.client.videos()[0]["title"]
        with self.assertRaises(batch.UploadError):
            self.upload()
        self.manifest["items"][0]["title"] = "批量上传测试"
        batch.save_json(self.state, {"version": 1, "baseUrl": "https://different.example", "items": {}})
        with self.assertRaises(batch.UploadError):
            self.upload()

    def test_corrupted_remote_file_fails_verification(self):
        state = self.upload()
        record = next(iter(state["items"].values()))
        remote = server.UPLOAD_ROOT / record["mediaUrl"].split("/")[-1]
        remote.write_bytes(b"damaged")
        with self.assertRaises(batch.UploadError):
            self.upload(verify_only=True)

    def test_login_required_and_plaintext_remote_disallowed(self):
        anonymous = batch.Client(self.client.base_url)
        with self.assertRaises(batch.UploadError):
            anonymous.request("POST", "/api/admin/uploads/videos?filename=test.mp4", file=self.video)
        with self.assertRaises(batch.UploadError):
            batch.Client("http://example.com")
        with self.assertRaises(batch.UploadError):
            batch.Client("https://user:secret@example.com")

    def test_signed_oss_upload_never_forwards_administrator_token(self):
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 200; response.read.return_value = b''; response.getheaders.return_value = []
        url = 'https://your-oss-bucket.oss-cn-beijing.aliyuncs.com/knowledge-points%2Fvideos%2Fvideo-test.mp4?signature=secret'
        with patch.object(batch.http.client, 'HTTPSConnection', return_value=connection):
            self.client.signed_transfer('PUT', url, file=self.video,
                headers={'Content-Type':'video/mp4','Authorization':'must-not-forward','x-oss-forbid-overwrite':'true'})
        sent_headers = dict(call.args for call in connection.putheader.call_args_list)
        self.assertNotIn('Authorization', sent_headers)
        self.assertEqual(sent_headers['Content-Length'], str(self.video.stat().st_size))
        self.assertEqual(b''.join(call.args[0] for call in connection.send.call_args_list), self.video.read_bytes())
        with self.assertRaises(batch.UploadError): self.client.signed_transfer('PUT', 'https://evil.example/video', file=self.video)

    def test_cloud_endpoints_require_admin_and_preserve_media_identity(self):
        from app import oss_media
        cloud = Mock()
        cloud.public_origin = 'https://your-oss-bucket.oss-cn-beijing.aliyuncs.com'
        cloud.signed_put.return_value = (cloud.public_origin+'/knowledge-points/videos/upload', {'Content-Type':'video/mp4'})
        cloud.signed_get.return_value = cloud.public_origin+'/knowledge-points/videos/read?temporary=signature'
        cloud.head.return_value = {'bytes':self.video.stat().st_size, 'crc64':'123'}
        cloud.sample.return_value = self.video.read_bytes()[:16]
        with patch.dict(os.environ, {'OSS_MEDIA_ENABLED':'1','OSS_DIRECT_UPLOAD_ENABLED':'1'}), patch.object(oss_media,'client',return_value=cloud):
            anonymous = batch.Client(self.client.base_url)
            for method, path, payload in [('GET','/api/admin/uploads/video-capabilities',None),
                    ('POST','/api/admin/uploads/oss/init',{'filename':'x.mp4','size':16}),
                    ('POST','/api/admin/uploads/oss/complete',{'uploadId':'unknown'}),
                    ('GET','/api/admin/uploads/oss/link?filename=video-x.mp4',None)]:
                with self.assertRaises(batch.UploadError): anonymous.request(method,path,payload)
            self.assertTrue(self.client.request('GET','/api/admin/uploads/video-capabilities')['directUpload'])
            ticket = self.client.request('POST','/api/admin/uploads/oss/init', {'filename':'x.mp4','size':self.video.stat().st_size})
            result = self.client.request('POST','/api/admin/uploads/oss/complete',{'uploadId':ticket['uploadId']})
            self.assertEqual(result['url'],'/media/uploads/'+ticket['uploadId'])
            self.assertEqual(result,self.client.request('POST','/api/admin/uploads/oss/complete',{'uploadId':ticket['uploadId']}))
            link = self.client.request('GET','/api/admin/uploads/oss/link?filename='+ticket['uploadId'])['url']
            self.assertEqual(link,cloud.signed_get.return_value)
            conn = self.client.connection()
            conn.request('GET',result['url'],headers={'Range':'bytes=0-15'})
            response = conn.getresponse()
            self.assertEqual(response.status,302)
            self.assertEqual(response.getheader('Location'),link)
            self.assertEqual(response.read(),b'')
            conn.close()
            self.assertFalse((server.UPLOAD_ROOT/ticket['uploadId']).exists())

    def test_manifest_requires_review_and_process_lock(self):
        self.manifest["reviewed"] = False
        with self.assertRaises(batch.UploadError):
            self.upload()
        lock = self.root / "job.lock"
        with batch.batch_lock(lock):
            with self.assertRaises(batch.UploadError):
                with batch.batch_lock(lock):
                    self.fail("second process lock must fail")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe required")
    def test_prepare_reads_real_duration_and_preserves_manifest(self):
        folder = self.root / "real"
        folder.mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x48:d=2",
                        "-c:v", "libx264", "-y", str(folder / "clip.mp4")], check=True, capture_output=True)
        manifest = self.root / "prepared" / "manifest.json"
        batch.prepare(folder, manifest, 0.1)
        data = batch.read_json(manifest)
        self.assertEqual(data["items"][0]["durationSeconds"], 2)
        self.assertFalse(data["reviewed"])
        self.assertTrue(Path(data["items"][0]["coverPath"]).is_file())
        with self.assertRaises(batch.UploadError):
            batch.prepare(folder, manifest, 0.1)


if __name__ == "__main__":
    unittest.main()
