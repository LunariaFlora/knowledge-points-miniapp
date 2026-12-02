import hashlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg/ffprobe required')
class PlaybackMediaTests(unittest.TestCase):
    def test_streaming_copy_keeps_original_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / 'sample.mp4'
            subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=green:s=160x90:d=1','-c:v','libx264',str(original)],check=True)
            digest = hashlib.sha256(original.read_bytes()).hexdigest()
            db = sqlite3.connect(root / 'media.sqlite3')
            db.execute('CREATE TABLE videos(id INTEGER,media_url TEXT,deleted_at TEXT)')
            db.execute("INSERT INTO videos VALUES (1,'/media/uploads/sample.mp4',NULL)")
            db.commit(); db.close()
            command = [sys.executable,'scripts/prepare_video_playback.py','--database',str(root/'media.sqlite3'),'--uploads',str(root)]
            subprocess.run(command,check=True,capture_output=True)
            target = root / 'sample.faststart.mp4'
            first = target.read_bytes()
            self.assertLess(first.index(b'moov'),first.index(b'mdat'))
            second = subprocess.run(command,check=True,capture_output=True,text=True)
            self.assertIn('exists',second.stdout)
            self.assertEqual(first,target.read_bytes())
            self.assertEqual(digest,hashlib.sha256(original.read_bytes()).hexdigest())
