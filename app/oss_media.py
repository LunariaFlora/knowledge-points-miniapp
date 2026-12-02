"""Private OSS media, direct upload tickets and resumable verified migration."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import uuid

if __package__:
    from . import video_delivery
else:
    import video_delivery

PREFIX = 'knowledge-points/videos/'
MAX_BYTES = 5 * 1024**3
_client = None
_client_lock = threading.Lock()


class MediaError(Exception):
    pass


def enabled():
    return os.environ.get('OSS_MEDIA_ENABLED') == '1'


def direct_enabled():
    return enabled() and os.environ.get('OSS_DIRECT_UPLOAD_ENABLED') == '1'


def initialize(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS media_objects (
      local_name TEXT PRIMARY KEY, object_key TEXT NOT NULL, byte_size INTEGER NOT NULL,
      crc64 TEXT NOT NULL, sha256 TEXT NOT NULL DEFAULT '', verified_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS media_upload_jobs (
      source_name TEXT PRIMARY KEY, staff_id INTEGER NOT NULL REFERENCES staff_users(id),
      byte_size INTEGER NOT NULL, object_key TEXT NOT NULL, state TEXT NOT NULL,
      created_at REAL NOT NULL, updated_at REAL NOT NULL, error_code TEXT NOT NULL DEFAULT '');
    CREATE TABLE IF NOT EXISTS media_pairs (
      source_name TEXT PRIMARY KEY, playback_name TEXT NOT NULL, verified_at REAL NOT NULL,
      local_cleaned INTEGER NOT NULL DEFAULT 0);
    ''')


def name_ok(name):
    return bool(re.fullmatch(r'video-[A-Za-z0-9_-]+(?:\.(?:v2|pilot))?(?:\.mobile|\.faststart)?\.(?:mp4|webm)', str(name)))


def local_name(url):
    prefix = '/media/uploads/'
    name = str(url)[len(prefix):] if str(url).startswith(prefix) else ''
    return name if name_ok(name) else None


def client():
    global _client
    with _client_lock:
        if _client is None:
            _client = OSSClient()
        return _client


class OSSClient:
    def __init__(self):
        import oss2
        from alibabacloud_credentials.client import Client
        from alibabacloud_credentials.models import Config
        from oss2.credentials import CredentialsProvider, Credentials
        class RoleProvider(CredentialsProvider):
            def __init__(self):
                self.credentials = Client(Config(type='ecs_ram_role',
                    role_name=os.environ.get('OSS_RAM_ROLE', 'YourOssVideoRole'),
                    disable_imds_v1=True))
            def get_credentials(self):
                credential = self.credentials.get_credential()
                return Credentials(credential.access_key_id, credential.access_key_secret,
                                   credential.security_token)
        region = os.environ.get('OSS_REGION', 'cn-beijing')
        bucket = os.environ.get('OSS_BUCKET', 'your-oss-bucket')
        if not re.fullmatch(r'[a-z0-9-]+', region) or not re.fullmatch(r'[a-z0-9-]+', bucket):
            raise MediaError('InvalidOSSConfiguration')
        auth = oss2.ProviderAuthV4(RoleProvider())
        self.public_origin = f'https://{bucket}.oss-{region}.aliyuncs.com'
        self.public = oss2.Bucket(auth, f'https://oss-{region}.aliyuncs.com', bucket, region=region)
        self.internal = oss2.Bucket(auth, f'https://oss-{region}-internal.aliyuncs.com', bucket, region=region)

    def signed_get(self, key, internal=False):
        return (self.internal if internal else self.public).sign_url('GET', key, 3 * 3600)

    def signed_put(self, key, size, content_type):
        headers = {'Content-Type': content_type, 'Content-Length': str(size),
                   'x-oss-forbid-overwrite': 'true'}
        url = self.public.sign_url('PUT', key, 3600, headers=headers,
                                   additional_headers={'content-length'})
        # Browsers set Content-Length from the Blob; it is a forbidden JS header.
        return url, {k: v for k, v in headers.items() if k != 'Content-Length'}

    def head(self, key):
        import oss2
        try:
            result = self.internal.head_object(key)
        except oss2.exceptions.NoSuchKey:
            return None
        return {'bytes': result.content_length,
                'crc64': str(result.headers.get('x-oss-hash-crc64ecma', ''))}

    def sample(self, key, start, end):
        result = self.internal.get_object(key, byte_range=(start, end))
        try:
            return result.read()
        finally:
            result.close()

    def verified_upload(self, path, checkpoint_dir):
        import oss2
        path = Path(path)
        if not name_ok(path.name) or path.is_symlink():
            raise MediaError('InvalidMediaPath')
        key = PREFIX + path.name
        before = path.stat()
        sha = hashlib.sha256()
        crc = oss2.utils.Crc64()
        with path.open('rb') as source:
            for chunk in iter(lambda: source.read(1024**2), b''):
                sha.update(chunk); crc.update(chunk)
        expected = {'bytes': before.st_size, 'crc64': str(crc.crc)}
        remote = self.head(key)
        if remote is not None and remote != expected:
            raise MediaError('ExistingObjectMismatch')
        if remote is None:
            Path(checkpoint_dir).mkdir(parents=True, exist_ok=True)
            oss2.resumable_upload(self.internal, key, str(path),
                store=oss2.ResumableStore(root=str(checkpoint_dir)), num_threads=1,
                part_size=8*1024**2, multipart_threshold=16*1024**2,
                headers={'Content-Type': 'video/webm' if path.suffix == '.webm' else 'video/mp4',
                         'x-oss-forbid-overwrite': 'true',
                         'x-oss-meta-sha256': sha.hexdigest()})
        if self.head(key) != expected:
            raise MediaError('ObjectIntegrityMismatch')
        after = path.stat()
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise MediaError('SourceChangedDuringUpload')
        # Exercise range reads against the actual object, in addition to full CRC64.
        with path.open('rb') as source:
            for start in {0, max(0, before.st_size//2-512), max(0, before.st_size-1024)}:
                source.seek(start)
                block = source.read(1024)
                if self.sample(key, start, start+len(block)-1) != block:
                    raise MediaError('ObjectRangeMismatch')
        return {'name': path.name, 'key': key, **expected, 'sha256': sha.hexdigest()}

    def verify_playback(self, path, key):
        """Decode the CRC-verified copy and exercise its public OSS byte ranges."""
        path = Path(path)
        duration = float(video_delivery.probe(path)['format']['duration'])
        if duration <= 0:
            raise MediaError('InvalidPlaybackDuration')
        try:
            command = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror',
                '-threads', '1', '-i', str(path), '-map', '0:v:0', '-map', '0:a:0?',
                '-f', 'null', '-']
            if shutil.which('nice'):
                command = ['nice', '-n', '10', *command]
            subprocess.run(command, check=True, capture_output=True,
                timeout=max(300, duration * 2))
        except (subprocess.SubprocessError, OSError):
            raise MediaError('PlaybackDecodeFailed') from None
        size = path.stat().st_size
        with path.open('rb') as stream:
            for start in {0, max(0, size // 2 - 512), max(0, size - 1024)}:
                stream.seek(start)
                expected = stream.read(1024)
                result = self.public.get_object(key, byte_range=(start, start + len(expected) - 1))
                try:
                    if result.status != 206 or result.read(len(expected) + 1) != expected:
                        raise MediaError('PublicPlaybackRangeMismatch')
                finally:
                    result.close()


def save_object(c, record):
    c.execute('''INSERT INTO media_objects(local_name,object_key,byte_size,crc64,sha256,verified_at)
        VALUES(?,?,?,?,?,?) ON CONFLICT(local_name) DO UPDATE SET
        object_key=excluded.object_key,byte_size=excluded.byte_size,crc64=excluded.crc64,
        sha256=excluded.sha256,verified_at=excluded.verified_at''',
        (record['name'], record['key'], record['bytes'], record['crc64'], record.get('sha256',''), time.time()))


def create_ticket(c, staff_id, filename, size, provider=None):
    if type(size) is not int or not 0 < size <= MAX_BYTES:
        raise MediaError('InvalidVideoSize')
    suffix = Path(str(filename)).suffix.lower()
    if suffix not in ('.mp4', '.webm'):
        raise MediaError('InvalidVideoType')
    if c.execute("SELECT COUNT(*) FROM media_upload_jobs WHERE staff_id=? AND state='UPLOADING' AND created_at>?",
                 (staff_id,time.time()-3600)).fetchone()[0] >= 5:
        raise MediaError('TooManyPendingUploads')
    name = 'video-' + uuid.uuid4().hex + suffix
    key = PREFIX + name
    provider = provider or client()
    url, headers = provider.signed_put(key, size, 'video/mp4' if suffix == '.mp4' else 'video/webm')
    now = time.time()
    c.execute('INSERT INTO media_upload_jobs VALUES(?,?,?,?,?,?,?,?)',
              (name,staff_id,size,key,'UPLOADING',now,now,''))
    return {'uploadId':name, 'uploadUrl':url, 'headers':headers, 'size':size}


def complete_ticket(c, staff_id, name, provider=None):
    row = c.execute('SELECT * FROM media_upload_jobs WHERE source_name=? AND staff_id=?',
                    (name,staff_id)).fetchone()
    if not row:
        raise MediaError('UploadNotFound')
    if row['state'] != 'UPLOADING':
        return {'url':'/media/uploads/'+name, 'size':row['byte_size']}
    provider = provider or client()
    head = provider.head(row['object_key'])
    if not head or head['bytes'] != row['byte_size'] or not head['crc64']:
        raise MediaError('UploadIncomplete')
    signature = provider.sample(row['object_key'],0,min(15,row['byte_size']-1))
    if not ((name.endswith('.mp4') and signature[4:8] == b'ftyp') or
            (name.endswith('.webm') and signature.startswith(b'\x1aE\xdf\xa3'))):
        raise MediaError('InvalidVideoContent')
    save_object(c, {'name':name,'key':row['object_key'],**head})
    c.execute("UPDATE media_upload_jobs SET state='QUEUED',updated_at=? WHERE source_name=? AND state='UPLOADING'",
              (time.time(),name))
    return {'url':'/media/uploads/'+name, 'size':row['byte_size']}


def object_url(c, name, provider=None):
    if not enabled() or not name_ok(name): return None
    row = c.execute('SELECT object_key FROM media_objects WHERE local_name=?',(name,)).fetchone()
    # Previously issued derived URLs can remain in an open player after migration.
    if not row and name.endswith(('.mobile.mp4', '.faststart.mp4')):
        stem = re.sub(r'\.(?:(?:v2|pilot)\.)?(?:mobile|faststart)\.mp4$', '', name)
        row = c.execute('''SELECT o.object_key FROM media_pairs p JOIN media_objects o
            ON o.local_name=p.playback_name WHERE p.source_name IN (?,?) LIMIT 1''',
            (stem+'.mp4',stem+'.webm')).fetchone()
    if not row: return None
    try:
        return (provider or client()).signed_get(row[0])
    except Exception:
        raise MediaError('OSSLinkUnavailable') from None


def playback_url(c, source_name, provider=None):
    if not enabled() or not source_name: return None
    row = c.execute('SELECT playback_name FROM media_pairs WHERE source_name=?',(source_name,)).fetchone()
    name = row[0] if row else source_name
    try:
        return object_url(c, name, provider)
    except MediaError:
        # Keep the catalogue usable during temporary credential refresh outages.
        # The stable media endpoint retries signing when the player requests it.
        return '/media/uploads/' + name


def all_converted(c, root):
    rows = c.execute('SELECT media_url FROM videos WHERE deleted_at IS NULL').fetchall()
    if not rows: return False
    for row in rows:
        name = local_name(row[0])
        if not name: return False
        if c.execute('SELECT 1 FROM media_pairs WHERE source_name=?',(name,)).fetchone(): continue
        if not video_delivery.ready_target(Path(root)/name): return False
    return True


def cleanup_pair(database, root, name):
    if os.environ.get('OSS_LOCAL_CLEANUP_ENABLED') != '1': return
    root = Path(root).resolve()
    with database() as c:
        pair = c.execute('SELECT * FROM media_pairs WHERE source_name=?',(name,)).fetchone()
        if not pair or pair['local_cleaned']: return
        records = [c.execute('SELECT * FROM media_objects WHERE local_name=?',(n,)).fetchone()
                   for n in (name,pair['playback_name'])]
    if not all(records): raise MediaError('MissingVerifiedObject')
    removals = []
    for record in records:
        path = root/record['local_name']
        if not name_ok(path.name) or path.is_symlink() or path.resolve().parent != root:
            raise MediaError('UnsafeCleanupPath')
        if path.is_file():
            sha = hashlib.sha256()
            with path.open('rb') as stream:
                for chunk in iter(lambda:stream.read(1024**2),b''): sha.update(chunk)
            if not record['sha256'] or sha.hexdigest() != record['sha256']:
                raise MediaError('CleanupHashMismatch')
            removals.append(path)
    with database() as c:
        referenced = {r[0] for r in c.execute('SELECT media_url FROM videos')}
    for suffix in ('.mobile.mp4','.faststart.mp4'):
        legacy = root/(Path(name).stem+suffix)
        if legacy.is_symlink() or legacy.resolve().parent != root:
            raise MediaError('UnsafeCleanupPath')
        if legacy.is_file() and '/media/uploads/'+legacy.name not in referenced:
            removals.append(legacy)
    for path in removals:
        path.unlink()
    with database() as c:
        c.execute('UPDATE media_pairs SET local_cleaned=1 WHERE source_name=?',(name,))


def process_one(database, root, checkpoint_dir, provider=None):
    """Run on the single video worker so encoding never doubles its CPU usage."""
    if not enabled(): return False
    provider = provider or client()
    root = Path(root).resolve()
    with database() as c:
        row = c.execute("SELECT * FROM media_upload_jobs WHERE state='QUEUED' OR (state='FAILED' AND updated_at<?) ORDER BY created_at DESC LIMIT 1",
                        (time.time()-3600,)).fetchone()
    if row:
        name = row['source_name']
        try:
            target = video_delivery.prepare(root/name, input_url=provider.signed_get(row['object_key'],internal=True))
            record = provider.verified_upload(target,checkpoint_dir)
            provider.verify_playback(target,record['key'])
            with database() as c:
                save_object(c,record)
                c.execute('INSERT OR REPLACE INTO media_pairs VALUES(?,?,?,0)',(name,target.name,time.time()))
                c.execute("UPDATE media_upload_jobs SET state='READY',error_code='',updated_at=? WHERE source_name=?",(time.time(),name))
            cleanup_pair(database,root,name)
        except Exception as error:
            with database() as c:
                c.execute("UPDATE media_upload_jobs SET state='FAILED',error_code=?,updated_at=? WHERE source_name=?",
                          (type(error).__name__,time.time(),name))
            raise MediaError('DirectVideoProcessingFailed') from None
        return True
    if os.environ.get('OSS_MIGRATION_ENABLED') != '1': return False
    with database() as c:
        rows = c.execute('SELECT media_url FROM videos WHERE deleted_at IS NULL ORDER BY id').fetchall()
        migrated = {r[0] for r in c.execute('SELECT source_name FROM media_pairs')}
    for row in rows:
        name = local_name(row[0])
        if not name: continue
        if name in migrated:
            cleanup_pair(database,root,name)
            continue
        source = root/name
        target = video_delivery.ready_target(source)
        # Free space from completed pairs before encoding the remaining videos.
        # Unconverted or missing sources must never block other ready pairs.
        if not source.is_file() or not target: continue
        source_record = provider.verified_upload(source,checkpoint_dir)
        target_record = provider.verified_upload(target,checkpoint_dir)
        provider.verify_playback(target,target_record['key'])
        with database() as c:
            save_object(c,source_record); save_object(c,target_record)
            c.execute('INSERT INTO media_pairs VALUES(?,?,?,0)',(name,target.name,time.time()))
        cleanup_pair(database,root,name)
        return True
    return False
