"""Measure actual HTTP decoding, distinct from native-screen first-frame timing."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time


def measure(url,position=None):
    command=['ffmpeg','-nostdin','-v','error','-rw_timeout','15000000']
    if position is not None:command+=['-ss',str(position)]
    command+=['-i',url,'-map','0:v:0','-frames:v','1','-an','-f','image2pipe','-vcodec','png','-']
    start=time.perf_counter()
    try:
        result=subprocess.run(command,capture_output=True,timeout=60)
        return {'seconds':round(time.perf_counter()-start,3),'position':position,'decoded':result.returncode==0 and result.stdout.startswith(b'\x89PNG'),
                'frameBytes':len(result.stdout),'frameSha256':hashlib.sha256(result.stdout).hexdigest(),'error':result.stderr.decode(errors='replace')[:300]}
    except subprocess.TimeoutExpired:
        return {'seconds':round(time.perf_counter()-start,3),'position':position,'decoded':False,'error':'60 second decode timeout'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',default='http://127.0.0.1:8876')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--repeats',type=int,default=3)
    parser.add_argument('--hls',action='store_true')
    args=parser.parse_args()
    samples=[('original','long-source.mp4'),('compact','variants/compact.mp4'),('fragmented','variants/fragmented.mp4')]
    if args.hls:samples=[('hls-single','hls-single/index.m3u8'),('hls-segments','hls-segments/index.m3u8')]
    for repeat in range(args.repeats):
        for name,path in (samples if repeat%2==0 else samples[::-1]):
            for position in (None,2400):
                result={'repeat':repeat,'variant':name,'testedAt':time.time(),**measure(args.base+'/'+path,position)}
                with args.output.open('a',encoding='utf-8') as file:file.write(json.dumps(result)+'\n')
                print(json.dumps(result),flush=True)
