import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from app import video_delivery


class VideoDeliveryQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.connection = sqlite3.connect(':memory:')
        self.connection.row_factory = sqlite3.Row
        self.connection.execute('CREATE TABLE videos(media_url TEXT,deleted_at TEXT,status TEXT)')
        self.addCleanup(self.connection.close)

    @contextmanager
    def database(self):
        yield self.connection

    def upload(self, name, modified):
        path = self.root/name
        path.write_bytes(b'queue-fixture')
        os.utime(path,(modified,modified))
        return path

    def test_new_uploads_and_unpublished_webm_are_included(self):
        old = self.upload('video-old.mp4',1)
        draft = self.upload('draft.webm',2)
        fresh = self.upload('video-new.webm',3)
        self.connection.execute("INSERT INTO videos VALUES('/media/uploads/draft.webm',NULL,'DRAFT')")
        self.assertEqual(video_delivery.pending_sources(self.database,self.root,{}),[fresh,draft,old])

    def test_ignore_partial_sidecars_deleted_and_outside_files(self):
        for name in ('video-a.mobile.mp4','video-a.faststart.mp4','video-a.mobile.partial.mp4','video-upload.mp4.part','video-deleted.mp4'):
            self.upload(name,1)
        self.connection.execute("INSERT INTO videos VALUES('/media/uploads/video-deleted.mp4','2026-09-09','OFFLINE')")
        self.connection.execute("INSERT INTO videos VALUES('/media/uploads/../outside.mp4',NULL,'PUBLISHED')")
        self.assertEqual(video_delivery.pending_sources(self.database,self.root,{}),[])

    def test_completed_files_skip_and_failures_retry_after_cooldown(self):
        ready = self.upload('video-ready.mp4',1)
        video_delivery.playback_target(ready).write_bytes(b'done')
        retry = self.upload('video-retry.webm',2)
        self.assertEqual(video_delivery.pending_sources(self.database,self.root,{str(retry):101},100),[])
        self.assertEqual(video_delivery.pending_sources(self.database,self.root,{str(retry):101},102),[retry])

    def test_worker_refreshes_queue_between_files(self):
        older = self.upload('video-older.mp4',1)
        current = self.upload('video-current.mp4',2)
        stop = threading.Event()
        order = []
        def prepare(source):
            order.append(source.name)
            target=video_delivery.playback_target(source)
            target.write_bytes(b'done')
            if len(order)==1:self.upload('video-arrived.webm',3)
            if len(order)==3:stop.set()
            return target
        with patch.object(video_delivery.shutil,'which',return_value='/usr/bin/ffmpeg'),patch.object(video_delivery,'prepare',side_effect=prepare):
            video_delivery.worker(self.database,self.root,stop)
        self.assertEqual(order,[current.name,'video-arrived.webm',older.name])

    def test_worker_recovers_from_queue_failure(self):
        source=self.upload('video-recovered.mp4',1)
        stop=threading.Event()
        def prepare(path):
            target=video_delivery.playback_target(path);target.write_bytes(b'done');stop.set();return target
        with patch.object(video_delivery.shutil,'which',return_value='/usr/bin/ffmpeg'),patch.object(video_delivery,'pending_sources',side_effect=[OSError('temporary'),[source]]),patch.object(stop,'wait'),patch.object(video_delivery,'prepare',side_effect=prepare):
            video_delivery.worker(self.database,self.root,stop)

    def test_legacy_is_queued_and_pilot_is_not_reencoded(self):
        old=self.upload('video-old.mp4',1)
        old.with_name('video-old.mobile.mp4').write_bytes(b'legacy')
        pilot=self.upload('video-pilot.mp4',2)
        pilot.with_name('video-pilot.pilot.mobile.mp4').write_bytes(b'pilot')
        pilot.with_name('video-pilot.pilot-ready').touch()
        self.assertEqual(video_delivery.pending_sources(self.database,self.root,{}),[old])

    def test_retirement_waits_and_never_removes_original_or_unreplaced_file(self):
        original=self.upload('video-kept.mp4',1)
        old=original.with_name('video-kept.mobile.mp4');old.write_bytes(b'legacy')
        marker=original.with_name('video-kept.v2-activated');marker.write_text('100')
        video_delivery.retire_legacy(self.root,90000)
        self.assertTrue(old.exists())
        video_delivery.playback_target(original).write_bytes(b'validated')
        video_delivery.retire_legacy(self.root,101)
        self.assertTrue(old.exists())
        video_delivery.retire_legacy(self.root,90000)
        self.assertFalse(old.exists());self.assertTrue(original.exists())

    def test_low_space_keeps_current_playable_file(self):
        from collections import namedtuple
        source=self.upload('video-low.mp4',1)
        legacy=source.with_name('video-low.mobile.mp4');legacy.write_bytes(b'available')
        info={'format':{'duration':'600'},'streams':[{'codec_type':'video','codec_name':'h264','width':1280,'height':720}]}
        with patch.object(video_delivery,'probe',return_value=info),patch.object(video_delivery.shutil,'disk_usage',return_value=namedtuple('Usage','total used free')(100,90,10)),patch.object(video_delivery.subprocess,'run') as run:
            with self.assertRaises(OSError):video_delivery.prepare(source)
            run.assert_not_called()
        self.assertEqual(legacy.read_bytes(),b'available')
