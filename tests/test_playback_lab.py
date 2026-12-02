import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest
import threading
import urllib.request
import urllib.error

spec=importlib.util.spec_from_file_location('playback_lab',Path(__file__).parents[1]/'scripts/playback_lab.py')
lab=importlib.util.module_from_spec(spec);spec.loader.exec_module(lab)
spec_server=importlib.util.spec_from_file_location('playback_lab_server',Path(__file__).parents[1]/'scripts/playback_lab_server.py')
server=importlib.util.module_from_spec(spec_server);spec_server.loader.exec_module(server)


class RangeServerTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.root=Path(self.directory.name)
        (self.root/'sample.ts').write_bytes(bytes(range(256)))
        (self.root/'index.m3u8').write_text('#EXTM3U\n',encoding='utf-8')
        self.server=server.make_server(self.root,0)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.base=f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown();self.thread.join();self.server.server_close();self.directory.cleanup()

    def test_ranges_return_exact_requested_bytes(self):
        for requested,start,end in [('bytes=8-20',8,20),('bytes=250-',250,255),('bytes=-8',248,255),('bytes=250-999',250,255)]:
            with urllib.request.urlopen(urllib.request.Request(self.base+'/sample.ts',headers={'Range':requested})) as reply:
                self.assertEqual(reply.status,206)
                self.assertEqual(reply.headers['Content-Range'],f'bytes {start}-{end}/256')
                self.assertEqual(reply.read(),bytes(range(start,end+1)))

    def test_hls_content_type_and_invalid_ranges(self):
        with urllib.request.urlopen(self.base+'/index.m3u8') as reply:
            self.assertEqual(reply.headers['Content-Type'],'application/vnd.apple.mpegurl')
        for requested in ['bytes=999-','bytes=9-1','bytes=-0','bytes=1-2,4-5']:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(urllib.request.Request(self.base+'/sample.ts',headers={'Range':requested}))
            self.assertEqual(error.exception.code,416)

    def test_traversal_and_bad_collector_data(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(self.base+'/%2e%2e/secret')
        self.assertEqual(error.exception.code,403)
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(self.base+'/results',data=b'{broken')
        self.assertEqual(error.exception.code,400)


class MP4StructureTests(unittest.TestCase):
    def test_regular_extended_and_to_end_boxes(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'sample.mp4'
            path.write_bytes(struct.pack('>I4s',12,b'ftyp')+b'1234'+struct.pack('>I4sQ',1,b'moov',16)+struct.pack('>I4s',0,b'mdat')+b'frames')
            boxes=lab.atoms(path)
            self.assertEqual([b['offset'] for b in boxes],[0,12,28])
            self.assertEqual([b['bytes'] for b in boxes],[12,16,14])

    def test_truncated_box_is_not_a_valid_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'broken.mp4';path.write_bytes(struct.pack('>I4s',200,b'moov'))
            with self.assertRaises(ValueError):lab.atoms(path)
