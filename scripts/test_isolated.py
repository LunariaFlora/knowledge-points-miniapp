"""Run development tests without resetting the developer's database or uploads."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['ENABLE_DEV_ENDPOINTS'] = '1'
from app import server

with tempfile.TemporaryDirectory(prefix='knowledge-tests-') as directory:
    root = Path(directory)
    server.DB_PATH = root / 'database' / 'test.sqlite3'
    server.MEDIA_ROOT = root / 'storage'
    server.UPLOAD_ROOT = server.MEDIA_ROOT / 'uploads'
    server.MEDIA_ROOT.mkdir()
    if (ROOT / 'storage/defaults').exists():
        shutil.copytree(ROOT / 'storage/defaults', server.MEDIA_ROOT / 'defaults')
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
