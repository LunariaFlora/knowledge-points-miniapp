"""Local-only media range server and benchmark collector for playback_lab."""
import argparse
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import re
import threading
import time
from urllib.parse import unquote,urlsplit

ROOT=Path(__file__).resolve().parents[1]


def make_server(root,port,rate=0):
    if rate < 0: raise ValueError('Rate must not be negative')
    root=root.resolve();lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            size=int(self.headers.get('Content-Length','0'))
            if self.path!='/results' or not 0<size<1024*1024:self.send_error(400);return
            try: data=json.loads(self.rfile.read(size))
            except (ValueError, UnicodeDecodeError): self.send_error(400);return
            with lock,(root/'browser-results.jsonl').open('a',encoding='utf-8') as output:
                output.write(json.dumps(data,ensure_ascii=False)+'\n')
            self.send_response(204);self.end_headers()
        def do_GET(self):
            path=unquote(urlsplit(self.path).path)
            target=(ROOT/'scripts/playback_lab.html') if path=='/' else (root/path.lstrip('/')).resolve()
            if path!='/' and not target.is_relative_to(root):self.send_error(403);return
            if not target.is_file():self.send_error(404);return
            total=target.stat().st_size;start,end=0,total-1
            ranged=self.headers.get('Range')
            if ranged:
                match=re.fullmatch(r'bytes=(\d*)-(\d*)',ranged)
                if not match or not any(match.groups()):self.send_error(416);return
                left,right=match.groups()
                if left:start=int(left);end=min(int(right),end) if right else end
                else:start=max(0,total-int(right))
                if start>end or start>=total:self.send_error(416);return
            self.send_response(206 if ranged else 200)
            self.send_header('Content-Type', {'.mp4':'video/mp4','.m3u8':'application/vnd.apple.mpegurl','.ts':'video/mp2t','.html':'text/html; charset=utf-8'}.get(target.suffix,'application/json'))
            self.send_header('Content-Length',str(end-start+1));self.send_header('Accept-Ranges','bytes')
            self.send_header('Cache-Control','no-store')
            if ranged:self.send_header('Content-Range',f'bytes {start}-{end}/{total}')
            self.end_headers();started=time.monotonic();sent=0
            try:
                with target.open('rb') as media:
                    media.seek(start)
                    while sent<end-start+1:
                        block=media.read(min(65536,end-start+1-sent))
                        if not block:break
                        self.wfile.write(block);sent+=len(block)
                        if rate:time.sleep(max(0,sent/rate-(time.monotonic()-started)))
            except (BrokenPipeError,ConnectionError):pass
            finally:
                if target.suffix in {'.mp4','.m3u8','.ts'}:
                    with lock,(root/'requests.jsonl').open('a') as output:
                        output.write(json.dumps({'time':time.time(),'file':str(target.relative_to(root)),'start':start,'end':end,'sent':sent,'seconds':round(time.monotonic()-started,4)})+'\n')
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)


def serve(root,port,rate=0):
    print(f'Playback lab http://127.0.0.1:{port}; per-response rate={rate or "unlimited"} bytes/s',flush=True)
    make_server(root,port,rate).serve_forever()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path);parser.add_argument('--port',type=int,default=8876)
    parser.add_argument('--bytes-per-second',type=int,default=0)
    args=parser.parse_args();serve(args.root,args.port,args.bytes_per_second)
