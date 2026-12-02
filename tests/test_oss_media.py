import hashlib
import os
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch, Mock
from app import oss_media, video_delivery


class Cloud:
    def __init__(self): self.objects = {}; self.uploaded = []
    def signed_put(self,key,size,kind): return 'https://example.invalid/upload', {'Content-Type':kind}
    def signed_get(self,key,internal=False): return 'https://example.invalid/'+key
    def head(self,key):
        return {'bytes':len(self.objects[key]),'crc64':'123'} if key in self.objects else None
    def sample(self,key,start,end): return self.objects[key][start:end+1]
    def verify_playback(self,path,key):
        if self.objects[key] != Path(path).read_bytes():
            raise oss_media.MediaError('PlaybackMismatch')
    def verified_upload(self,path,checkpoint):
        data=Path(path).read_bytes(); key=oss_media.PREFIX+path.name
        self.objects[key]=data; self.uploaded.append(path.name)
        return {'name':path.name,'key':key,'bytes':len(data),'crc64':'123','sha256':hashlib.sha256(data).hexdigest()}


class OSSMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.c=sqlite3.connect(':memory:'); self.c.row_factory=sqlite3.Row
        self.addCleanup(self.c.close)
        self.c.executescript('CREATE TABLE staff_users(id INTEGER PRIMARY KEY); INSERT INTO staff_users VALUES(1); CREATE TABLE videos(id INTEGER,media_url TEXT,deleted_at TEXT);')
        oss_media.initialize(self.c)
        self.cloud=Cloud()

    @contextmanager
    def database(self):
        with self.c: yield self.c

    def ticket(self):
        ticket=oss_media.create_ticket(self.c,1,'example.mp4',16,self.cloud)
        name=ticket['uploadId']; self.cloud.objects[oss_media.PREFIX+name]=b'0000ftyp12345678'
        return name

    def test_upload_ticket_bounds_and_ownership(self):
        for size in (0,-1,True,oss_media.MAX_BYTES+1):
            with self.assertRaises(oss_media.MediaError): oss_media.create_ticket(self.c,1,'x.mp4',size,self.cloud)
        name=self.ticket()
        with self.assertRaises(oss_media.MediaError): oss_media.complete_ticket(self.c,2,name,self.cloud)
        result=oss_media.complete_ticket(self.c,1,name,self.cloud)
        self.assertEqual(oss_media.complete_ticket(self.c,1,name,self.cloud),result)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM media_objects').fetchone()[0],1)

    def test_incomplete_and_non_video_upload_does_not_activate(self):
        name=self.ticket(); key=oss_media.PREFIX+name
        self.cloud.objects[key]=b'x'
        with self.assertRaises(oss_media.MediaError): oss_media.complete_ticket(self.c,1,name,self.cloud)
        self.cloud.objects[key]=b'x'*16
        with self.assertRaises(oss_media.MediaError): oss_media.complete_ticket(self.c,1,name,self.cloud)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM media_objects').fetchone()[0],0)

    def test_ready_video_migrates_without_waiting_for_unconverted_video(self):
        self.c.execute("INSERT INTO videos VALUES(1,'/media/uploads/video-a.mp4',NULL)")
        self.c.execute("INSERT INTO videos VALUES(2,'/media/uploads/video-b.mp4',NULL)")
        a=self.root/'video-a.mp4'; a.write_bytes(b'original')
        video_delivery.playback_target(a).write_bytes(b'new')
        with patch.dict(os.environ,{'OSS_MEDIA_ENABLED':'1','OSS_MIGRATION_ENABLED':'1'}):
            self.assertTrue(oss_media.process_one(self.database,self.root,self.root/'check',self.cloud))
        self.assertEqual(len(self.cloud.uploaded),2)
        self.assertEqual(self.c.execute('SELECT source_name FROM media_pairs').fetchone()[0],a.name)

    def test_unconverted_first_row_does_not_block_later_ready_video(self):
        self.c.execute("INSERT INTO videos VALUES(1,'/media/uploads/video-wait.mp4',NULL)")
        self.c.execute("INSERT INTO videos VALUES(2,'/media/uploads/video-ready.mp4',NULL)")
        waiting=self.root/'video-wait.mp4'; waiting.write_bytes(b'keep')
        ready=self.root/'video-ready.mp4'; ready.write_bytes(b'original')
        video_delivery.playback_target(ready).write_bytes(b'playback')
        with patch.dict(os.environ,{'OSS_MEDIA_ENABLED':'1','OSS_MIGRATION_ENABLED':'1','OSS_LOCAL_CLEANUP_ENABLED':'1'}):
            self.assertTrue(oss_media.process_one(self.database,self.root,self.root/'check',self.cloud))
        self.assertEqual(waiting.read_bytes(),b'keep')
        self.assertFalse(ready.exists())

    def test_failed_playback_validation_preserves_local_pair_and_mapping(self):
        a=self.root/'video-a.mp4'; a.write_bytes(b'original')
        target=video_delivery.playback_target(a); target.write_bytes(b'new')
        self.c.execute("INSERT INTO videos VALUES(1,'/media/uploads/video-a.mp4',NULL)")
        with patch.dict(os.environ,{'OSS_MEDIA_ENABLED':'1','OSS_MIGRATION_ENABLED':'1','OSS_LOCAL_CLEANUP_ENABLED':'1'}), patch.object(self.cloud,'verify_playback',side_effect=oss_media.MediaError('PlaybackDecodeFailed')):
            with self.assertRaises(oss_media.MediaError):
                oss_media.process_one(self.database,self.root,self.root/'check',self.cloud)
        self.assertTrue(a.exists()); self.assertTrue(target.exists())
        self.assertFalse(self.c.execute('SELECT 1 FROM media_pairs').fetchone())

    def test_real_playback_verifier_rejects_bad_public_bytes(self):
        target=self.root/'video-check.v2.mobile.mp4'; target.write_bytes(b'correct bytes')
        provider=object.__new__(oss_media.OSSClient)
        provider.public=Mock()
        response=provider.public.get_object.return_value
        response.status=206; response.read.return_value=b'wrong bytes'
        with patch.object(video_delivery,'probe',return_value={'format':{'duration':'3'}}), patch.object(oss_media.subprocess,'run'):
            with self.assertRaisesRegex(oss_media.MediaError,'PublicPlaybackRangeMismatch'):
                provider.verify_playback(target,'test-key')
        response.close.assert_called_once()

    def test_real_playback_verifier_closes_response_after_valid_read(self):
        target=self.root/'video-check.v2.mobile.mp4'; target.write_bytes(b'correct bytes')
        provider=object.__new__(oss_media.OSSClient)
        provider.public=Mock()
        response=provider.public.get_object.return_value
        response.status=206; response.read.return_value=target.read_bytes()
        with patch.object(video_delivery,'probe',return_value={'format':{'duration':'3'}}), patch.object(oss_media.subprocess,'run') as decode:
            provider.verify_playback(target,'test-key')
        decode.assert_called_once(); response.close.assert_called_once()

    def test_verified_pair_activates_then_cleanup_preserves_unconverted(self):
        a=self.root/'video-a.mp4'; a.write_bytes(b'original')
        target=video_delivery.playback_target(a); target.write_bytes(b'new')
        other=self.root/'video-unconverted.mp4'; other.write_bytes(b'keep')
        self.c.execute("INSERT INTO videos VALUES(1,'/media/uploads/video-a.mp4',NULL)")
        with patch.dict(os.environ,{'OSS_MEDIA_ENABLED':'1','OSS_MIGRATION_ENABLED':'1','OSS_LOCAL_CLEANUP_ENABLED':'1'}):
            self.assertTrue(oss_media.process_one(self.database,self.root,self.root/'check',self.cloud))
            self.assertFalse(a.exists()); self.assertFalse(target.exists()); self.assertTrue(other.exists())
            self.assertTrue(oss_media.all_converted(self.c,self.root))
            self.assertIn(target.name,oss_media.playback_url(self.c,a.name,self.cloud))
            self.assertIn(target.name,oss_media.object_url(self.c,'video-a.mobile.mp4',self.cloud))
            self.assertFalse(oss_media.process_one(self.database,self.root,self.root/'check',self.cloud))
        self.assertEqual(len(self.cloud.uploaded),2)

    def test_failed_upload_does_not_activate_or_delete_local_files(self):
        a=self.root/'video-a.mp4'; a.write_bytes(b'original')
        target=video_delivery.playback_target(a); target.write_bytes(b'new')
        self.c.execute("INSERT INTO videos VALUES(1,'/media/uploads/video-a.mp4',NULL)")
        with patch.dict(os.environ,{'OSS_MEDIA_ENABLED':'1','OSS_MIGRATION_ENABLED':'1','OSS_LOCAL_CLEANUP_ENABLED':'1'}), patch.object(self.cloud,'verified_upload',side_effect=OSError):
            with self.assertRaises(OSError): oss_media.process_one(self.database,self.root,self.root/'check',self.cloud)
        self.assertTrue(a.exists()); self.assertTrue(target.exists())
        self.assertFalse(self.c.execute('SELECT 1 FROM media_pairs').fetchone())

    def test_changed_local_file_is_not_deleted(self):
        a=self.root/'video-a.mp4'; a.write_bytes(b'original')
        target=video_delivery.playback_target(a); target.write_bytes(b'new')
        for path in (a,target): oss_media.save_object(self.c,self.cloud.verified_upload(path,self.root))
        self.c.execute('INSERT INTO media_pairs VALUES(?,?,0,0)',(a.name,target.name))
        target.write_bytes(b'changed')
        with patch.dict(os.environ,{'OSS_LOCAL_CLEANUP_ENABLED':'1'}):
            with self.assertRaises(oss_media.MediaError): oss_media.cleanup_pair(self.database,self.root,a.name)
        self.assertTrue(a.exists()); self.assertTrue(target.exists())

    def test_direct_upload_uses_remote_input_without_local_original(self):
        name=self.ticket(); oss_media.complete_ticket(self.c,1,name,self.cloud)
        target=video_delivery.playback_target(self.root/name)
        def prepare(source,input_url=None):
            self.assertIn(oss_media.PREFIX+name,input_url)
            self.assertFalse(source.exists()); target.write_bytes(b'new'); return target
        with patch.dict(os.environ,{'OSS_MEDIA_ENABLED':'1','OSS_LOCAL_CLEANUP_ENABLED':'1'}), patch.object(video_delivery,'prepare',side_effect=prepare):
            self.assertTrue(oss_media.process_one(self.database,self.root,self.root/'check',self.cloud))
        self.assertEqual(self.c.execute('SELECT state FROM media_upload_jobs').fetchone()[0],'READY')
        self.assertFalse(target.exists())

    def test_private_urls_only_for_known_safe_names(self):
        with patch.dict(os.environ,{'OSS_MEDIA_ENABLED':'1'}):
            self.assertIsNone(oss_media.object_url(self.c,'../../secret',self.cloud))
            self.assertIsNone(oss_media.object_url(self.c,'video-unknown.mp4',self.cloud))

    def test_signing_outage_preserves_catalogue_and_retries_at_media_endpoint(self):
        name=self.ticket(); oss_media.complete_ticket(self.c,1,name,self.cloud)
        with patch.dict(os.environ,{'OSS_MEDIA_ENABLED':'1'}), patch.object(self.cloud,'signed_get',side_effect=OSError):
            self.assertEqual(oss_media.playback_url(self.c,name,self.cloud),'/media/uploads/'+name)
            with self.assertRaises(oss_media.MediaError): oss_media.object_url(self.c,name,self.cloud)

    def test_subtitle_service_accepts_encoded_signed_path(self):
        from app import auto_subtitles
        provider=object.__new__(auto_subtitles.DashScope)
        provider.base='https://dashscope.aliyuncs.com/api/v1'
        provider.request=Mock(return_value={'output':{'task_id':'task-12345678'}})
        url='https://your-oss-bucket.oss-cn-beijing.aliyuncs.com/knowledge-points%2Fvideos%2Fvideo-x.mp4?signature=test'
        with patch.dict(os.environ,{'SUBTITLE_MEDIA_ORIGIN':'https://api.example.com'}):
            self.assertEqual(provider.submit('/media/uploads/video-x.mp4',cloud_url=url),'task-12345678')
        self.assertEqual(provider.request.call_args.args[1]['input']['file_urls'],[url])
