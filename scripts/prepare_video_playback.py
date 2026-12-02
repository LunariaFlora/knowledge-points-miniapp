"""Create stream-copy faststart sidecars; originals and database remain untouched.

On the deployment host, pass --database and --uploads (see docs/28).
ffmpeg/ffprobe must already be installed. Run after a video batch has finished.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from contextlib import closing


def probe(path):
    result = subprocess.run(['ffprobe','-v','error','-show_entries','format=duration:stream=codec_type,codec_name,width,height','-of','json',str(path)],check=True,capture_output=True,text=True)
    return json.loads(result.stdout)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,required=True)
    parser.add_argument('--uploads',type=Path,required=True)
    args=parser.parse_args()
    root=args.uploads.resolve()
    with closing(sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        rows=db.execute("SELECT id,media_url FROM videos WHERE deleted_at IS NULL").fetchall()
    for video_id,url in rows:
        if not url.startswith('/media/uploads/') or not url.lower().endswith('.mp4'): continue
        source=(root/url.removeprefix('/media/uploads/')).resolve()
        if not source.is_relative_to(root) or not source.is_file(): continue
        target=source.with_name(source.stem+'.faststart.mp4')
        if target.exists():
            print(json.dumps({'id':video_id,'status':'exists'}),flush=True);continue
        temporary=target.with_suffix('.partial.mp4')
        if temporary.exists(): raise RuntimeError(f'Unfinished sidecar: {temporary}; inspect before retrying')
        before=probe(source)
        subprocess.run(['ffmpeg','-nostdin','-v','error','-n','-i',str(source),'-map','0','-c','copy','-movflags','+faststart',str(temporary)],check=True)
        after=probe(temporary)
        if before.get('streams')!=after.get('streams') or abs(float(before['format']['duration'])-float(after['format']['duration']))>.1:
            raise RuntimeError(f'Video {video_id}: derived stream verification failed; original untouched')
        os.replace(temporary,target)
        print(json.dumps({'id':video_id,'status':'ready','bytes':target.stat().st_size}),flush=True)


if __name__=='__main__': main()
