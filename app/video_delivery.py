"""Prepare bounded-bitrate mobile copies without modifying source media or DB."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

UPLOAD_READY = threading.Event()
VERSION = 'v2'
RESERVE_BYTES = 1024 ** 3
LEGACY_GRACE_SECONDS = 24 * 3600


def playback_target(source):
    source = Path(source)
    return source.with_name(source.stem + f'.{VERSION}.mobile.mp4')


def ready_target(source):
    source = Path(source)
    pilot = source.with_name(source.stem + '.pilot.mobile.mp4')
    if pilot.is_file() and source.with_name(source.stem + '.pilot-ready').is_file():
        return pilot
    target = playback_target(source)
    return target if target.is_file() else None


def notify_upload():
    UPLOAD_READY.set()


def probe(path):
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
        'format=duration:stream=codec_type,codec_name,width,height', '-of', 'json', str(path)],
        check=True, capture_output=True, text=True, timeout=30)
    return json.loads(result.stdout)


def prepare(source, input_url=None):
    source = Path(source)
    ready = ready_target(source)
    if ready:
        return ready
    target = playback_target(source)
    media_input = input_url or str(source)
    info = probe(media_input)
    duration = float(info['format']['duration'])
    if duration <= 0:
        raise ValueError('Invalid media duration')
    video = next(stream for stream in info['streams'] if stream['codec_type'] == 'video')
    # Same encoding policy as the validated episode 202. A small file may still
    # have an oversized timing index; copying its packets would preserve it.
    expected = int(duration * 900000 / 8 * 1.15) + 16 * 1024 ** 2
    if shutil.disk_usage(source.parent).free < RESERVE_BYTES + expected:
        raise OSError('Insufficient space for validated playback copy and reserve')
    temporary = target.with_suffix('.partial.mp4')
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-threads', '1', '-filter_threads', '1', '-i', media_input,
        '-map', '0:v:0', '-map', '0:a:0?', '-sn']
    command += ['-vf', "scale=w='min(1280,iw)':h='min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
            '-c:v', 'libx264', '-threads', '1', '-preset', 'veryfast', '-crf', '25',
            '-maxrate', '800k', '-bufsize', '1200k', '-pix_fmt', 'yuv420p',
            '-profile:v', 'baseline', '-bf', '0', '-r', '25', '-g', '50', '-keyint_min', '50', '-sc_threshold', '0',
            '-af', 'aresample=async=1:first_pts=0',
            '-c:a', 'aac', '-b:a', '64k', '-ac', '1']
    # Group packets into one-second chunks to reduce the upfront MP4 index.
    # This changes container layout only; it does not add another media copy.
    command += ['-chunk_duration', '1000000', '-movflags', '+faststart', '-fs', str(expected), str(temporary)]
    if shutil.which('nice'):
        command = ['nice', '-n', '10', *command]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=max(300,duration*5))
        checked = probe(temporary)
        if abs(float(checked['format']['duration']) - duration) > 1:
            raise ValueError('Mobile copy duration mismatch')
        # Decode the entire output before exposing a new URL. This also checks
        # corrupt tail packets, rather than accepting a readable header alone.
        subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-threads','1','-i',str(temporary),'-map','0:v:0','-map','0:a:0?','-f','null','-'],check=True,capture_output=True,timeout=max(300,duration*2))
        os.replace(temporary, target)
        # Record activation time for safe retirement of derived legacy media.
        source.with_name(source.stem + '.v2-activated').write_text(str(time.time()),encoding='ascii')
    finally:
        if temporary.exists(): temporary.unlink()
    return target


def retire_legacy(uploads, now=None):
    """Remove only superseded derived files after a full cache transition day."""
    root = Path(uploads).resolve()
    now = time.time() if now is None else now
    for marker in root.glob('*.v2-activated'):
        try:
            if now - float(marker.read_text(encoding='ascii')) < LEGACY_GRACE_SECONDS: continue
            stem = marker.name.removesuffix('.v2-activated')
            replacement = root / (stem + '.v2.mobile.mp4')
            if not replacement.is_file() or replacement.stat().st_size == 0: continue
            for suffix in ('.mobile.mp4', '.faststart.mp4'):
                legacy = (root / (stem + suffix)).resolve()
                if legacy.is_relative_to(root) and legacy.is_file(): legacy.unlink()
        except (OSError, ValueError):
            continue


def pending_sources(database, uploads, failures, now=None):
    """Rescan after each file so fresh uploads do not wait for a stale batch."""
    now = time.time() if now is None else now
    root = Path(uploads).resolve()
    with database() as connection:
        rows = connection.execute('SELECT media_url,deleted_at FROM videos').fetchall()
    sources, deleted = set(), set()
    for row in rows:
        url = str(row['media_url'])
        if not url.startswith('/media/uploads/'): continue
        source = (root/url.removeprefix('/media/uploads/')).resolve()
        if row['deleted_at']: deleted.add(source)
        else: sources.add(source)
    # The upload endpoint atomically renames .part to video-<uuid>.mp4/webm.
    # Include finished uploads before the administrator saves or publishes them.
    sources.update(path.resolve() for path in root.glob('video-*'))
    pending = []
    for source in sources:
        if not source.is_relative_to(root) or not source.is_file() or source in deleted: continue
        if source.suffix.lower() not in {'.mp4', '.webm'}: continue
        if source.name.endswith(('.mobile.mp4','.faststart.mp4','.partial.mp4')): continue
        if ready_target(source): continue
        if failures.get(str(source),0) > now: continue
        pending.append(source)
    return sorted(pending,key=lambda path:(path.stat().st_mtime_ns,path.name),reverse=True)


def worker(database, uploads, stop):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        print('[video-delivery] ffmpeg unavailable; serving original files')
        return
    failures = {}
    while not stop.is_set():
        try:
            if os.environ.get('OSS_MEDIA_ENABLED') == '1':
                if __package__:
                    from . import oss_media
                else:
                    import oss_media
                try:
                    if oss_media.process_one(database, uploads, Path(uploads).parents[1]/'database'/'.oss-resume'):
                        continue
                except Exception as error:
                    print(f'[oss-media] processing failed kind={type(error).__name__}',flush=True)
                    # Do not let an OSS outage stop local conversions, or hot-loop.
                    stop.wait(15)
            retire_legacy(uploads)
            pending = pending_sources(database, uploads, failures)
            if not pending:
                UPLOAD_READY.wait(15)
                UPLOAD_READY.clear()
                continue
            source = pending[0]
            try:
                target = prepare(source)
                print(f'[video-delivery] ready file={source.name} source={source.stat().st_size} mobile={target.stat().st_size}',flush=True)
            except Exception as error:
                failures[str(source)] = time.time()+3600
                print(f'[video-delivery] failed file={source.name} kind={type(error).__name__}',flush=True)
        except Exception as error:
            print(f'[video-delivery] queue failed kind={type(error).__name__}',flush=True)
            stop.wait(15)
