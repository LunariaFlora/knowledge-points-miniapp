"""Serve isolated business data for native mini-program playback tests."""
import argparse
import os
from pathlib import Path
import secrets
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8878)
    parser.add_argument('--media-base',default='http://127.0.0.1:8876')
    args=parser.parse_args()
    os.environ['ENABLE_DEV_ENDPOINTS']='1'
    os.environ['LOCAL_ADMIN_PASSWORD']=secrets.token_urlsafe(32)
    os.environ['LOCAL_VERIFIER_PASSWORD']=secrets.token_urlsafe(32)
    from app import server
    with tempfile.TemporaryDirectory(prefix='playback-lab-business-') as directory:
        root=Path(directory);server.DB_PATH=root/'test.sqlite3';server.MEDIA_ROOT=root/'media'
        server.UPLOAD_ROOT=server.MEDIA_ROOT/'uploads';server.UPLOAD_ROOT.mkdir(parents=True)
        server.initialize_database()
        with server.database() as db:
            for key,title,path in [
                (900001,'普通 MP4 对照','long-source.mp4'),
                (900002,'紧凑 MP4 对照','variants/compact.mp4'),
                (900003,'分片 MP4 对照','variants/fragmented.mp4'),
                (900004,'单文件 HLS 对照','hls-single/index.m3u8'),
                (900005,'分段 HLS 对照','hls-segments/index.m3u8'),
                (900006,'规范编码 MP4 对照','variants/compatible-cfr.mp4')]:
                db.execute('INSERT INTO videos(id,title,summary,category,media_url,cover_url,duration_seconds,reward_interval_seconds,reward_points,status) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (key,title,'隔离测试数据','播放测试',args.media_base+'/'+path,'',4967,60,1,'PUBLISHED'))
        print(f'Isolated native test API http://127.0.0.1:{args.port}',flush=True)
        server.ThreadingHTTPServer(('127.0.0.1',args.port),server.AppHandler).serve_forever()


if __name__=='__main__':main()
