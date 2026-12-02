import hashlib,json,os,secrets,subprocess,sys,tempfile,threading,time
from pathlib import Path
from urllib.request import Request,urlopen
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ['ENABLE_DEV_ENDPOINTS']='1'
password=secrets.token_urlsafe(24)
os.environ['LOCAL_ADMIN_PASSWORD']=password
os.environ['LOCAL_VERIFIER_PASSWORD']=secrets.token_urlsafe(24)
from app import server,video_delivery

with tempfile.TemporaryDirectory(prefix='upload-delivery-') as directory:
    root=Path(directory)
    server.DB_PATH=root/'db.sqlite3';server.MEDIA_ROOT=root/'media';server.UPLOAD_ROOT=server.MEDIA_ROOT/'uploads'
    server.UPLOAD_ROOT.mkdir(parents=True)
    server.initialize_database()
    http=server.ThreadingHTTPServer(('127.0.0.1',0),server.AppHandler)
    threading.Thread(target=http.serve_forever,daemon=True).start()
    base=f'http://127.0.0.1:{http.server_port}'
    def request(path,body,token=''):
        with urlopen(Request(base+path,json.dumps(body).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+token}),timeout=20) as response:return json.load(response)
    token=request('/api/admin/login',{'username':'admin','password':password})['token']
    stop=threading.Event();worker=threading.Thread(target=video_delivery.worker,args=(server.database,server.UPLOAD_ROOT,stop),daemon=True);worker.start()
    results=[]
    try:
        for extension,codec,audio in [('mp4','libx264','aac'),('webm','libvpx-vp9','libopus')]:
            original=root/('sample.'+extension)
            subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=size=320x180:rate=24','-f','lavfi','-i','sine=frequency=440','-t','3','-c:v',codec,'-threads','1','-c:a',audio,str(original)],check=True,capture_output=True,timeout=30)
            payload=original.read_bytes();started=time.monotonic()
            with urlopen(Request(base+'/api/admin/uploads/videos?filename=sample.'+extension,payload,{'Authorization':'Bearer '+token,'Content-Type':'application/octet-stream'}),timeout=20) as response:uploaded=json.load(response)
            source=server.UPLOAD_ROOT/Path(uploaded['url']).name
            target=video_delivery.playback_target(source)
            while not target.exists() and time.monotonic()-started<45:time.sleep(.2)
            assert target.is_file(),'New upload was not automatically processed'
            info=video_delivery.probe(target)
            # A player must be able to read the index before downloading frames.
            atoms=[]
            with target.open('rb') as stream:
                while stream.tell()<target.stat().st_size:
                    header=stream.read(8)
                    size=int.from_bytes(header[:4],'big');kind=header[4:8];header_size=8
                    if size==1:
                        size=int.from_bytes(stream.read(8),'big');header_size=16
                    if size<header_size:break
                    atoms.append(kind);stream.seek(size-header_size,1)
            assert atoms.index(b'moov')<atoms.index(b'mdat'),'Playback index must precede video data'
            assert next(s for s in info['streams'] if s['codec_type']=='video')['codec_name']=='h264'
            assert next(s for s in info['streams'] if s['codec_type']=='audio')['codec_name']=='aac'
            assert hashlib.sha256(source.read_bytes()).digest()==hashlib.sha256(payload).digest()
            with server.database() as db:
                count=db.execute('SELECT COUNT(*) FROM videos WHERE media_url=?',(uploaded['url'],)).fetchone()[0]
                assert count==0,'Test must demonstrate processing before a video is saved or published'
                db.execute('UPDATE videos SET media_url=? WHERE id=1',(uploaded['url'],))
                result=server.enrich_video(db,db.execute('SELECT * FROM videos WHERE id=1').fetchone())
                assert result['playback_url'].endswith('.mobile.mp4')
            for extra in ([],['-ss','1']):
                subprocess.run(['ffmpeg','-v','error',*extra,'-i',base+result['playback_url'],'-t','1','-f','null','-'],check=True,capture_output=True,timeout=30)
            results.append({'format':extension,'uploadToReadySeconds':round(time.monotonic()-started,2),'codec':'H264/AAC','originalPreserved':True,'beforePublish':True,'automaticPlaybackUrl':True,'indexBeforeFrames':True})
    finally:
        stop.set();video_delivery.notify_upload();worker.join(timeout=5);http.shutdown();http.server_close()
    print(json.dumps(results),flush=True)
