import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import server


class PlaybackPilotTests(unittest.TestCase):
    def test_enable_and_rollback_keep_original_url_and_video_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            uploads = root / 'uploads'
            uploads.mkdir()
            source = uploads / 'sample.mp4'
            mobile = uploads / 'sample.mobile.mp4'
            pilot = uploads / 'sample.pilot.mobile.mp4'
            ready = uploads / 'sample.pilot-ready'
            source.write_bytes(b'original'); mobile.write_bytes(b'existing')
            video = dict(id=46, media_url='/media/uploads/sample.mp4',
                         duration_seconds=120, reward_interval_seconds=60,
                         reward_points=1, subtitle_cues='[]')
            with patch.object(server, 'MEDIA_ROOT', root), patch.object(server, 'UPLOAD_ROOT', uploads):
                def selected(): return server.enrich_video(None, video)
                pilot.write_bytes(b'new-complete')
                self.assertEqual(selected()['playback_url'], '/media/uploads/sample.mobile.mp4')
                ready.touch()
                result = selected()
                self.assertEqual(result['playback_url'], '/media/uploads/sample.pilot.mobile.mp4')
                self.assertEqual(result['media_url'], video['media_url'])
                self.assertEqual((result['id'], result['total_points']), (46, 2))
                ready.unlink()
                self.assertEqual(selected()['playback_url'], '/media/uploads/sample.mobile.mp4')
                self.assertEqual(pilot.read_bytes(), b'new-complete')
                self.assertEqual(mobile.read_bytes(), b'existing')

    def test_marker_without_completed_pilot_falls_back(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); uploads = root / 'uploads'; uploads.mkdir()
            (uploads / 'sample.pilot-ready').touch()
            (uploads / 'sample.faststart.mp4').write_bytes(b'fallback')
            video = dict(id=1, media_url='/media/uploads/sample.mp4', duration_seconds=120,
                         reward_interval_seconds=60, reward_points=1, subtitle_cues='[]')
            with patch.object(server, 'MEDIA_ROOT', root), patch.object(server, 'UPLOAD_ROOT', uploads):
                self.assertEqual(server.enrich_video(None, video)['playback_url'], '/media/uploads/sample.faststart.mp4')
