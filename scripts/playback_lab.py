"""Build isolated same-source playback candidates; never changes production media."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import time


def probe(path):
    return json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
        'format=duration,size,bit_rate:stream=codec_type,codec_name,start_time,duration,width,height,avg_frame_rate',
        '-of','json',str(path)],timeout=60))


def atoms(path):
    result=[]
    with Path(path).open('rb') as stream:
        length=Path(path).stat().st_size
        while stream.tell()<length:
            offset=stream.tell();header=stream.read(8)
            if len(header)<8:raise ValueError('Truncated MP4 box')
            size=int.from_bytes(header[:4],'big');header_size=8
            if size==1:
                extended=stream.read(8)
                if len(extended)<8:raise ValueError('Truncated extended box')
                size=int.from_bytes(extended,'big');header_size=16
            if size==0:size=length-offset
            if size<header_size or offset+size>length:raise ValueError('Invalid MP4 box extent')
            result.append({'type':header[4:].decode('ascii','replace'),'offset':offset,'bytes':size})
            stream.seek(offset+size)
    return result


def describe(path):
    info=probe(path)
    boxes=atoms(path)
    first_media=next((box['offset'] for box in boxes if box['type']=='mdat'),None)
    return {'path':str(path),'probe':info,'firstMediaOffset':first_media,
            'indexBytes':sum(box['bytes'] for box in boxes if box['type']=='moov'),
            'fragmentCount':sum(box['type']=='moof' for box in boxes),'firstBoxes':boxes[:8]}


def build(source,output):
    source=source.resolve();output=output.resolve()
    if output.exists():raise ValueError('Use a new output directory to preserve previous evidence')
    if shutil.disk_usage(output.parent).free < source.stat().st_size*4+512*1024**2:
        raise OSError('Insufficient temporary space for candidates')
    output.mkdir()
    duration=float(probe(source)['format']['duration'])
    report={'source':describe(source),'candidates':[]}
    for name,options in [
        ('compact.mp4',['-chunk_duration','1000000','-movflags','+faststart']),
        ('fragmented.mp4',['-movflags','+frag_keyframe+empty_moov+default_base_moof','-min_frag_duration','2000000']),
    ]:
        target=output/name;started=time.monotonic()
        command=['ffmpeg','-nostdin','-v','error','-n','-threads','1','-i',str(source),
                 '-map','0:v:0','-map','0:a:0?','-c','copy',*options,str(target)]
        subprocess.run(command,check=True,capture_output=True,timeout=max(300,duration))
        item=describe(target);item['buildSeconds']=round(time.monotonic()-started,3)
        if abs(float(item['probe']['format']['duration'])-duration)>1:raise ValueError('Duration mismatch')
        report['candidates'].append(item)
    (output/'structure.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args()
    result=build(args.source,args.output)
    print(json.dumps([{'file':Path(r['path']).name,'indexBytes':r['indexBytes'],
        'firstMediaOffset':r['firstMediaOffset'],'fragmentCount':r['fragmentCount']}
        for r in [result['source'],*result['candidates']]],indent=2))
